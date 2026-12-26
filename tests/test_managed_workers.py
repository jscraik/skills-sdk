"""A failed worker start must never leak a rejected attempt into a later retry."""

import asyncio
import gc
from collections.abc import Awaitable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from unittest.mock import AsyncMock, Mock, patch
from weakref import WeakSet

import pytest
from test_managed_admission import _Authority, _fixture_policy
from test_managed_plugin_report import EXPECTED
from test_skillspector import _profile
from test_stage_one_update import _update_request

from skills_sdk.core._workers import BoundedWorkers, WorkerUnavailable
from skills_sdk.evaluation import plugin_quality
from skills_sdk.host import managed_admission as admission
from skills_sdk.intake import stage_one_caller
from skills_sdk.intake.stage_one_contracts import StageOnePluginHandoff
from skills_sdk.models.plugin_quality import PluginQualityResult


def test_intake_rejects_only_the_failed_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    intake = stage_one_caller.StageOneCaller(max_workers=1)
    monkeypatch.setattr(admission._WORK_STATE, "intake", intake)
    observed = Mock(wraps=stage_one_caller.stage_one_intake)
    monkeypatch.setattr(stage_one_caller, "stage_one_intake", observed)
    policy = admission.ManagedPolicy(_Authority(), EXPECTED, _profile())
    try:
        with patch.object(Thread, "start", side_effect=RuntimeError("worker unavailable")):
            blocked = asyncio.run(admission.admit_managed_plugin({"rejected": True}, None, policy))
        assert blocked == admission.Decision("01", "admission_worker_unavailable")
        asyncio.run(admission.admit_managed_plugin({"retry": True}, None, policy))
    finally:
        intake.close()
    assert [call.args[0] for call in observed.call_args_list] == [{"retry": True}]


def test_rejected_quality_check_never_runs_on_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    observed = Mock(wraps=plugin_quality._run_plugin_quality)
    monkeypatch.setattr(plugin_quality, "_run_plugin_quality", observed)
    with closing(BoundedWorkers(1, "test")) as workers:
        monkeypatch.setattr(plugin_quality._WORK_STATE, "workers", workers)
        with (
            patch.object(Thread, "start", side_effect=RuntimeError("worker unavailable")),
            pytest.raises(WorkerUnavailable),
        ):
            asyncio.run(plugin_quality.check_plugin_quality(tmp_path, "rejected"))
        asyncio.run(plugin_quality.check_plugin_quality(tmp_path, "retry"))
    assert [call.args[1] for call in observed.call_args_list] == ["retry"]


def test_rejected_admission_callback_never_runs_on_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    with closing(BoundedWorkers(1, "test")) as workers:
        monkeypatch.setattr(admission._WORK_STATE, "workers", workers)
        with (
            patch.object(Thread, "start", side_effect=RuntimeError("worker unavailable")),
            pytest.raises(WorkerUnavailable),
        ):
            asyncio.run(admission._bounded(lambda _: calls.append("rejected"), 3))
        asyncio.run(admission._bounded(lambda _: calls.append("retry"), 3))
    assert calls == ["retry"]


def test_complete_but_late_handoff_is_not_admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([100.0, 100.0, 106.0])
    monkeypatch.setattr(admission, "monotonic", lambda: next(clock))
    with pytest.raises(TimeoutError, match="admission deadline expired"):
        asyncio.run(admission._bounded(lambda _: admission.Decision("03", "evaluation_preparation"), 5))


def test_failed_thread_starts_do_not_leave_work_in_the_retry_queue() -> None:
    failed: WeakSet[ThreadPoolExecutor] = WeakSet()
    with closing(BoundedWorkers(1, "test")) as workers:
        for _ in range(12):
            assert workers._pool is not None
            failed.add(workers._pool)
            with patch.object(Thread, "start", side_effect=RuntimeError()), pytest.raises(WorkerUnavailable):
                workers.submit(lambda: False)
        gc.collect()
        assert not failed
        result = workers.submit(lambda: True)
        assert result is not None and result.result(timeout=2)


def test_retiring_a_failed_pool_keeps_running_work_charged() -> None:
    release = Event()
    with closing(BoundedWorkers(2, "test")) as workers:
        running = workers.submit(lambda: release.wait(5))
        try:
            with patch.object(Thread, "start", side_effect=RuntimeError()), pytest.raises(WorkerUnavailable):
                workers.submit(lambda: False)
            replacement = workers.submit(lambda: release.wait(5))
            assert workers.submit(lambda: False) is None
        finally:
            release.set()
        assert running is not None and running.result(timeout=2)
        assert replacement is not None and replacement.result(timeout=2)
    with pytest.raises(WorkerUnavailable):
        workers.submit(lambda: False)


def test_quality_timeout_retains_the_running_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    verifier = _Authority()
    policy = _fixture_policy(monkeypatch, verifier)
    identity = asyncio.run(admission._identity(request, policy))
    monkeypatch.setattr(admission, "_identity", AsyncMock(return_value=identity))
    release = Event()
    monkeypatch.setattr(plugin_quality, "_run_plugin_quality", lambda *_: release.wait(4))
    with closing(BoundedWorkers(1, "test")) as workers, ExitStack() as cleanup:
        cleanup.callback(release.set)
        monkeypatch.setattr(plugin_quality._WORK_STATE, "workers", workers)
        attempt = admission.admit_managed_plugin(request, None, replace(policy, intake_timeout=0.25))
        assert asyncio.run(_with_guard(attempt)) == admission.Decision("02", "evidence_unavailable")
        assert not verifier.reviews and workers.submit(lambda: True) is None


async def _with_guard(attempt: Awaitable[admission.Decision]) -> admission.Decision:
    return await asyncio.wait_for(attempt, 2)


def test_late_quality_result_never_reaches_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    verifier = _Authority()
    policy = _fixture_policy(monkeypatch, verifier)
    check = admission._check
    monkeypatch.setattr(admission, "monotonic", lambda: 10.0)

    async def late(handoff: StageOnePluginHandoff) -> PluginQualityResult:
        result = await check(handoff)
        monkeypatch.setattr(admission, "monotonic", lambda: 41.0)
        return result

    monkeypatch.setattr(admission, "_check", late)
    attempt = admission.admit_managed_plugin(_update_request(tmp_path), None, policy)
    assert asyncio.run(attempt) == admission.Decision("02", "evidence_unavailable")
    assert not verifier.reviews


def test_busy_quality_worker_has_the_admission_retry_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    verifier = _Authority()
    policy = _fixture_policy(monkeypatch, verifier)
    monkeypatch.setattr(plugin_quality._WORK_STATE.workers, "submit", lambda _: None)
    attempt = admission.admit_managed_plugin(_update_request(tmp_path), None, policy)
    assert asyncio.run(attempt) == admission.Decision("02", "admission_capacity_exceeded")
    assert not verifier.reviews
