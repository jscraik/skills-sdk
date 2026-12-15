"""Exercise provider call cancellation and ownership with local async adapters."""

from __future__ import annotations

import asyncio
import gc
import io
import subprocess
import sys
import weakref
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import pytest
from test_provider_call import FakeAdapter, _provider_request

from skills_sdk.providers import (
    ProviderAdapterChunk,
    ProviderAdapterComplete,
    ProviderAdapterStreamItem,
    ProviderAdapterTerminal,
    ProviderCallLimits,
    ProviderCallOutcome,
    execute_provider_call,
)
from skills_sdk.providers.types import AsyncioProviderCallClock


async def _assert_caller_cancellation(
    task: asyncio.Task[ProviderCallOutcome], started: asyncio.Event, release: asyncio.Event
) -> None:
    """Bound phase entry and cancellation, releasing owned work even on failure."""
    phase = asyncio.create_task(started.wait())
    try:
        await _wait_for_phase_entry(task, phase)
        task.cancel()
        await _assert_task_cancelled(task)
    finally:
        release.set()
        await _settle_test_tasks(task, phase)


async def _wait_for_phase_entry(task: asyncio.Task[Any], phase: asyncio.Task[Any]) -> None:
    done, _ = await asyncio.wait({task, phase}, timeout=1, return_when=asyncio.FIRST_COMPLETED)
    assert phase in done and not task.done(), "provider call did not remain active at the expected phase"


async def _assert_task_cancelled(task: asyncio.Task[Any]) -> None:
    done, _ = await asyncio.wait({task}, timeout=1)
    assert task in done, "caller cancellation did not finish within the test deadline"
    with pytest.raises(asyncio.CancelledError):
        await task


async def _settle_test_tasks(task: asyncio.Task[Any], phase: asyncio.Task[Any]) -> None:
    phase.cancel()
    task.cancel()
    done, _ = await asyncio.wait({task, phase}, timeout=1)
    assert done == {task, phase}, "owned test tasks did not finish during teardown"
    for owned in done:
        if not owned.cancelled():
            owned.exception()


def _run_cancellation_scenario(name: str, *, timeout: float = 15) -> None:
    script = (
        "import asyncio, sys; "
        "import test_provider_call_cancellation as cases; "
        "asyncio.run(getattr(cases, sys.argv[1])())"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, name],
        cwd=Path(__file__).resolve().parent,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    assert result.returncode == 0, f"{name} failed:\n{result.stdout}\n{result.stderr}"


async def _cleanup_cancellation_scenario() -> None:
    request = _provider_request(None)
    started, release = asyncio.Event(), asyncio.Event()

    class SlowCleanupAdapter(FakeAdapter):
        async def cleanup(self) -> None:
            self.cleanup_calls += 1
            started.set()
            await release.wait()

    adapter = SlowCleanupAdapter(request)
    task = asyncio.create_task(execute_provider_call(request, None, adapter))
    await _assert_caller_cancellation(task, started, release)
    assert adapter.cleanup_calls == 1


class _StalledStreamAdapter(FakeAdapter):
    def __init__(self, request: Any, started: asyncio.Event, release: asyncio.Event) -> None:
        super().__init__(request, mode="stream")
        self.started = started
        self.release = release

    async def _stalled(self) -> AsyncIterator[ProviderAdapterStreamItem]:
        self.stream_pulls += 1
        self.started.set()
        await self.release.wait()
        yield ProviderAdapterChunk("late")

    async def stream(self, request: object, input_payload: object) -> AsyncIterator[ProviderAdapterStreamItem]:
        return self._stalled()


async def _stream_cancellation_scenario() -> None:
    request = _provider_request(None)
    started, release = asyncio.Event(), asyncio.Event()
    adapter = _StalledStreamAdapter(request, started, release)
    task = asyncio.create_task(execute_provider_call(request, None, adapter))
    await _assert_caller_cancellation(task, started, release)
    assert adapter.stream_pulls == adapter.cleanup_calls == 1


def test_caller_cancellation_during_cleanup_is_not_swallowed() -> None:
    _run_cancellation_scenario("_cleanup_cancellation_scenario")


def test_caller_cancellation_during_stalled_stream_stops_pulls_and_cleans_up() -> None:
    _run_cancellation_scenario("_stream_cancellation_scenario")


async def _resistant_cancellation_scenario() -> None:
    started, release = asyncio.Event(), asyncio.Event()

    async def resistant() -> ProviderCallOutcome:
        started.set()
        while True:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                print("resistant task ignored cancellation", flush=True)

    task = asyncio.create_task(resistant())
    await _assert_caller_cancellation(task, started, release)


def test_cancellation_scenario_deadline_stops_resistant_task() -> None:
    with pytest.raises(subprocess.TimeoutExpired) as exc:
        _run_cancellation_scenario("_resistant_cancellation_scenario")
    output = exc.value.stdout or b""
    if isinstance(output, str):
        output = output.encode()
    assert output.count(b"resistant task ignored cancellation") >= 2


class _ResistantHookAdapter(FakeAdapter):
    def __init__(self, request: Any, phase: Literal["factory", "complete", "cleanup"]) -> None:
        super().__init__(request, mode="complete" if phase == "complete" else "stream")
        self.phase = phase
        self.cancelled = asyncio.Event()
        self.release = asyncio.Event()
        self.cleaned = asyncio.Event()

    async def _stall(self) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            await self.release.wait()

    async def complete(self, request: object, input_payload: object) -> ProviderAdapterComplete:
        await self._stall()
        return ProviderAdapterComplete("late", ("evidence/complete",))

    async def stream(self, request: object, input_payload: object) -> AsyncIterator[ProviderAdapterStreamItem]:
        if self.phase == "factory":
            await self._stall()
        return self.events()

    async def events(self) -> AsyncIterator[ProviderAdapterStreamItem]:
        yield ProviderAdapterTerminal(("evidence/stream",))

    async def cleanup(self) -> None:
        self.cleanup_calls += 1
        if self.phase == "cleanup":
            await self._stall()
        self.cleaned.set()


@pytest.mark.parametrize("phase", ["factory", "complete", "cleanup"])
def test_cancellation_resistant_hook_does_not_hold_receipt_past_deadline(
    phase: Literal["factory", "complete", "cleanup"],
) -> None:
    asyncio.run(_resistant_hook_scenario(phase))


async def _resistant_hook_scenario(phase: Literal["factory", "complete", "cleanup"]) -> None:
    request = _provider_request(None)
    adapter = _ResistantHookAdapter(request, phase)
    limits = ProviderCallLimits(overall_seconds=0.02, cleanup_seconds=0.02)
    task = asyncio.create_task(execute_provider_call(request, None, adapter, limits=limits))
    try:
        await asyncio.wait_for(adapter.cancelled.wait(), 1)
        done, _ = await asyncio.wait({task}, timeout=0.2)
    finally:
        adapter.release.set()
    outcome = await asyncio.wait_for(task, 1)
    await asyncio.wait_for(adapter.cleaned.wait(), 1)
    assert task in done, "receipt remained blocked by a cancellation-resistant hook"
    assert adapter.cleanup_calls == 1
    _assert_resistant_hook_outcome(outcome, phase)


def _assert_resistant_hook_outcome(outcome: ProviderCallOutcome, phase: str) -> None:
    result = outcome.public_result
    assert result.cleanup_succeeded is False
    assert result.cleanup_error_code == "cleanup_failed"
    if phase != "cleanup":
        assert result.execution.error is not None
        assert result.execution.error.code == "provider_call_timeout"
        assert outcome.complete_text is None
    else:
        assert result.status == "completed"


class _FixedNowClock(AsyncioProviderCallClock):
    def now(self) -> datetime:
        return datetime(2026, 9, 8, 10, 0, tzinfo=UTC)


class _ConcurrentSlowAdapter(FakeAdapter):
    def __init__(self, request: Any) -> None:
        super().__init__(request)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def complete(self, request: object, input_payload: object) -> ProviderAdapterComplete:
        self.started.set()
        await self.release.wait()
        return ProviderAdapterComplete("slow", ("evidence/complete",))


@pytest.mark.parametrize("inherited", [False, True])
def test_default_clock_keeps_concurrent_call_cleanup_independent(inherited: bool) -> None:
    clock = _FixedNowClock() if inherited else AsyncioProviderCallClock()
    asyncio.run(_concurrent_cleanup_scenario(clock, inherited))


async def _concurrent_cleanup_scenario(clock: AsyncioProviderCallClock, inherited: bool) -> None:
    request = _provider_request(None)
    slow, fast = _ConcurrentSlowAdapter(request), FakeAdapter(request)
    task = asyncio.create_task(execute_provider_call(request, None, slow, clock=clock))
    await asyncio.wait_for(slow.started.wait(), 1)
    try:
        outcome = await asyncio.wait_for(execute_provider_call(request, None, fast, clock=clock), 0.2)
        assert outcome.public_result.cleanup_succeeded
        assert fast.cleanup_calls == 1 and slow.cleanup_calls == 0
        if inherited:
            assert outcome.public_result.execution.started_at == clock.now()
    finally:
        slow.release.set()
        await task
    assert slow.cleanup_calls == 1


class _DeferredCleanupAdapter(FakeAdapter):
    def __init__(self, request: Any) -> None:
        super().__init__(request)
        self.cancelled = asyncio.Event()
        self.cleaned = asyncio.Event()
        self.waiters: list[weakref.ReferenceType[asyncio.Future[None]]] = []

    async def _pause(self) -> None:
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.waiters.append(weakref.ref(waiter))
        await waiter

    async def cleanup(self) -> None:
        self.cleanup_calls += 1
        try:
            await self._pause()
        except asyncio.CancelledError:
            self.cancelled.set()
            await self._pause()
        self.cleaned.set()


def test_deferred_cleanup_remains_owned_after_receipt_and_garbage_collection() -> None:
    asyncio.run(_deferred_cleanup_scenario())


async def _deferred_cleanup_scenario() -> None:
    request = _provider_request(None)
    adapter = _DeferredCleanupAdapter(request)
    outcome = await execute_provider_call(request, None, adapter, limits=ProviderCallLimits(cleanup_seconds=0.01))
    await asyncio.wait_for(adapter.cancelled.wait(), 1)
    assert not outcome.public_result.cleanup_succeeded
    gc.collect()
    waiter = adapter.waiters[-1]()
    assert waiter is not None, "deferred cleanup task was garbage collected before completion"
    waiter.set_result(None)
    await asyncio.wait_for(adapter.cleaned.wait(), 1)
    assert adapter.cleanup_calls == 1


class _FinalizingStreamAdapter(FakeAdapter):
    def __init__(self, request: Any) -> None:
        super().__init__(request, mode="stream")
        self.started, self.finalizing, self.release, self.finished, self.cleaned = (asyncio.Event() for _ in range(5))
        self.buffer = io.StringIO()
        self.errors: list[str] = []

    async def stream(self, request: object, input_payload: object) -> AsyncIterator[ProviderAdapterStreamItem]:
        return self.events()

    async def events(self) -> AsyncIterator[ProviderAdapterStreamItem]:
        self.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await self._finalize()
        yield ProviderAdapterTerminal(("evidence/stream",))

    async def _finalize(self) -> None:
        self.finalizing.set()
        await self.release.wait()
        try:
            self.buffer.write("final record")
        except ValueError as error:
            self.errors.append(str(error))
        self.finished.set()

    async def cleanup(self) -> None:
        self.cleanup_calls += 1
        self.buffer.close()
        self.cleaned.set()


def test_caller_cancellation_defers_resource_cleanup_until_stream_finalizer_finishes() -> None:
    asyncio.run(_stream_finalization_scenario())


async def _stream_finalization_scenario() -> None:
    request = _provider_request(None)
    adapter = _FinalizingStreamAdapter(request)
    limits = ProviderCallLimits(cleanup_seconds=0.02)
    task = asyncio.create_task(execute_provider_call(request, None, adapter, limits=limits))
    returned_before_release, closed_before_release = await _cancel_finalizing_stream(task, adapter)
    await asyncio.wait_for(adapter.finished.wait(), 1)
    await asyncio.wait_for(adapter.cleaned.wait(), 1)
    assert returned_before_release, "caller cancellation did not return within the cleanup window"
    assert not closed_before_release, "cleanup closed the resource while finalization was still active"
    assert adapter.errors == []
    assert adapter.cleanup_calls == 1


async def _cancel_finalizing_stream(
    task: asyncio.Task[ProviderCallOutcome], adapter: _FinalizingStreamAdapter
) -> tuple[bool, bool]:
    await asyncio.wait_for(adapter.started.wait(), 1)
    task.cancel()
    try:
        await asyncio.wait_for(adapter.finalizing.wait(), 1)
        done, _ = await asyncio.wait({task}, timeout=0.2)
        closed_before_release = adapter.buffer.closed
    finally:
        adapter.release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    return task in done, closed_before_release
