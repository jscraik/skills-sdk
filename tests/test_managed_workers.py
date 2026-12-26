"""A failed worker start must never leak a rejected attempt into a later retry."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import BoundedSemaphore, Thread
from unittest.mock import Mock, patch

import pytest
from test_managed_admission import _Authority
from test_managed_plugin_report import EXPECTED
from test_skillspector import _profile

from skills_sdk.core._workers import WorkerUnavailable
from skills_sdk.evaluation import plugin_quality
from skills_sdk.host import managed_admission as admission
from skills_sdk.intake import stage_one_caller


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
    with ThreadPoolExecutor(max_workers=1) as pool:
        monkeypatch.setattr(plugin_quality._WORK_STATE, "executor", pool)
        monkeypatch.setattr(plugin_quality._WORK_STATE, "slots", BoundedSemaphore(1))
        with (
            patch.object(Thread, "start", side_effect=RuntimeError("worker unavailable")),
            pytest.raises(WorkerUnavailable),
        ):
            asyncio.run(plugin_quality.check_plugin_quality(tmp_path, "rejected"))
        asyncio.run(plugin_quality.check_plugin_quality(tmp_path, "retry"))
    assert [call.args[1] for call in observed.call_args_list] == ["retry"]


def test_rejected_admission_callback_never_runs_on_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        monkeypatch.setattr(admission._WORK_STATE, "executor", pool)
        monkeypatch.setattr(admission._WORK_STATE, "slots", BoundedSemaphore(1))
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
