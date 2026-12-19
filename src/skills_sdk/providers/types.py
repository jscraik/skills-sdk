"""Injected adapter protocols and private values for offline provider calls."""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, Protocol, TypeVar, cast

from skills_sdk.models.provider_call import (
    ProviderCallPublicResult,
    ProviderCostObservation,
    TextProviderAdapterDescriptor,
)
from skills_sdk.models.provider_execution import ProviderExecutionRequest, ProviderUsageMetadata

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
_T = TypeVar("_T")

# Asyncio keeps only weak task references. This registry owns lifetime only;
# scheduling and cleanup ordering always use the separate per-call set.
_RETAINED_PROVIDER_TASKS: set[asyncio.Future[object]] = set()

_LIMIT_CEILINGS = MappingProxyType(
    {
        "input_bytes": 262_144,
        "metadata_bytes": 65_536,
        "nesting_depth": 32,
        "output_bytes": 1_048_576,
        "chunk_bytes": 16_384,
        "events": 4_096,
        "buffered_events": 8,
        "overall_seconds": 30.0,
        "idle_seconds": 5.0,
        "cleanup_seconds": 1.0,
    }
)


@dataclass(frozen=True, slots=True)
class ProviderCallLimits:
    """Caller-selected limits that may only tighten the SDK pilot defaults."""

    input_bytes: int = 262_144
    metadata_bytes: int = 65_536
    nesting_depth: int = 32
    output_bytes: int = 1_048_576
    chunk_bytes: int = 16_384
    events: int = 4_096
    buffered_events: int = 8
    overall_seconds: float = 30.0
    idle_seconds: float = 5.0
    cleanup_seconds: float = 1.0

    def __post_init__(self) -> None:
        for field_name in ("input_bytes", "metadata_bytes", "nesting_depth", "output_bytes", "chunk_bytes", "events"):
            _validate_count_limit(field_name, getattr(self, field_name), minimum=1)
        _validate_count_limit("buffered_events", self.buffered_events, minimum=0)
        for field_name in ("overall_seconds", "idle_seconds", "cleanup_seconds"):
            _validate_time_limit(field_name, getattr(self, field_name))


def _validate_count_limit(field: str, value: object, *, minimum: int) -> None:
    if type(value) is not int or not minimum <= value <= _LIMIT_CEILINGS[field]:
        constraint = "positive" if minimum == 1 else "non-negative"
        raise ValueError(f"provider call {field} must be a {constraint} tightening of the default")


def _validate_time_limit(field: str, value: object) -> None:
    if (
        (type(value) is not int and type(value) is not float)
        or not math.isfinite(value)
        or not 0 < value <= _LIMIT_CEILINGS[field]
    ):
        raise ValueError(f"provider call {field} must be a positive tightening of the default")


DEFAULT_PROVIDER_CALL_LIMITS = ProviderCallLimits()


@dataclass(frozen=True, slots=True)
class ProviderAdapterComplete:
    text: str
    evidence_refs: tuple[str, ...]
    usage: ProviderUsageMetadata | None = None
    cost: ProviderCostObservation | None = None


@dataclass(frozen=True, slots=True)
class ProviderAdapterChunk:
    text: str


@dataclass(frozen=True, slots=True)
class ProviderAdapterTerminal:
    evidence_refs: tuple[str, ...]
    usage: ProviderUsageMetadata | None = None
    cost: ProviderCostObservation | None = None


ProviderAdapterStreamEvent = ProviderAdapterChunk | ProviderAdapterTerminal


@dataclass(frozen=True, slots=True)
class ProviderAdapterBatch:
    """One adapter pull containing buffered stream events in source order."""

    events: tuple[ProviderAdapterStreamEvent, ...]


ProviderAdapterStreamItem = ProviderAdapterStreamEvent | ProviderAdapterBatch


@dataclass(frozen=True, slots=True)
class ProviderCallOutcome:
    """Private output paired with redaction-safe public evidence."""

    public_result: ProviderCallPublicResult
    complete_text: str | None = field(default=None, repr=False)


class ProviderCallClock(Protocol):
    def now(self) -> datetime: ...

    async def wait_for(self, awaitable: Awaitable[_T], timeout_seconds: float) -> _T: ...


@dataclass(frozen=True, slots=True)
class AsyncioProviderCallClock:
    """SDK-owned production clock and timeout scheduler."""

    _pending_tasks: set[asyncio.Future[object]] = field(default_factory=set, init=False, repr=False, compare=False)

    def now(self) -> datetime:
        return datetime.now(UTC)

    async def wait_for(self, awaitable: Awaitable[_T], timeout_seconds: float) -> _T:
        task = asyncio.ensure_future(awaitable)
        self._pending_tasks.add(cast(asyncio.Future[object], task))
        task.add_done_callback(self._pending_tasks.discard)
        _retain_provider_task(task)
        try:
            done, _pending = await asyncio.wait({task}, timeout=timeout_seconds)
            if task in done:
                return task.result()
            task.cancel()
            raise TimeoutError
        except asyncio.CancelledError:
            task.cancel()
            raise


def _retain_provider_task[T](task: asyncio.Future[T]) -> None:
    """Retain scheduled work until its result has been consumed."""

    _RETAINED_PROVIDER_TASKS.add(cast(asyncio.Future[object], task))

    def completed(done: asyncio.Future[T]) -> None:
        _RETAINED_PROVIDER_TASKS.discard(done)
        _consume_detached_task_result(done)

    task.add_done_callback(completed)


def _consume_detached_task_result[T](task: asyncio.Future[T]) -> None:
    """Consume a late task result after a deadline without accepting it."""

    if task.cancelled():
        return
    try:
        task.exception()
    except asyncio.CancelledError:
        return


DEFAULT_PROVIDER_CALL_CLOCK = AsyncioProviderCallClock()


class TextProviderAdapterBase(Protocol):
    if TYPE_CHECKING:

        @property
        def descriptor(self) -> TextProviderAdapterDescriptor: ...
    else:
        descriptor: TextProviderAdapterDescriptor

    async def cleanup(self) -> None: ...


class CompleteTextProviderAdapter(TextProviderAdapterBase, Protocol):
    async def complete(
        self,
        request: ProviderExecutionRequest,
        input_payload: JsonValue,
    ) -> ProviderAdapterComplete: ...


class StreamingTextProviderAdapter(TextProviderAdapterBase, Protocol):
    async def stream(
        self, request: ProviderExecutionRequest, input_payload: JsonValue
    ) -> AsyncIterator[ProviderAdapterStreamItem]: ...


type TextProviderAdapter = CompleteTextProviderAdapter | StreamingTextProviderAdapter


class ProviderAdapterFailure(Exception):
    """Redaction-safe expected adapter failure; exception text is never retained."""

    def __init__(
        self,
        *,
        code: str,
        category: Literal["provider", "adapter", "transport", "timeout", "policy", "unknown"],
        retryable: bool,
        evidence_refs: tuple[str, ...],
        status: Literal["failed", "blocked", "indeterminate"] = "failed",
    ) -> None:
        super().__init__(code)
        self.code = code
        self.category = category
        self.retryable = retryable
        self.evidence_refs = evidence_refs
        self.status = status


__all__ = [
    "DEFAULT_PROVIDER_CALL_CLOCK",
    "DEFAULT_PROVIDER_CALL_LIMITS",
    "AsyncioProviderCallClock",
    "JsonValue",
    "ProviderAdapterBatch",
    "ProviderAdapterChunk",
    "ProviderAdapterComplete",
    "ProviderAdapterFailure",
    "ProviderAdapterStreamEvent",
    "ProviderAdapterStreamItem",
    "ProviderAdapterTerminal",
    "ProviderCallClock",
    "ProviderCallLimits",
    "ProviderCallOutcome",
    "TextProviderAdapter",
]
