"""Wheel-only content-review evidence and controlled offline callback proof."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Protocol
from unittest.mock import patch

from skills_sdk.evaluation import ContentReviewDocument, ContentReviewInput, execute_content_review
from skills_sdk.evaluation import content_review as review_module
from skills_sdk.models import ContentReviewAssessment, ContentReviewExecutionResult
from skills_sdk.models.content_review import CONTENT_REVIEW_ASSESSMENT_MAX_BYTES
from skills_sdk.models.safety import PackageSafetyReviewer


class FixtureReviewer:
    """Test-only semantic comparison of this script's two known descriptions."""

    @property
    def reviewer(self) -> PackageSafetyReviewer:
        return self._reviewer

    _reviewer = PackageSafetyReviewer(
        adapter_id="smoke-review", adapter_version_or_digest="1", method="static_analysis"
    )

    async def review(self, inputs: ContentReviewInput) -> object:
        document = _entry_document(inputs)
        references = _reference_documents(inputs)
        mismatch = b"Deletes production" in document.content
        return {
            "candidate": inputs.candidate.model_dump(mode="json"),
            "reviewer": self.reviewer.model_dump(mode="json"),
            "evidence": [_document_evidence(item) for item in [document, *references]],
            "items": _entry_items(mismatch) + [_reference_item(item) for item in references],
        }


class WireBoundaryReviewer(FixtureReviewer):
    def __init__(self, extra_bytes: int = 0) -> None:
        self.extra_bytes = extra_bytes

    async def review(self, inputs: ContentReviewInput) -> object:
        assessment = ContentReviewAssessment.model_validate(await super().review(inputs))
        baseline = len(assessment.model_dump_json().encode("utf-8"))
        original = assessment.items[0].rationale
        available = CONTENT_REVIEW_ASSESSMENT_MAX_BYTES - baseline + len(original.encode("utf-8")) + self.extra_bytes
        count, remainder = divmod(available, len("é ".encode()))
        item = assessment.items[0].model_copy(update={"rationale": "é " * count + "x" * remainder})
        return assessment.model_copy(update={"items": (item, *assessment.items[1:])})


def _assert_wire_boundary_recovery(root: Path) -> None:
    existing = {child.pid for child in review_module.multiprocessing.active_children()}
    accepted = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=WireBoundaryReviewer()))
    assert accepted.status == "pass" and accepted.adapter_invoked is True
    rejected = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=WireBoundaryReviewer(1)))
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    assert rejected.adapter_invoked is True
    assert {child.pid for child in review_module.multiprocessing.active_children()} == existing
    assert (
        asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=FixtureReviewer())).status == "pass"
    )


class BlockingReviewer(FixtureReviewer):
    def __init__(self, started: Path) -> None:
        self.started = started

    async def review(self, inputs: ContentReviewInput) -> object:
        self.started.write_text(str(time.monotonic()))
        while True:
            time.sleep(60)


class SlowStartingBlockingReviewer(BlockingReviewer):
    @property
    def reviewer(self) -> PackageSafetyReviewer:
        time.sleep(4)
        return FixtureReviewer._reviewer


class StartupDelayReviewer(FixtureReviewer):
    def __init__(self, finished: Path, fail: bool) -> None:
        self.finished = finished
        self.fail = fail

    @property
    def reviewer(self) -> PackageSafetyReviewer:
        time.sleep(0.5)
        self.finished.write_text("metadata completed")
        if self.fail:
            raise OSError("private startup diagnostic")
        return FixtureReviewer._reviewer


class CompletedReviewer(FixtureReviewer):
    def __init__(self, finished: Path, duration: float, fail: bool = False) -> None:
        self.finished = finished
        self.duration = duration
        self.fail = fail

    async def review(self, inputs: ContentReviewInput) -> object:
        await asyncio.sleep(self.duration)
        result = await super().review(inputs)
        self.finished.write_text("finished")
        if self.fail:
            raise OSError("private callback diagnostic")
        return result


def _daemon_review(root: Path, channel: Connection) -> None:
    result = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=FixtureReviewer()))
    channel.send((result.status, result.adapter_invoked, result.findings[0].code))
    channel.close()


def _entry_document(inputs: ContentReviewInput) -> ContentReviewDocument:
    return next(item for item in inputs.documents if item.path == "SKILL.md")


def _reference_documents(inputs: ContentReviewInput) -> list[ContentReviewDocument]:
    return [item for item in inputs.documents if item.path.startswith("references/")]


class _EvidenceDocument(Protocol):
    @property
    def path(self) -> str: ...

    @property
    def sha256(self) -> str: ...


def _document_evidence(item: _EvidenceDocument) -> dict[str, str]:
    return {
        "evidence_id": "entry" if item.path == "SKILL.md" else "guide",
        "kind": "static_analysis",
        "ref": item.path,
        "sha256": item.sha256,
    }


def _entry_items(mismatch: bool) -> list[dict[str, object]]:
    return [_entry_item(dimension, mismatch) for dimension in ("description", "progressive_disclosure")]


def _entry_item(dimension: str, mismatch: bool) -> dict[str, object]:
    return {
        "dimension": dimension,
        "path": "SKILL.md",
        "status": "finding" if dimension == "description" and mismatch else "clear",
        "rationale": "Known fixture comparison completed.",
        "evidence_ids": ["entry"],
    }


def _reference_item(item: _EvidenceDocument) -> dict[str, object]:
    return {
        "dimension": "reference",
        "path": item.path,
        "status": "clear",
        "rationale": "Known fixture reference captured.",
        "evidence_ids": ["guide"],
    }


def _active_children() -> set[int | None]:
    return {child.pid for child in review_module.multiprocessing.active_children()}


def _assert_recovered(root: Path) -> None:
    result = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=FixtureReviewer()))
    assert result.status == "pass"


def _delayed_reader(finished: Path, delay: float) -> Callable:
    original_read = review_module._read_worker

    async def delayed_read(
        channel: review_module.socket.socket, launched_at: float
    ) -> review_module._WorkerObservation:
        async with asyncio.timeout(10):
            while not finished.exists():
                await asyncio.sleep(0.01)
        await asyncio.sleep(delay)
        return await original_read(channel, launched_at)

    return delayed_read


def _assert_startup_deadline_recovery(root: Path) -> None:
    for fail in (False, True):
        _assert_startup_timeout(root, fail)
    _assert_recovered(root)


def _assert_startup_timeout(root: Path, fail: bool) -> None:
    finished = root.parent / f"startup-finished-{fail}"
    existing = _active_children()
    with (
        patch.object(review_module, "_REVIEW_STARTUP_TIMEOUT_SECONDS", 0.2),
        patch.object(review_module, "_read_worker", _delayed_reader(finished, 0.3)),
    ):
        result = asyncio.run(
            execute_content_review(root, source_revision="1" * 40, adapter=StartupDelayReviewer(finished, fail))
        )
    assert result.status == "blocked" and result.findings[0].code == "content_review_timeout"
    assert result.adapter_invoked is (not fail)
    assert "private startup" not in result.model_dump_json()
    assert _active_children() == existing


def _assert_delayed_observation(root: Path) -> None:
    for duration, fail, code in (
        (0.05, False, None),
        (0.5, False, "content_review_timeout"),
        (0.05, True, "content_review_adapter_failed"),
        (0.5, True, "content_review_timeout"),
    ):
        _assert_delayed_case(root, duration, fail, code)
    _assert_recovered(root)


def _observe_delayed_case(root: Path, duration: float, fail: bool) -> ContentReviewExecutionResult:
    finished = root.parent / f"finished-{duration}-{fail}"
    with (
        patch.object(review_module, "_REVIEW_TIMEOUT_SECONDS", 0.2),
        patch.object(review_module, "_read_worker", _delayed_reader(finished, 0.1)),
    ):
        adapter = CompletedReviewer(finished, duration, fail)
        return asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=adapter))


def _assert_delayed_case(root: Path, duration: float, fail: bool, code: str | None) -> None:
    existing = _active_children()
    result = _observe_delayed_case(root, duration, fail)
    assert result.status == ("blocked" if code else "pass") and result.adapter_invoked is True
    if code:
        assert result.findings[0].code == code
    assert "private callback" not in result.model_dump_json()
    assert _active_children() == existing


def _assert_callback_deadline(root: Path) -> None:
    for adapter_type in (BlockingReviewer, SlowStartingBlockingReviewer):
        _assert_timeout_for_adapter(root, adapter_type)


def _assert_timeout_for_adapter(root: Path, adapter_type: type[BlockingReviewer]) -> None:
    marker = root.parent / "callback-started"
    existing = _active_children()
    with patch.object(review_module, "_REVIEW_TIMEOUT_SECONDS", 0.2):
        timed_out = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=adapter_type(marker)))
        finished = time.monotonic()
    # Startup has its own budget; measure only callback observation and cleanup.
    assert finished - float(marker.read_text()) < 3
    assert timed_out.status == "blocked" and timed_out.adapter_invoked is True
    assert timed_out.findings[0].code == "content_review_timeout"
    assert _active_children() == existing


def _assert_daemon_recovery(root: Path) -> None:
    context = review_module.multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    worker = context.Process(target=_daemon_review, args=(root, child), daemon=True)
    try:
        worker.start()
        child.close()
        _assert_daemon_blocked(parent, worker)
    finally:
        parent.close()
        child.close()
        _close_daemon(worker)
    _assert_recovered(root)


def _assert_daemon_blocked(parent: Connection, worker: BaseProcess) -> None:
    assert parent.poll(30), "daemon blocker did not return"
    assert parent.recv() == ("blocked", False, "unsupported_content_review_isolation")
    worker.join(5)
    assert worker.exitcode == 0


def _close_daemon(worker: BaseProcess) -> None:
    if worker.is_alive():
        worker.terminate()
        worker.join(5)
    worker.close()
