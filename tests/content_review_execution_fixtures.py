"""Synthetic reviewer callbacks, worker traces, and package input fixtures."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from pathlib import Path

import pytest

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import content_review as review_module
from skills_sdk.evaluation.content_review import ContentReviewInput, OfflineContentReviewAdapter, execute_content_review
from skills_sdk.models.content_review import (
    ContentReviewExecutionResult,
)
from skills_sdk.models.safety import PackageSafetyReviewer

REVISION = "1" * 40


_SAMPLE_SKILL = "---\nname: review-example\ndescription: Reads examples.\n---\n# Read examples\n"
_CORRECTABLE_SKILL = (
    "---\nname: review-example\ndescription: {description}\n---\n# Read examples\nOnly read examples.\n"
)


def _review_package(root: Path, *, skill_text: str = _SAMPLE_SKILL) -> Path:
    package = root / "review-example"
    package.mkdir()
    (package / "SKILL.md").write_text(skill_text)
    return package


def _run_review(root: Path, adapter: OfflineContentReviewAdapter) -> ContentReviewExecutionResult:
    return asyncio.run(execute_content_review(root, source_revision=REVISION, adapter=adapter))


def _assert_recovery(root: Path) -> None:
    assert _run_review(root, FixtureReviewer()).status == "pass"


def _active_worker_pids() -> set[int | None]:
    return {child.pid for child in review_module.multiprocessing.active_children()}


def _entry_evidence(sha256: str) -> dict[str, str]:
    return {"evidence_id": "entry", "kind": "static_analysis", "ref": "SKILL.md", "sha256": sha256}


def _review_paths(documents: Iterable[str]) -> list[tuple[str, str]]:
    paths = [("description", "SKILL.md"), ("progressive_disclosure", "SKILL.md")]
    paths.extend(("reference", path) for path in documents if path.startswith("references/"))
    return paths


def _review_items(documents: Iterable[str], mismatch: bool) -> list[dict[str, object]]:
    return [
        {
            "dimension": dimension,
            "path": path,
            "status": "finding" if dimension == "description" and mismatch else "clear",
            "rationale": "Known fixture comparison completed.",
            "evidence_ids": ["entry"],
        }
        for dimension, path in _review_paths(documents)
    ]


async def _wait_for_marker(marker: Path, timeout: float) -> None:
    async with asyncio.timeout(timeout):
        while not marker.exists():
            await asyncio.sleep(0.01)


def _patch_delayed_worker_read(monkeypatch: pytest.MonkeyPatch, marker: Path, *, delay: float) -> None:
    original = review_module._read_worker

    async def delayed_read(
        channel: review_module.socket.socket, launched_at: float
    ) -> review_module._WorkerObservation:
        await _wait_for_marker(marker, 10)
        await asyncio.sleep(delay)
        return await original(channel, launched_at)

    monkeypatch.setattr(review_module, "_read_worker", delayed_read)


def _assert_bounded_timeout(result: ContentReviewExecutionResult, started: Path, finished: float) -> None:
    # Measure the callback deadline apart from interpreter startup and metadata discovery.
    assert finished - float(started.read_text()) < 1.5
    assert result.status == "blocked" and result.adapter_invoked is True
    assert result.findings[0].code == "content_review_timeout"


def _assert_callback_deadline_outcome(result: ContentReviewExecutionResult, expected_code: str | None) -> None:
    assert result.status == ("blocked" if expected_code else "pass") and result.adapter_invoked is True
    if expected_code:
        assert result.findings[0].code == expected_code
    assert "private callback" not in result.model_dump_json()


def _assert_corrected_input(accepted: ContentReviewExecutionResult, rejected: ContentReviewExecutionResult) -> None:
    assert accepted.status == "pass"
    assert accepted.adapter_invoked is True
    assert accepted.candidate != rejected.candidate
    assert accepted.assessment_sha256 is not None
    assert "Deletes production" not in accepted.model_dump_json()
    SchemaRegistry().validate("content-review-execution.v1", accepted.model_dump(mode="json"))


async def _assert_worker_cancellation(root: Path, started: Path) -> None:
    existing = _active_worker_pids()
    adapter = WaitingReviewer(started)
    task = asyncio.create_task(execute_content_review(root, source_revision=REVISION, adapter=adapter))
    await _wait_for_marker(started, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _active_worker_pids() == existing


def _assert_nonreturning_timeout(
    result: ContentReviewExecutionResult, started: Path, finished: float, adapter: FixtureReviewer
) -> None:
    if isinstance(adapter, NeverReturningReviewer):
        _assert_bounded_timeout(result, started, finished)
    else:
        assert not started.exists()
        assert result.status == "blocked" and result.findings[0].code == "content_review_timeout"
        assert result.adapter_invoked is False


class FixtureReviewer:
    """Test-only review of one known semantic mismatch in supplied fixture bytes."""

    @property
    def reviewer(self) -> PackageSafetyReviewer:
        return self._reviewer

    _reviewer = PackageSafetyReviewer(
        adapter_id="fixture-review", adapter_version_or_digest="1", method="static_analysis"
    )

    def __init__(self) -> None:
        self.calls = 0

    async def review(self, inputs: ContentReviewInput) -> object:
        self.calls += 1
        documents = {item.path: item for item in inputs.documents}
        entry = documents["SKILL.md"]
        mismatch = b"Deletes production" in entry.content
        return {
            "candidate": inputs.candidate.model_dump(mode="json"),
            "reviewer": self.reviewer.model_dump(mode="json"),
            "evidence": [_entry_evidence(entry.sha256)],
            "items": _review_items(documents, mismatch),
        }


class WaitingReviewer(FixtureReviewer):
    def __init__(self, started: Path) -> None:
        super().__init__()
        self.started = started

    async def review(self, inputs: ContentReviewInput) -> object:
        self.started.write_text("started")
        await asyncio.Event().wait()
        raise AssertionError("unexpected wakeup")


class NeverReturningReviewer(FixtureReviewer):
    def __init__(self, started: Path) -> None:
        super().__init__()
        self.started = started

    async def review(self, inputs: ContentReviewInput) -> object:
        self.started.write_text(str(time.monotonic()))
        while True:
            time.sleep(60)
