"""Exercise the caller's boundary around real Stage 1 intake gates."""

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Literal

import pytest
from test_stage_one_intake import _standalone, _Verifier, _whole_plugin

import skills_sdk.intake.stage_one as stage_one
import skills_sdk.intake.stage_one_caller as caller_module
from skills_sdk.intake import StageOneCaller
from skills_sdk.intake.stage_one_caller import StageOneAttemptResult, StageOneAttemptStopped
from skills_sdk.intake.stage_one_contracts import (
    StageOneBlocked,
    StageOneEvidenceConfirmation,
    StageOneEvidenceView,
    StageOneReady,
    StageOneRequest,
    StageOneSelection,
)
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package

type _Gate = Literal["B", "D", "E", "H"]


@dataclass
class _Pause:
    loop: asyncio.AbstractEventLoop = field(default_factory=asyncio.get_running_loop)
    entered: asyncio.Event = field(default_factory=asyncio.Event)
    release: Event = field(default_factory=Event)

    def once(self) -> None:
        self.loop.call_soon_threadsafe(self.entered.set)
        assert self.release.wait(8), "test did not release the blocked worker"


@dataclass
class _BudgetVerifier:
    gate: _Gate | None = None
    pause: _Pause | None = None
    delegate: _Verifier = field(default_factory=_Verifier)
    budgets: list[float] = field(default_factory=list)

    def open_view(self, selection: StageOneSelection, *, timeout_seconds: float) -> StageOneEvidenceView:
        self.budgets.append(timeout_seconds)
        self._pause_at("E")
        return self.delegate.open_view(selection)

    def confirm(
        self, selection: StageOneSelection, version: str, *, timeout_seconds: float
    ) -> StageOneEvidenceConfirmation | None:
        self.budgets.append(timeout_seconds)
        self._pause_at("H")
        return self.delegate.confirm(selection, version)

    def _pause_at(self, gate: _Gate) -> None:
        if self.gate == gate and self.pause is not None:
            self.pause.once()


def _stall_capture(monkeypatch: pytest.MonkeyPatch, root: Path, pause: _Pause) -> None:
    def capture(
        path: Path, *, source_revision: str, policy: SkillValidationPolicy | None = None
    ) -> SkillPackageValidation:
        if path == root:
            pause.once()
        return validate_skill_package(path, source_revision=source_revision, policy=policy)

    monkeypatch.setattr(stage_one, "validate_skill_package", capture)


async def _retry(caller: StageOneCaller, request: StageOneRequest, verifier: _BudgetVerifier) -> StageOneAttemptResult:
    async with asyncio.timeout(5):
        while True:
            result = await caller.run(request, verifier=verifier, timeout_seconds=3)
            if result != StageOneAttemptStopped("capacity_exceeded"):
                return result
            await asyncio.sleep(0.01)


async def _assert_timeout(gate: _Gate, request: StageOneRequest, pause: _Pause, caller: StageOneCaller) -> None:
    verifier = _BudgetVerifier(gate, pause)
    attempt = asyncio.create_task(caller.run(request, verifier=verifier, timeout_seconds=1))
    await asyncio.wait_for(pause.entered.wait(), 4)
    assert await asyncio.wait_for(attempt, 4) == StageOneAttemptStopped("timed_out")
    refused = await caller.run(request, verifier=verifier, timeout_seconds=1)
    assert refused == StageOneAttemptStopped("capacity_exceeded")
    pause.release.set()
    fresh = _BudgetVerifier()
    assert isinstance(await _retry(caller, request, fresh), StageOneReady)
    assert fresh.delegate.calls == ["open", "17"]
    expected_calls = {"B": [], "D": [], "E": ["open"], "H": ["open", "17"]}
    assert verifier.delegate.calls == expected_calls[gate]


@pytest.mark.parametrize("gate", ["B", "D", "E", "H"])
def test_silent_gate_times_out_and_holds_capacity_until_exit(
    gate: _Gate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _standalone(tmp_path, "update" if gate == "D" else "create")
    asyncio.run(_run_timeout(gate, request, monkeypatch))


async def _run_timeout(gate: _Gate, request: StageOneRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    pause = _Pause()
    if gate in ("B", "D"):
        _stall_capture(monkeypatch, request.baseline.root if request.baseline else request.root, pause)
    caller = StageOneCaller(max_workers=1)
    try:
        await _assert_timeout(gate, request, pause, caller)
    finally:
        pause.release.set()
        caller.close()


async def _cancel_confirmation(caller: StageOneCaller, request: StageOneRequest, pause: _Pause) -> None:
    cancel: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    verifier = _BudgetVerifier("H", pause)
    attempt = asyncio.create_task(caller.run(request, verifier=verifier, timeout_seconds=4, cancel=cancel))
    await asyncio.wait_for(pause.entered.wait(), 3)
    cancel.cancel()
    assert await asyncio.wait_for(attempt, 2) == StageOneAttemptStopped("cancelled")
    assert await caller.run(request, verifier=verifier, timeout_seconds=1) == StageOneAttemptStopped(
        "capacity_exceeded"
    )
    pause.release.set()
    await _assert_retry_recaptures(caller, request)


async def _assert_retry_recaptures(caller: StageOneCaller, request: StageOneRequest) -> None:
    entrypoint = request.root / "SKILL.md"
    original = entrypoint.read_bytes()
    verifier = _BudgetVerifier()
    entrypoint.write_bytes(original + b"\nContent changed after cancellation.\n")
    try:
        result = await _retry(caller, request, verifier)
        assert isinstance(result, StageOneBlocked) and result.code == "stage_one_candidate_mismatch"
        assert verifier.budgets == []
    finally:
        entrypoint.write_bytes(original)
    assert isinstance(await _retry(caller, request, verifier), StageOneReady)
    assert verifier.delegate.calls == ["open", "17"]


def test_cancel_withholds_a_late_successful_confirmation(tmp_path: Path) -> None:
    asyncio.run(_run_cancellation(_standalone(tmp_path)))


async def _run_cancellation(request: StageOneRequest) -> None:
    pause = _Pause()
    caller = StageOneCaller(max_workers=1)
    try:
        await _cancel_confirmation(caller, request, pause)
    finally:
        pause.release.set()
        caller.close()


def test_native_task_cancellation_propagates_and_leaves_worker_counted(tmp_path: Path) -> None:
    asyncio.run(_run_native_cancellation(_standalone(tmp_path)))


async def _run_native_cancellation(request: StageOneRequest) -> None:
    pause = _Pause()
    caller = StageOneCaller(max_workers=1)
    verifier = _BudgetVerifier("H", pause)
    try:
        attempt = asyncio.create_task(caller.run(request, verifier=verifier, timeout_seconds=5))
        await asyncio.wait_for(pause.entered.wait(), 3)
        attempt.cancel()
        with pytest.raises(asyncio.CancelledError):
            await attempt
        rejected = await caller.run(request, verifier=verifier, timeout_seconds=1)
        assert rejected == StageOneAttemptStopped("capacity_exceeded")
    finally:
        pause.release.set()
        caller.close()


def test_both_verifier_calls_use_one_budget_and_handoff_is_returned(tmp_path: Path) -> None:
    request = _whole_plugin(tmp_path)
    verifier = _BudgetVerifier()
    caller = StageOneCaller()
    try:
        result = asyncio.run(caller.run(request, verifier=verifier, timeout_seconds=5))
    finally:
        caller.close()
    assert isinstance(result, StageOneReady) and result.handoff.command == "check-plugin-quality"
    opened, confirmed = verifier.budgets
    assert 0 < confirmed < opened <= 5


def test_prompt_blocker_is_preserved(tmp_path: Path) -> None:
    request = _standalone(tmp_path).model_copy(update={"source_family": "recovery-archive"})
    verifier = _BudgetVerifier()
    caller = StageOneCaller()
    try:
        result = asyncio.run(caller.run(request, verifier=verifier, timeout_seconds=3))
    finally:
        caller.close()
    assert isinstance(result, StageOneBlocked) and result.code == "stage_one_unsupported_route"
    assert verifier.budgets == []


def test_pre_cancelled_attempt_does_not_open_evidence(tmp_path: Path) -> None:
    request = _standalone(tmp_path)
    verifier = _BudgetVerifier()
    caller = StageOneCaller()
    try:
        result = asyncio.run(_run_pre_cancelled(caller, request, verifier))
    finally:
        caller.close()
    assert result == StageOneAttemptStopped("cancelled") and verifier.budgets == []


async def _run_pre_cancelled(
    caller: StageOneCaller, request: StageOneRequest, verifier: _BudgetVerifier
) -> StageOneAttemptResult:
    cancel: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    cancel.set_result(None)
    return await caller.run(request, verifier=verifier, timeout_seconds=3, cancel=cancel)


def test_cancel_signal_from_another_loop_is_rejected() -> None:
    loop = asyncio.new_event_loop()
    caller = StageOneCaller()
    try:
        with pytest.raises(ValueError, match="caller's running event loop"):
            asyncio.run(caller.run(None, verifier=_BudgetVerifier(), timeout_seconds=3, cancel=loop.create_future()))
    finally:
        loop.close()
        caller.close()


@pytest.mark.parametrize("seconds", [0, -1, float("inf"), float("nan"), True, 10**500])
def test_invalid_deadline_does_not_submit(seconds: float) -> None:
    caller = StageOneCaller()
    try:
        with pytest.raises(ValueError, match="positive finite"):
            asyncio.run(caller.run(None, verifier=_BudgetVerifier(), timeout_seconds=seconds))
    finally:
        caller.close()


def test_result_observed_after_deadline_is_discarded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _standalone(tmp_path)
    clock = [100.0]
    monkeypatch.setattr(caller_module, "monotonic", lambda: clock[0])
    caller = StageOneCaller()
    try:
        result = asyncio.run(caller.run(request, verifier=_LateVerifier(clock=clock), timeout_seconds=5))
    finally:
        caller.close()
    assert result == StageOneAttemptStopped("timed_out")


@dataclass
class _LateVerifier(_BudgetVerifier):
    clock: list[float] = field(default_factory=list)

    def confirm(
        self, selection: StageOneSelection, version: str, *, timeout_seconds: float
    ) -> StageOneEvidenceConfirmation | None:
        accepted = super().confirm(selection, version, timeout_seconds=timeout_seconds)
        self.clock[0] += timeout_seconds
        return accepted


def test_cancellation_before_observing_worker_wins(tmp_path: Path) -> None:
    ready = stage_one.stage_one_intake(_standalone(tmp_path), verifier=_Verifier())
    assert isinstance(ready, StageOneReady)
    asyncio.run(_cancellation_race(ready))


async def _cancellation_race(ready: StageOneReady) -> None:
    loop = asyncio.get_running_loop()
    worker: asyncio.Future[StageOneAttemptResult] = loop.create_future()
    cancel: asyncio.Future[None] = loop.create_future()
    budget = caller_module._AttemptBudget(caller_module.monotonic() + 5)
    observer = asyncio.create_task(caller_module._wait_for_result(worker, budget, cancel))
    await asyncio.sleep(0)
    worker.set_result(ready)
    loop.call_soon(cancel.cancel)
    assert await observer == StageOneAttemptStopped("cancelled")


def test_deadline_expiring_during_result_read_discards_handoff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ready = stage_one.stage_one_intake(_standalone(tmp_path), verifier=_Verifier())
    assert isinstance(ready, StageOneReady)
    clock = [100.0]
    monkeypatch.setattr(caller_module, "monotonic", lambda: clock[0])
    assert asyncio.run(_read_at_deadline(ready, clock)) == StageOneAttemptStopped("timed_out")


async def _read_at_deadline(ready: StageOneReady, clock: list[float]) -> StageOneAttemptResult:
    worker = _ResultReadFuture(clock)
    worker.set_result(ready)
    return await caller_module._wait_for_result(worker, caller_module._AttemptBudget(105.0), None)


class _ResultReadFuture(asyncio.Future[StageOneAttemptResult]):
    def __init__(self, clock: list[float]) -> None:
        super().__init__()
        self.clock = clock

    def result(self) -> StageOneAttemptResult:
        self.clock[0] = 105.0
        return super().result()
