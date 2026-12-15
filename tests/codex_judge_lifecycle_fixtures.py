"""Synthetic subprocess and failure fixtures for judge lifecycle tests."""

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Never

import pytest
from test_codex_judge import _events, _executable
from test_process_observation import ProcessObservation, assert_process_terminated, read_process

from skills_sdk.core.errors import ContractError
from skills_sdk.providers import _codex_judge_process, codex_judge
from skills_sdk.providers.codex_judge import CodexJudgeAdapter, CodexJudgeObservation, CodexJudgeSettings, _run


def _adapter(root: Path, behavior: str, *, workspace: Path | None = None) -> CodexJudgeAdapter:
    executable = _executable(root, behavior)
    return CodexJudgeAdapter(executable, workspace or root, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")


def _adapter_for_events(root: Path, events: list[dict[str, Any]]) -> CodexJudgeAdapter:
    raw = "\n".join(json.dumps(event) for event in events)
    return _adapter(root, "print(" + repr(raw) + ")")


async def _assess(adapter: CodexJudgeAdapter) -> CodexJudgeObservation:
    return await adapter.assess("Task", "Response", (("scope", "Scope"),))


def _stall_process_creation(monkeypatch: pytest.MonkeyPatch) -> tuple[asyncio.Event, list[bool]]:
    entered = asyncio.Event()
    exited: list[bool] = []

    async def stalled(*args: object, **kwargs: object) -> object:
        try:
            entered.set()
            await asyncio.Event().wait()
            raise AssertionError("unexpected wakeup")
        finally:
            exited.append(True)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", stalled)
    monkeypatch.setattr(os, "killpg", _unexpected_signal)
    return entered, exited


def _unexpected_signal(*args: object) -> None:
    pytest.fail("creation never returned an owned process group")


def _patch_delayed_pipe(monkeypatch: pytest.MonkeyPatch, startup_delay: float) -> None:
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "connect_read_pipe", _delay_call(loop.connect_read_pipe, startup_delay))


def _delay_call[**P, T](callback: Callable[P, Awaitable[T]], seconds: float) -> Callable[P, Awaitable[T]]:
    async def delayed(*args: P.args, **kwargs: P.kwargs) -> T:
        await asyncio.sleep(seconds)
        return await callback(*args, **kwargs)

    return delayed


async def _exercise_stalled_creation(
    root: Path, monkeypatch: pytest.MonkeyPatch, entered: asyncio.Event, external_cancel: bool, startup_delay: float
) -> None:
    _patch_delayed_pipe(monkeypatch, startup_delay)
    budget = 3 if external_cancel else 0.02
    operation = asyncio.create_task(_run((sys.executable, "-c", "pass"), root, b"", budget))
    if external_cancel:
        await _cancel_during_creation(entered, operation)
        return
    with pytest.raises(ContractError) as raised:
        await asyncio.wait_for(operation, 0.5)
    assert raised.value.code == "codex_judge_timeout"


async def _cancel_during_creation(entered: asyncio.Event, operation: asyncio.Task[bytes]) -> None:
    try:
        await asyncio.wait_for(entered.wait(), 1)
    finally:
        operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
    with pytest.raises(asyncio.CancelledError):
        await operation


def _replace_rationale(events: list[dict[str, Any]], rationale: str) -> None:
    verdict = json.loads(events[1]["item"]["text"])
    verdict["rationale"] = rationale
    events[1]["item"]["text"] = json.dumps(verdict)


def _invalid_events(invalid: str) -> list[dict[str, Any]]:
    events = [json.loads(line) for line in _events().splitlines()]
    if invalid.endswith("surrogate"):
        _replace_rationale(events, chr(0xD800 if invalid == "high_surrogate" else 0xDFFF))
    else:
        events[-1]["usage"] = _invalid_usage(invalid)
    return events


def _invalid_usage(invalid: str) -> dict[str, object]:
    if invalid.startswith("metadata"):
        surrogate = chr(0xDFFF if invalid == "metadata_low" else 0xD800)
        return {surrogate: "label"} if invalid == "metadata_key" else {"labels": [surrogate]}
    value = {"nan": float("nan"), "infinity": float("inf"), "negative_infinity": float("-inf")}[invalid]
    return {"tokens": value}


def _patch_scratch_teardown_failure(monkeypatch: pytest.MonkeyPatch, root: Path, primary: str) -> None:
    original = codex_judge.tempfile.TemporaryDirectory.cleanup

    def failed_cleanup(workspace: TemporaryDirectory[str]) -> None:
        original(workspace)
        raise PermissionError(str(root))

    monkeypatch.setattr(codex_judge.tempfile.TemporaryDirectory, "cleanup", failed_cleanup)
    monkeypatch.setattr(codex_judge, "_run", _synthetic_exchange(primary))


def _synthetic_exchange(primary: str) -> Callable[..., Awaitable[bytes]]:
    async def invoke(*args: object) -> bytes:
        if primary == "process":
            raise ContractError("codex_judge_process_failed", "Controlled process failure")
        if primary == "cancelled":
            raise asyncio.CancelledError
        return b"codex-cli 0.153.4" if args[2] == b"" else _events().encode()

    return invoke


def _assert_scratch_teardown_error(error: BaseException, primary: str) -> None:
    if isinstance(error, ContractError):
        expected = "codex_judge_process_failed" if primary == "process" else "codex_judge_cleanup_failed"
        assert error.code == expected
    else:
        assert "codex_judge_cleanup_failed" in error.__notes__


async def _assert_cleanup_error(adapter: CodexJudgeAdapter, code: str) -> None:
    with pytest.raises(ContractError) as raised:
        await adapter.cleanup()
    assert raised.value.code == code


def _patch_failed_drain(monkeypatch: pytest.MonkeyPatch, message: str) -> None:
    original = _codex_judge_process._discard_to_eof

    async def failed_drain(stream: asyncio.StreamReader) -> None:
        await original(stream)
        raise OSError(message)

    monkeypatch.setattr(_codex_judge_process, "_discard_to_eof", failed_drain)


def _patch_expired_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    async def expired(awaitable: Awaitable[object], timeout: float) -> object:
        await awaitable
        raise TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", expired)


def _patch_failed_termination(monkeypatch: pytest.MonkeyPatch, root: Path, later: str) -> None:
    original = codex_judge.JudgeSupervisor.stop

    def failed_termination(supervisor: codex_judge.JudgeSupervisor) -> None:
        original(supervisor)
        raise PermissionError(str(root))

    monkeypatch.setattr(codex_judge.JudgeSupervisor, "stop", failed_termination)
    if later == "drain":
        _patch_failed_drain(monkeypatch, "private drain failure")
    elif later == "timeout":
        _patch_expired_wait(monkeypatch)


def _assert_termination_error(error: ContractError, root: Path, later: str) -> None:
    assert error.code == "codex_judge_cleanup_failed"
    assert error.message == "Judge termination could not complete"
    if later != "none":
        assert len(error.details) == 1
        expected = "codex_judge_cleanup_timeout" if later == "timeout" else "codex_judge_cleanup_failed"
        assert error.details[0].code == expected
    assert str(root) not in str(error)


def _patch_scratch_setup_failure(monkeypatch: pytest.MonkeyPatch, parent: Path, failure: str) -> None:
    def denied(*args: object, **kwargs: object) -> Never:
        raise PermissionError(str(parent))

    if failure == "missing_parent":
        parent.rmdir()
    elif failure == "allocation_denied":
        monkeypatch.setattr(codex_judge.tempfile, "mkdtemp", denied)
    else:
        monkeypatch.setattr(Path, "write_text", denied)


def _assert_scratch_setup_error(error: ContractError, parent: Path, adapter: CodexJudgeAdapter) -> None:
    assert error.code == "codex_judge_workspace_unavailable"
    assert str(parent) not in str(error)
    assert str(parent) not in repr(error.details)
    assert error.__suppress_context__
    assert adapter.last_observation is None
    assert not list(parent.glob("sdk-judge-*"))


def _observable_adapter(root: Path) -> tuple[CodexJudgeAdapter, Path]:
    executable = _executable(
        root,
        "from pathlib import Path; import os; "
        "marker = Path(sys.argv[0]).with_suffix('.pid'); "
        "pending = marker.with_suffix('.pid.tmp'); "
        "pending.write_text(str(os.getpid())); pending.replace(marker); time.sleep(30)",
    )
    adapter = CodexJudgeAdapter(executable, root, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    return adapter, executable.with_suffix(".pid")


@dataclass(frozen=True)
class _DrainControl:
    drained: asyncio.Event
    release: asyncio.Event

    async def observe(self, marker: Path, mode: str) -> None:
        if not marker.exists():
            return
        self.drained.set()
        if mode == "cancelled_cleanup_waiter":
            await self.release.wait()
        if mode == "cleanup_failure":
            raise OSError("private post-drain failure")


def _patch_controlled_drain(monkeypatch: pytest.MonkeyPatch, marker: Path, mode: str) -> _DrainControl:
    control = _DrainControl(asyncio.Event(), asyncio.Event())
    original = _codex_judge_process._discard_to_eof

    async def controlled_drain(stream: asyncio.StreamReader) -> None:
        await original(stream)
        await control.observe(marker, mode)

    monkeypatch.setattr(_codex_judge_process, "_discard_to_eof", controlled_drain)
    return control


async def _cancel_running(adapter: CodexJudgeAdapter, marker: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    control = _patch_controlled_drain(monkeypatch, marker, mode)
    task = asyncio.create_task(_assess(adapter))
    try:
        pid, original = await _read_started_process(marker)
        await _request_assessment_cancellation(adapter, task, mode, control)
        with pytest.raises(asyncio.CancelledError):
            await task
        assert_process_terminated(pid, original)
    finally:
        control.release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _read_started_process(marker: Path) -> tuple[int, ProcessObservation]:
    for _ in range(500):
        if marker.exists():
            break
        await asyncio.sleep(0.01)
    assert marker.exists(), "fixture did not start"
    pid = int(marker.read_text())
    original = read_process(pid)
    assert original is not None, "fixture exited before cancellation"
    return pid, original


async def _request_assessment_cancellation(
    adapter: CodexJudgeAdapter,
    task: asyncio.Task[CodexJudgeObservation],
    mode: str,
    control: _DrainControl,
) -> None:
    if mode == "cancelled_cleanup_waiter":
        await _cancel_cleanup_waiter(adapter, task, control)
    elif mode == "cleanup_failure":
        await _assert_cleanup_error(adapter, "codex_judge_cleanup_failed")
    elif mode == "cleanup":
        await adapter.cleanup()
        assert task.done()
    else:
        task.cancel()


async def _cancel_cleanup_waiter(
    adapter: CodexJudgeAdapter,
    task: asyncio.Task[CodexJudgeObservation],
    control: _DrainControl,
) -> None:
    waiter = asyncio.create_task(adapter.cleanup())
    await asyncio.wait_for(control.drained.wait(), 2)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert not task.done()
    control.release.set()


async def _cancel_exchange(root: Path) -> None:
    argv = (sys.executable, "-c", "import time; time.sleep(30)")
    task = asyncio.create_task(_run(argv, root, b"", 5))
    await asyncio.sleep(0.1)
    task.cancel()
    await task


def _patch_cancelled_assessment(
    monkeypatch: pytest.MonkeyPatch, adapter: CodexJudgeAdapter, later_note: str | None
) -> None:
    notes = iter(("codex_judge_cleanup_timeout", later_note))

    async def cancelled(*args: object) -> object:
        error = asyncio.CancelledError()
        note = next(notes)
        if note is not None:
            error.add_note(note)
        raise error

    monkeypatch.setattr(adapter, "_assess", cancelled)


async def _assert_first_cancellation_failure(adapter: CodexJudgeAdapter) -> None:
    for _ in range(2):
        with pytest.raises(asyncio.CancelledError):
            await _assess(adapter)
    await _assert_cleanup_error(adapter, "codex_judge_cleanup_timeout")


async def _assert_cleanup_waits_for_assessment(monkeypatch: pytest.MonkeyPatch, adapter: CodexJudgeAdapter) -> None:
    started, stopped = _patch_pending_assessment(monkeypatch, adapter)
    task = asyncio.create_task(_assess(adapter))
    try:
        await started.wait()
        await adapter.cleanup()
        assert stopped.is_set() and task.done()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _patch_pending_assessment(
    monkeypatch: pytest.MonkeyPatch, adapter: CodexJudgeAdapter
) -> tuple[asyncio.Event, asyncio.Event]:
    started, stopped = asyncio.Event(), asyncio.Event()

    async def pending(*args: object) -> object:
        started.set()
        try:
            return await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.01)
            stopped.set()

    monkeypatch.setattr(adapter, "_assess", pending)
    return started, stopped


def _failing_exchange_adapter(root: Path, primary: str, previous: str | None) -> CodexJudgeAdapter:
    executable = root / "controlled-codex"
    action = {"success": "print('codex-cli 0.153.4')", "process": "sys.exit(7)", "timeout": "time.sleep(30)"}
    executable.write_text(f"#!{sys.executable}\nimport sys,time\n{action[primary]}\n")
    executable.chmod(0o755)
    adapter = CodexJudgeAdapter(
        executable, root, CodexJudgeSettings("model", "0.153.4", (), timeout_seconds=1), "Rubric"
    )
    adapter._cleanup_error = previous
    return adapter


async def _assert_remembered_teardown_failure(
    adapter: CodexJudgeAdapter, primary: str, previous: str | None, failure: str
) -> None:
    with pytest.raises(ContractError) as raised:
        await _assess(adapter)
    _assert_exchange_error(raised.value, primary, failure)
    for _ in range(2):
        await _assert_cleanup_error(adapter, previous or "codex_judge_cleanup_" + failure)


def _assert_exchange_error(error: ContractError, primary: str, failure: str) -> None:
    expected = {"success": "cleanup_" + failure, "process": "process_failed", "timeout": "timeout"}
    assert error.code == "codex_judge_" + expected[primary]
    if primary != "success":
        assert any(
            isinstance(item, ContractError) and item.code == "codex_judge_cleanup_" + failure for item in error.details
        )
