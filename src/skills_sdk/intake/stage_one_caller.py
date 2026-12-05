"""Bound the caller's wait for a synchronous Stage 1 intake attempt."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from math import isfinite
from threading import BoundedSemaphore, Event
from time import monotonic
from typing import Literal, Protocol

from skills_sdk.intake.stage_one import stage_one_intake
from skills_sdk.intake.stage_one_contracts import (
    StageOneEvidenceConfirmation,
    StageOneEvidenceView,
    StageOneResult,
    StageOneSelection,
)

type _StopStatus = Literal["timed_out", "cancelled", "capacity_exceeded"]


@dataclass(frozen=True, slots=True)
class StageOneAttemptStopped:
    """A caller outcome that carries no Stage 1 result or handoff."""

    status: _StopStatus


type StageOneAttemptResult = StageOneResult | StageOneAttemptStopped


class StageOneDeadlineVerifier(Protocol):
    """Verifier adapter that applies the supplied remaining budget to its request."""

    def open_view(self, selection: StageOneSelection, *, timeout_seconds: float) -> StageOneEvidenceView | None:
        """Authenticate and open the evidence view within the remaining budget."""

    def confirm(
        self, selection: StageOneSelection, version: str, *, timeout_seconds: float
    ) -> StageOneEvidenceConfirmation | None:
        """Confirm the view within the remaining budget."""


@dataclass(frozen=True, slots=True)
class _AttemptBudget:
    deadline: float
    abandoned: Event = field(default_factory=Event)

    def remaining(self) -> float:
        return 0.0 if self.abandoned.is_set() else max(0.0, self.deadline - monotonic())


@dataclass(frozen=True, slots=True)
class _AttemptVerifier:
    adapter: StageOneDeadlineVerifier
    budget: _AttemptBudget

    def open_view(self, selection: StageOneSelection) -> StageOneEvidenceView | None:
        remaining = self.budget.remaining()
        return self.adapter.open_view(selection, timeout_seconds=remaining) if remaining else None

    def confirm(self, selection: StageOneSelection, version: str) -> StageOneEvidenceConfirmation | None:
        remaining = self.budget.remaining()
        return self.adapter.confirm(selection, version, timeout_seconds=remaining) if remaining else None


class StageOneCaller:
    """Run local intake in a bounded pool and discard unobserved late results."""

    def __init__(self, *, max_workers: int = 2) -> None:
        if type(max_workers) is not int or max_workers < 1:
            raise ValueError("max_workers must be a positive integer")
        self._slots = BoundedSemaphore(max_workers)
        self._workers = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="stage-one")

    async def run(
        self,
        request: object,
        *,
        verifier: StageOneDeadlineVerifier,
        timeout_seconds: float,
        cancel: asyncio.Event | None = None,
    ) -> StageOneAttemptResult:
        """Wait for one attempt. Task cancellation propagates as CancelledError."""
        budget = _AttemptBudget(_deadline(timeout_seconds))
        if stopped := _stopped(budget, cancel):
            return stopped
        if (future := self._submit(request, _AttemptVerifier(verifier, budget))) is None:
            return StageOneAttemptStopped("capacity_exceeded")
        return await _await_attempt(future, budget, cancel)

    def close(self) -> None:
        """Close submissions and let running work finish without waiting for it."""
        self._workers.shutdown(wait=False)

    def _submit(self, request: object, verifier: _AttemptVerifier) -> Future[StageOneAttemptResult] | None:
        if not self._slots.acquire(blocking=False):
            return None
        try:
            future = self._workers.submit(copy_context().run, _run_attempt, request, verifier)
        except RuntimeError:
            self._slots.release()
            raise
        future.add_done_callback(self._release)
        return future

    def _release(self, _: Future[StageOneAttemptResult]) -> None:
        self._slots.release()


def _deadline(timeout_seconds: float) -> float:
    started = monotonic()
    if type(timeout_seconds) not in (int, float):
        raise ValueError("timeout_seconds must be a positive finite number")
    try:
        deadline = started + timeout_seconds
    except OverflowError as error:
        raise ValueError("timeout_seconds must be a positive finite number") from error
    if not isfinite(deadline) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be a positive finite number")
    return deadline


def _run_attempt(request: object, verifier: _AttemptVerifier) -> StageOneAttemptResult:
    if not verifier.budget.remaining():
        return StageOneAttemptStopped("timed_out")
    return stage_one_intake(request, verifier=verifier)


async def _await_attempt(
    future: Future[StageOneAttemptResult], budget: _AttemptBudget, cancel: asyncio.Event | None
) -> StageOneAttemptResult:
    worker = asyncio.wrap_future(future)
    worker.add_done_callback(_observe_detached_error)
    cancellation = None if cancel is None else asyncio.create_task(cancel.wait())
    try:
        return await _wait_for_result(worker, budget, cancel, cancellation)
    finally:
        budget.abandoned.set()
        if cancellation is not None:
            cancellation.cancel()


async def _wait_for_result(
    worker: asyncio.Future[StageOneAttemptResult],
    budget: _AttemptBudget,
    cancel: asyncio.Event | None,
    cancellation: asyncio.Task[bool] | None,
) -> StageOneAttemptResult:
    waiters = (worker,) if cancellation is None else (worker, cancellation)
    while True:
        if stopped := _stopped(budget, cancel, cancellation):
            return stopped
        if worker.done():
            return worker.result()
        await asyncio.wait(waiters, timeout=budget.remaining(), return_when=asyncio.FIRST_COMPLETED)


def _stopped(
    budget: _AttemptBudget, cancel: asyncio.Event | None, cancellation: asyncio.Task[bool] | None = None
) -> StageOneAttemptStopped | None:
    signalled = cancel is not None and cancel.is_set()
    observed = cancellation is not None and cancellation.done()
    if any((signalled, observed)):
        return StageOneAttemptStopped("cancelled")
    return None if budget.remaining() else StageOneAttemptStopped("timed_out")


def _observe_detached_error(worker: asyncio.Future[StageOneAttemptResult]) -> None:
    if not worker.cancelled():
        worker.exception()


__all__ = [
    "StageOneAttemptResult",
    "StageOneAttemptStopped",
    "StageOneCaller",
    "StageOneDeadlineVerifier",
]
