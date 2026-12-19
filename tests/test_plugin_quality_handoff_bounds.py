"""Input, evidence, and worker bounds for whole-plugin quality."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from installed_observed_calibration_smoke import (
    _fixture_list,
    _fixture_mapping,
    _fixture_present,
)
from pydantic import ValidationError
from test_plugin_quality import _passed, _plugin

from skills_sdk.cli import plugin_quality as route
from skills_sdk.evaluation import plugin_quality as service
from skills_sdk.models import plugin_quality as models
from skills_sdk.models import quality_workflow
from skills_sdk.models.content_review import CONTENT_REVIEW_ASSESSMENT_MAX_BYTES, ContentReviewAssessment
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.plugin_quality import PluginQualityRequest, PluginQualityResult
from skills_sdk.models.quality_workflow import LocalCheckRequestV2
from skills_sdk.validation.plugin_package import PluginValidationPolicy

_FORK_SCRIPT = """
import asyncio, os, select, signal, threading
from pathlib import Path
from skills_sdk.evaluation import plugin_quality as service
barrier = threading.Barrier(2)
original = service._run_plugin_quality
def warm(*args):
    barrier.wait(timeout=3)
    return service._block('plugin_quality_request_invalid')
service._run_plugin_quality = warm
async def run():
    await asyncio.gather(service.check_plugin_quality(Path('.'), {}),
                         service.check_plugin_quality(Path('.'), {}))
asyncio.run(run())
service._run_plugin_quality = original
read_fd, write_fd = os.pipe()
pid = os.fork()
if pid == 0:
    os.close(read_fd)
    result = asyncio.run(service.check_plugin_quality(Path('.'), {}))
    os.write(write_fd, result.blocker.code.encode())
    os._exit(0)
os.close(write_fd)
ready = select.select([read_fd], [], [], 3)[0]
if not ready:
    os.kill(pid, signal.SIGKILL)
_, status = os.waitpid(pid, 0)
message = os.read(read_fd, 1024).decode()
os.close(read_fd)
assert os.waitstatus_to_exitcode(status) == 0, 'forked worker stalled'
assert message == 'plugin_quality_request_invalid'
# The parent's executor and capacity remain usable too.
assert asyncio.run(service.check_plugin_quality(Path('.'), {})).blocker.code == message
"""


def _component_retention_limit(passed: PluginQualityResult) -> int:
    raw = passed.model_dump(mode="json")
    components = (raw["request"], raw["initial_capture"], raw["final_capture"], raw["presentation"], *raw["children"])
    limit = max(models.bounded_json_size(item, 64 * 1_048_576) for item in components) + 1024
    assert models.bounded_json_size(raw, 64 * 1_048_576) > limit
    return limit


def _retained_assessments(passed: PluginQualityResult) -> dict[str, object]:
    assert passed.request is not None
    return {
        child.path: child_result.stages[-1].receipt
        for child, child_result in zip(passed.request.children, passed.children, strict=True)
    }


def _reject_recursive_materialisation(monkeypatch: pytest.MonkeyPatch) -> None:
    original = LocalCheckRequestV2.inputs_are_revalidated
    assert callable(original)

    def forbidden(value: object) -> object:
        if isinstance(value, dict) and value.get("status") == "blocked":
            return original(value)
        raise AssertionError("recursive materialisation reached")

    monkeypatch.setattr(LocalCheckRequestV2, "inputs_are_revalidated", forbidden)


@dataclass
class _OccupiedWorkers:
    entered: threading.Barrier = field(default_factory=lambda: threading.Barrier(3))
    release: threading.Event = field(default_factory=threading.Event)
    finished: threading.Barrier = field(default_factory=lambda: threading.Barrier(3))

    def work(self, *_args: object) -> PluginQualityResult:
        self.entered.wait(timeout=5)
        assert self.release.wait(timeout=5)
        self.finished.wait(timeout=5)
        return service._block("plugin_quality_request_invalid")


async def _check_occupied_workers(
    workers: _OccupiedWorkers, root: Path, request: dict[str, Any], assessments: dict[str, Any]
) -> None:
    first = asyncio.create_task(service.check_plugin_quality(root, request, assessments=assessments))
    second = asyncio.create_task(service.check_plugin_quality(root, request, assessments=assessments))
    try:
        await asyncio.to_thread(workers.entered.wait, 5)
        await _assert_overflow(root, request)
        await _cancel_task(first)
        await _assert_overflow(root, request)
    finally:
        workers.release.set()
        await asyncio.to_thread(workers.finished.wait, 5)
        await second


async def _cancel_task(task: asyncio.Task[PluginQualityResult]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def _assert_overflow(root: Path, request: dict[str, Any]) -> None:
    overflow = await service.check_plugin_quality(root, request)
    assert overflow.blocker is not None
    assert overflow.blocker.code == "plugin_quality_capacity_exceeded"


def _extend_assessment_evidence(assessment: dict[str, Any]) -> None:
    template = next(item for item in assessment["evidence"] if item["ref"] == "SKILL.md")
    added = [{**template, "evidence_id": f"extra-{index}"} for index in range(45_000)]
    assessment["evidence"].extend(added)
    assessment["items"][0]["evidence_ids"].extend(item["evidence_id"] for item in added)


def _scan_large_assessment_map(assessment: dict[str, Any]) -> None:
    wire = json.dumps({f"skills/child-{index}": assessment for index in range(4)}, separators=(",", ":"))
    assert len(wire.encode()) < 32 * 1_048_576
    route._scan_json_structure(wire)


def _pause_capture(monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, threading.Event]:
    entered, release = threading.Event(), threading.Event()
    capture = service.validate_plugin_package

    def waiting_capture(
        plugin_root: Path, *, source_revision: str, policy: PluginValidationPolicy | None = None
    ) -> PluginPackageValidation:
        entered.set()
        assert release.wait(2), "filesystem capture blocked the caller event loop"
        return capture(plugin_root, source_revision=source_revision, policy=policy)

    monkeypatch.setattr(service, "validate_plugin_package", waiting_capture)
    return entered, release


async def _exercise_paused_capture(
    quality: Coroutine[Any, Any, PluginQualityResult], entered: threading.Event, release: threading.Event
) -> None:
    task = asyncio.create_task(quality)
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        if task.done():
            task.result()
        release.set()
        assert (await task).status == "local_checks_passed"
    finally:
        release.set()
        if not task.done():
            await task


@dataclass
class _PausedQualityRun:
    entered: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    results: list[PluginQualityResult] = field(default_factory=list)
    original: Callable[..., PluginQualityResult] = field(default_factory=lambda: service._run_plugin_quality)

    def run(self, *args: Any) -> PluginQualityResult:
        self.entered.set()
        try:
            assert self.release.wait(2)
            result = self.original(*args)
            self.results.append(result)
            return result
        finally:
            self.finished.set()


async def _cancel_paused_worker(
    quality: Coroutine[Any, Any, PluginQualityResult], completion: _PausedQualityRun
) -> None:
    task = asyncio.create_task(quality)
    try:
        assert await asyncio.to_thread(completion.entered.wait, 1)
        await _cancel_task(task)
    finally:
        completion.release.set()
        assert await asyncio.to_thread(completion.finished.wait, 15)


def _reject_oversized_child_traversal(monkeypatch: pytest.MonkeyPatch) -> None:
    original = quality_workflow._intake_evidence_data

    def normalize(value: object, active: set[int] | None = None, depth: int = 0) -> object:
        if isinstance(value, dict) and len(value.get("children", ())) > 128:
            raise AssertionError("oversized child list reached recursive materialisation")
        return original(value, active, depth)

    monkeypatch.setattr(quality_workflow, "_intake_evidence_data", normalize)


def _assert_oversized_child_payloads_rejected(
    result: PluginQualityResult, selected: PluginQualityRequest, request: dict[str, Any]
) -> None:
    copied = selected.model_copy(update={"children": selected.children * 129})
    for value in (request, copied):
        with pytest.raises(ValidationError, match="child count"):
            PluginQualityRequest.model_validate(value)
    envelope = result.model_copy(update={"request": copied})
    raw_envelope = {**result.model_dump(mode="json"), "request": request}
    for submitted in (envelope, raw_envelope):
        with pytest.raises(ValidationError, match="child count"):
            PluginQualityResult.model_validate(submitted)


def test_combined_retention_budget_returns_typed_blocker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, request, passed = _passed(tmp_path)
    monkeypatch.setattr(models, "PLUGIN_QUALITY_RESULT_MAX_BYTES", _component_retention_limit(passed))
    assessments = _retained_assessments(passed)
    result = asyncio.run(
        service.check_plugin_quality(root, request, assessments=assessments, presentation_request=None)
    )

    assert result.blocker is not None
    # The stopped child or presentation path must also enforce combined evidence size.
    assert result.blocker.code == "plugin_quality_input_invalid"
    assert result.request is None


def test_request_default_expansion_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.models import plugin_quality as models

    root, request, _assessments, _presentation = _plugin(tmp_path)
    typed = models.PluginQualityRequest.model_validate(request)
    raw_size = models.bounded_json_size(request, 1_048_576)
    normalized_size = models.bounded_json_size(typed, 1_048_576)
    assert normalized_size > raw_size
    monkeypatch.setattr(models, "PLUGIN_QUALITY_REQUEST_MAX_BYTES", raw_size)
    result = asyncio.run(service.check_plugin_quality(root, request))
    assert _fixture_present(result.blocker).code == "plugin_quality_request_invalid" and result.request is None
    monkeypatch.setattr(models, "PLUGIN_QUALITY_REQUEST_MAX_BYTES", normalized_size)
    assert models.PluginQualityRequest.model_validate(request) == typed
    assert models.PluginQualityRequest.model_validate(typed) == typed


@pytest.mark.parametrize("route_name", ["request", "presentation"])
def test_raw_budget_precedes_materialisation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route_name: str) -> None:
    root, request, assessments, presentation = _plugin(tmp_path)
    _reject_recursive_materialisation(monkeypatch)
    oversized = {"unexpected": "x" * 1_048_576}
    result = asyncio.run(
        service.check_plugin_quality(
            root,
            oversized if route_name == "request" else request,
            assessments=assessments,
            presentation_request=oversized if route_name == "presentation" else presentation,
        )
    )
    assert _fixture_present(result.blocker).code == "plugin_quality_request_invalid"


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX fork boundary")
def test_warmed_workers_recover_after_process_fork() -> None:
    """A disposable subprocess proves child admission after both parent workers start."""
    result = subprocess.run(
        [sys.executable, "-c", _FORK_SCRIPT], capture_output=True, text=True, timeout=12, check=False
    )
    assert result.returncode == 0, result.stderr


def test_concurrent_admission_is_bounded_until_cancelled_workers_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Overflow never submits work; cancellation cannot release an active worker slot."""
    root, request, assessments, presentation = _plugin(tmp_path)
    workers = _OccupiedWorkers()
    with monkeypatch.context() as patch:
        patch.setattr(service, "_run_plugin_quality", workers.work)
        asyncio.run(_check_occupied_workers(workers, root, request, assessments))

    recovered = asyncio.run(
        service.check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )
    assert recovered.status == "local_checks_passed"


def test_contract_sized_many_record_assessment_returns_a_result(tmp_path: Path) -> None:
    """An under-eight-MiB review cannot crash composition at a scalar-count limit."""
    root, request, assessments, presentation = _plugin(tmp_path)
    assessment = _fixture_mapping(next(iter(assessments.values())))
    _extend_assessment_evidence(assessment)
    normalized = ContentReviewAssessment.model_validate(assessment)
    assert len(normalized.model_dump_json().encode()) < CONTENT_REVIEW_ASSESSMENT_MAX_BYTES

    result = asyncio.run(
        service.check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )
    assert result.status == "local_checks_passed"
    _scan_large_assessment_map(assessment)


def test_source_capture_does_not_block_the_callers_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real caller continues while the first synchronous filesystem capture waits."""
    root, request, assessments, presentation = _plugin(tmp_path)
    entered, release = _pause_capture(monkeypatch)
    quality = service.check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    asyncio.run(_exercise_paused_capture(quality, entered, release))


def test_cancellation_releases_caller_and_read_only_worker_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancellation does not pretend that Python can forcibly stop filesystem work."""
    root, request, assessments, presentation = _plugin(tmp_path)
    completion = _PausedQualityRun()
    monkeypatch.setattr(service, "_run_plugin_quality", completion.run)
    quality = service.check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    asyncio.run(_cancel_paused_worker(quality, completion))

    result = completion.results[0]
    assert result.status == "local_checks_passed" and result.mutation_performed is False


def test_excess_assessment_keys_stop_before_materialization(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject excessive keys before attempting a duplicate hash-table allocation."""
    root, request, _assessments, _presentation = _plugin(tmp_path)

    def materialize_keys(*args: object) -> object:
        raise AssertionError("excess keys were copied before count rejection")

    monkeypatch.setattr(service, "set", materialize_keys, raising=False)
    supplied: dict[str, object] = {"unrequested-one": {}, "unrequested-two": {}}
    result = asyncio.run(service.check_plugin_quality(root, request, assessments=supplied))
    assert _fixture_present(result.blocker).code == "plugin_quality_assessments_invalid"
    assert not result.children and result.presentation is None
    assert "unrequested-one" not in result.model_dump_json()


def test_excess_child_count_stops_before_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An oversized concrete child list is rejected without reading its members."""
    root, request, _assessments, _presentation = _plugin(tmp_path)
    selected = PluginQualityRequest.model_validate(request)
    _reject_oversized_child_traversal(monkeypatch)
    request["children"] = _fixture_list(request["children"]) * 129

    result = asyncio.run(service.check_plugin_quality(root, request))
    assert _fixture_present(result.blocker).code == "plugin_quality_request_invalid"
    assert result.request is None
    _assert_oversized_child_payloads_rejected(result, selected, request)
