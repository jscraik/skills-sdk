"""Validate injected adapter and clock hooks and own their scheduling boundaries."""

from __future__ import annotations

import asyncio
import inspect
from asyncio import CancelledError, gather
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers.types import (
    AsyncioProviderCallClock,
    JsonValue,
    ProviderAdapterComplete,
    ProviderAdapterStreamItem,
    ProviderCallClock,
    ProviderCallLimits,
    TextProviderAdapter,
    _retain_provider_task,
)


@dataclass(frozen=True, slots=True)
class _AdapterBindings:
    descriptor: TextProviderAdapterDescriptor
    complete: Callable[[ProviderExecutionRequest, JsonValue], Awaitable[ProviderAdapterComplete]] | None
    stream: Callable[[ProviderExecutionRequest, JsonValue], Awaitable[AsyncIterator[ProviderAdapterStreamItem]]] | None
    cleanup: Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class _ClockBindings:
    now: Callable[[], datetime]
    wait_for: Callable[[Awaitable[object], float], Awaitable[object]]
    pending: set[asyncio.Future[object]]


def _validate_adapter(
    request: ProviderExecutionRequest,
    raw_descriptor: object,
    raw_members: tuple[object, object],
) -> _AdapterBindings:
    descriptor = _validated_descriptor(request, raw_descriptor)
    selected, cleanup = raw_members
    _validate_adapter_hooks(request, selected, cleanup)
    return _bind_adapter(descriptor, selected, cleanup)


def _validated_descriptor(request: ProviderExecutionRequest, raw_descriptor: object) -> TextProviderAdapterDescriptor:
    try:
        descriptor = TextProviderAdapterDescriptor.model_validate(raw_descriptor)
        provider = ProviderIdentityV2.model_validate(descriptor.provider.model_dump(mode="json"))
    except (AttributeError, ValidationError):
        raise ContractError("invalid_provider_adapter", "provider adapter descriptor failed revalidation") from None
    if provider != request.provider:
        raise ContractError("provider_adapter_mismatch", "provider adapter identity does not match the request")
    return descriptor


def _validate_adapter_hooks(request: ProviderExecutionRequest, selected: object, cleanup: object) -> None:
    if not callable(cleanup) or not inspect.iscoroutinefunction(cleanup):
        raise ContractError("invalid_provider_adapter", "provider adapter does not implement cleanup")
    if not callable(selected):
        raise ContractError("invalid_provider_adapter", "provider adapter does not implement its selected mode")
    if not inspect.iscoroutinefunction(selected):
        raise ContractError("invalid_provider_adapter", "provider selected hook must be asynchronous")
    _validate_adapter_signatures(request, selected, cleanup)


def _validate_adapter_signatures(
    request: ProviderExecutionRequest, selected: Callable[..., object], cleanup: Callable[..., object]
) -> None:
    try:
        inspect.signature(selected).bind(request, None)
        inspect.signature(cleanup).bind()
    except (TypeError, ValueError):
        raise ContractError("invalid_provider_adapter", "provider adapter hook signature is invalid") from None


def _bind_adapter(descriptor: TextProviderAdapterDescriptor, selected: object, cleanup: object) -> _AdapterBindings:
    complete = _complete_hook(selected) if descriptor.mode == "complete" else None
    stream = _stream_hook(selected) if descriptor.mode == "stream" else None
    return _AdapterBindings(descriptor, complete, stream, cast(Callable[[], Awaitable[None]], cleanup))


def _complete_hook(
    selected: object,
) -> Callable[[ProviderExecutionRequest, JsonValue], Awaitable[ProviderAdapterComplete]]:
    return cast(Callable[[ProviderExecutionRequest, JsonValue], Awaitable[ProviderAdapterComplete]], selected)


def _stream_hook(
    selected: object,
) -> Callable[[ProviderExecutionRequest, JsonValue], Awaitable[AsyncIterator[ProviderAdapterStreamItem]]]:
    return cast(
        Callable[[ProviderExecutionRequest, JsonValue], Awaitable[AsyncIterator[ProviderAdapterStreamItem]]], selected
    )


async def _read_adapter(adapter: TextProviderAdapter, request: ProviderExecutionRequest) -> _AdapterBindings:
    async def read() -> tuple[object, tuple[object, object]]:
        descriptor = adapter.descriptor
        mode = getattr(descriptor, "mode", None)
        selected = getattr(adapter, mode, None) if mode in {"complete", "stream"} else None
        return descriptor, (selected, adapter.cleanup)

    observed = await _captured(read())
    if isinstance(observed, BaseException):
        raise ContractError("invalid_provider_adapter", "provider adapter members could not be read") from None
    if not isinstance(observed, tuple) or len(observed) != 2 or not isinstance(observed[1], tuple):
        raise ContractError("invalid_provider_adapter", "provider adapter members are invalid")
    return _validate_adapter(request, observed[0], observed[1])


async def _captured(awaitable: Awaitable[object]) -> object:
    values = await gather(awaitable, return_exceptions=True)
    return values[0]


async def _read_clock_bindings(clock: ProviderCallClock) -> _ClockBindings:
    async def read() -> object:
        return clock.now, clock.wait_for

    observed = await _captured(read())
    if not _valid_clock_members(observed):
        raise ContractError("invalid_provider_clock", "provider clock members are invalid") from None
    now, scheduler = cast(
        tuple[Callable[[], datetime], Callable[[Awaitable[object], float], Awaitable[object]]], observed
    )
    return _owned_clock(now, scheduler)


def _valid_clock_members(observed: object) -> bool:
    return isinstance(observed, tuple) and len(observed) == 2 and all(callable(member) for member in observed)


def _owned_clock(
    now: Callable[[], datetime], scheduler: Callable[[Awaitable[object], float], Awaitable[object]]
) -> _ClockBindings:
    # Preserve custom hooks while giving the production scheduler per-call task ownership.
    if inspect.ismethod(scheduler) and scheduler.__func__ is AsyncioProviderCallClock.wait_for:
        clock = AsyncioProviderCallClock()
        return _ClockBindings(now, clock.wait_for, clock._pending_tasks)
    return _ClockBindings(now, scheduler, set())


async def _read_clock(now: Callable[[], datetime]) -> datetime:
    async def read() -> object:
        return now()

    value = await _captured(read())
    if isinstance(value, BaseException):
        raise ContractError("invalid_provider_clock", "provider adapter clock failed") from None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ContractError("invalid_provider_clock", "provider adapter clock must return an aware datetime")
    return value


def _close_awaitable(awaitable: object) -> None:
    if inspect.iscoroutine(awaitable) and inspect.getcoroutinestate(awaitable) == inspect.CORO_CREATED:
        awaitable.close()
    elif isinstance(awaitable, asyncio.Future):
        awaitable.cancel()


async def _clock_wait_for(clock: _ClockBindings, awaitable: Awaitable[object], timeout_seconds: float) -> object:
    marker = object()
    captured = _capture_tagged(marker, awaitable)
    scheduled = await _captured(_schedule(clock, captured, timeout_seconds))
    pending = (captured, awaitable)
    _check_scheduler_awaitable(scheduled, pending)
    observed = await _captured(_await_scheduled(cast(Awaitable[object], scheduled)))
    _check_scheduler_observation(observed, pending)
    return _unpack_clock_result(observed, marker)


async def _capture_tagged(marker: object, awaitable: Awaitable[object]) -> tuple[object, object]:
    return marker, await _captured(awaitable)


async def _schedule(clock: _ClockBindings, captured: Awaitable[object], timeout_seconds: float) -> object:
    return clock.wait_for(captured, timeout_seconds)


async def _await_scheduled(scheduled: Awaitable[object]) -> object:
    return await scheduled


def _close_pending(pending: tuple[Awaitable[object], ...]) -> None:
    for operation in pending:
        _close_awaitable(operation)


def _check_scheduler_awaitable(scheduled: object, pending: tuple[Awaitable[object], ...]) -> None:
    if isinstance(scheduled, BaseException):
        _close_pending(pending)
        raise ContractError("invalid_provider_clock", "provider clock scheduler failed") from None
    if not inspect.isawaitable(scheduled):
        _close_pending(pending)
        raise ContractError("invalid_provider_clock", "provider clock scheduler must return an awaitable")


def _check_scheduler_observation(observed: object, pending: tuple[Awaitable[object], ...]) -> None:
    if isinstance(observed, TimeoutError):
        _close_pending(pending)
        raise observed
    if isinstance(observed, BaseException):
        _close_pending(pending)
        raise ContractError("invalid_provider_clock", "provider clock scheduler failed") from None


def _unpack_clock_result(observed: object, marker: object) -> object:
    if not isinstance(observed, tuple) or len(observed) != 2 or observed[0] is not marker:
        raise ContractError("invalid_provider_clock", "provider clock scheduler returned an invalid result")
    result = observed[1]
    if isinstance(result, BaseException):
        raise result
    return result


async def _cleanup(adapter: _AdapterBindings, limits: ProviderCallLimits, clock: _ClockBindings) -> bool:
    pending = {task for task in clock.pending if not task.done()}

    task = _schedule_cleanup(adapter, clock, limits, pending)
    observed = await _captured(_clock_wait_for(clock, asyncio.shield(task), limits.cleanup_seconds))
    return _cleanup_succeeded(observed)


def _schedule_cleanup(
    adapter: _AdapterBindings, clock: _ClockBindings, limits: ProviderCallLimits, pending: set[asyncio.Future[object]]
) -> asyncio.Task[object]:
    # Shielded by the caller so teardown cannot race operations still draining.
    task = asyncio.create_task(_drain_then_cleanup(adapter, clock, limits, pending))
    clock.pending.add(task)
    task.add_done_callback(clock.pending.discard)
    _retain_provider_task(task)
    return task


async def _drain_then_cleanup(
    adapter: _AdapterBindings, clock: _ClockBindings, limits: ProviderCallLimits, pending: set[asyncio.Future[object]]
) -> object:
    if pending:
        await asyncio.wait(pending)
    cleanup = adapter.cleanup()
    if not inspect.isawaitable(cleanup):
        raise ContractError("invalid_provider_adapter", "provider cleanup must return an awaitable")
    return await _clock_wait_for(clock, cleanup, limits.cleanup_seconds)


def _cleanup_succeeded(observed: object) -> bool:
    if isinstance(observed, CancelledError):
        return False
    if isinstance(observed, ContractError):
        raise observed
    if isinstance(observed, BaseException):
        return False
    if observed is not None:
        raise ContractError("invalid_provider_adapter", "provider cleanup must resolve to None")
    return True
