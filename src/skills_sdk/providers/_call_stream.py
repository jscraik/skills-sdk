"""Consume bounded complete and streamed adapter responses."""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, cast

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider_call import ProviderCostObservation
from skills_sdk.models.provider_execution import (
    ProviderExecutionBlocker,
    ProviderExecutionError,
    ProviderExecutionRequest,
    ProviderUsageMetadata,
)
from skills_sdk.providers._call_boundaries import _AdapterBindings, _clock_wait_for, _ClockBindings
from skills_sdk.providers._payload import (
    _require_metadata_budget,
    _validate_cost,
    _validate_evidence_refs,
    _validate_usage,
)
from skills_sdk.providers.types import (
    JsonValue,
    ProviderAdapterBatch,
    ProviderAdapterChunk,
    ProviderAdapterComplete,
    ProviderAdapterFailure,
    ProviderAdapterStreamItem,
    ProviderAdapterTerminal,
    ProviderCallLimits,
)


@dataclass(frozen=True, slots=True)
class _Terminal:
    status: Literal["completed", "failed", "blocked", "indeterminate"]
    text: str | None
    output_sha256: str | None
    event_sha256: str
    event_count: int
    max_buffered_events: int
    usage: ProviderUsageMetadata | None
    cost: ProviderCostObservation | None
    evidence_refs: tuple[str, ...]
    blocker: ProviderExecutionBlocker | None = None
    error: ProviderExecutionError | None = None


@dataclass(slots=True)
class _StreamState:
    chunks: list[str] = field(default_factory=list)
    events: list[dict[str, object]] = field(default_factory=list)
    total_bytes: int = 0
    max_buffered_events: int = 0


def _event_digest(events: list[dict[str, object]]) -> str:
    return canonical_json_sha256(events)


def _utf8_bytes(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise ContractError("invalid_provider_event", "provider text must be valid UTF-8") from None


def _text_digest(text: str) -> str:
    return hashlib.sha256(_utf8_bytes(text)).hexdigest()


def _validate_complete(value: object, limits: ProviderCallLimits) -> ProviderAdapterComplete:
    if not isinstance(value, ProviderAdapterComplete) or not isinstance(value.text, str):
        raise ContractError("invalid_provider_event", "complete adapter returned an invalid result")
    text = str.__str__(value.text)
    if len(text) > limits.output_bytes or len(_utf8_bytes(text)) > limits.output_bytes:
        raise ContractError("provider_output_too_large", "provider output exceeds the byte limit")
    evidence_refs, usage, cost = _validate_terminal_metadata(value.evidence_refs, value.usage, value.cost)
    return ProviderAdapterComplete(
        text=text,
        evidence_refs=evidence_refs,
        usage=usage,
        cost=cost,
    )


def _validate_terminal_metadata(
    evidence_refs: object,
    usage: object,
    cost: object,
) -> tuple[tuple[str, ...], ProviderUsageMetadata | None, ProviderCostObservation | None]:
    refs = _validate_evidence_refs(evidence_refs, "invalid_provider_event")
    validated_usage = _validate_usage(usage)
    validated_cost = _validate_cost(cost)
    payload: JsonValue = {
        "cost": validated_cost.model_dump(mode="json") if validated_cost else None,
        "evidence_refs": list(refs),
        "usage": validated_usage.model_dump(mode="json") if validated_usage else None,
    }
    _require_metadata_budget(payload, "invalid_provider_event")
    return refs, validated_usage, validated_cost


async def _run_complete(
    request: ProviderExecutionRequest,
    input_payload: JsonValue,
    adapter: _AdapterBindings,
    limits: ProviderCallLimits,
) -> _Terminal:
    if adapter.complete is None:
        raise ContractError("invalid_provider_adapter", "provider adapter does not implement its selected mode")
    result = _validate_complete(await adapter.complete(request, input_payload), limits)
    return _complete_terminal(result)


def _complete_terminal(result: ProviderAdapterComplete) -> _Terminal:
    output_sha256 = _text_digest(result.text)
    size = len(_utf8_bytes(result.text))
    events: list[dict[str, object]] = [{"kind": "complete", "sequence": 0, "bytes": size, "sha256": output_sha256}]
    return _Terminal(
        status="completed",
        text=result.text,
        output_sha256=output_sha256,
        event_sha256=_event_digest(events),
        event_count=1,
        max_buffered_events=0,
        usage=result.usage,
        cost=result.cost,
        evidence_refs=result.evidence_refs,
    )


async def _run_stream(
    request: ProviderExecutionRequest,
    input_payload: JsonValue,
    adapter: _AdapterBindings,
    limits: ProviderCallLimits,
    clock: _ClockBindings,
) -> _Terminal:
    if adapter.stream is None:
        raise ContractError("invalid_provider_adapter", "provider adapter does not implement its selected mode")
    stream = await adapter.stream(request, input_payload)
    return await _read_stream(_stream_puller(stream), limits, clock)


def _stream_puller(
    stream: AsyncIterator[ProviderAdapterStreamItem],
) -> Callable[[], Awaitable[ProviderAdapterStreamItem]]:
    try:
        iterator = stream.__aiter__()
        next_event = iterator.__anext__
    except (AttributeError, TypeError):
        raise ContractError("invalid_provider_adapter", "provider stream must return an async iterator") from None
    if not callable(next_event):
        raise ContractError("invalid_provider_adapter", "provider stream must return an async iterator")
    return next_event


async def _read_stream(
    next_event: Callable[[], Awaitable[ProviderAdapterStreamItem]], limits: ProviderCallLimits, clock: _ClockBindings
) -> _Terminal:
    state = _StreamState()
    while len(state.events) < limits.events:
        item = await _pull_stream(next_event, clock, limits.idle_seconds)
        buffered, observed_buffer = _stream_batch(item, limits.buffered_events)
        state.max_buffered_events = max(state.max_buffered_events, observed_buffer)
        terminal = _consume_events(buffered, state, limits)
        if terminal is not None:
            return terminal
    raise ContractError("provider_event_limit_exceeded", "provider stream exceeds the event limit")


async def _pull_stream(
    next_event: Callable[[], Awaitable[ProviderAdapterStreamItem]], clock: _ClockBindings, idle_seconds: float
) -> ProviderAdapterStreamItem:
    try:
        pull = next_event()
        if not inspect.isawaitable(pull):
            raise ContractError("invalid_provider_adapter", "provider stream pulls must be awaitable")
        return cast(ProviderAdapterStreamItem, await _clock_wait_for(clock, pull, idle_seconds))
    except TimeoutError as error:
        raise _idle_timeout() from error
    except StopAsyncIteration as error:
        raise ContractError(
            "provider_stream_missing_terminal", "provider stream ended without a terminal event"
        ) from error


def _idle_timeout() -> ProviderAdapterFailure:
    return ProviderAdapterFailure(
        code="provider_idle_timeout", category="timeout", retryable=True, evidence_refs=("provider-call/idle-timeout",)
    )


def _stream_batch(item: ProviderAdapterStreamItem, bound: int) -> tuple[tuple[object, ...], int]:
    if not isinstance(item, ProviderAdapterBatch):
        return (item,), 0
    events = item.events
    if type(events) is not tuple:
        raise ContractError("invalid_provider_event", "provider stream batch has an invalid event container")
    count = len(events)
    if not 0 < count <= bound:
        raise ContractError("provider_buffer_limit_exceeded", "provider stream batch exceeds the buffer limit")
    return events, count


def _consume_events(buffered: tuple[object, ...], state: _StreamState, limits: ProviderCallLimits) -> _Terminal | None:
    for index, event in enumerate(buffered):
        if len(state.events) >= limits.events:
            raise ContractError("provider_event_limit_exceeded", "provider stream exceeds the event limit")
        if isinstance(event, ProviderAdapterChunk):
            _consume_chunk(event, state, limits)
        elif isinstance(event, ProviderAdapterTerminal):
            return _stream_terminal(event, state, last=index == len(buffered) - 1)
        else:
            raise ContractError("invalid_provider_event", "provider stream returned an unsupported event")
    return None


def _stream_terminal(event: ProviderAdapterTerminal, state: _StreamState, *, last: bool) -> _Terminal:
    if not last:
        raise ContractError("provider_event_after_terminal", "provider stream batch contains an event after terminal")
    return _stream_outcome(event, state)


def _stream_outcome(event: ProviderAdapterTerminal, state: _StreamState) -> _Terminal:
    evidence, usage, cost = _validate_terminal_metadata(event.evidence_refs, event.usage, event.cost)
    text = "".join(state.chunks)
    state.events.append({"kind": "terminal", "sequence": len(state.events), "status": "completed"})
    return _Terminal(
        "completed",
        text,
        _text_digest(text),
        _event_digest(state.events),
        len(state.events),
        state.max_buffered_events,
        usage,
        cost,
        evidence,
    )


def _consume_chunk(event: ProviderAdapterChunk, state: _StreamState, limits: ProviderCallLimits) -> None:
    text, data = _validated_chunk(event, limits.chunk_bytes)
    if state.total_bytes + len(data) > limits.output_bytes:
        raise ContractError("provider_output_too_large", "provider output exceeds the byte limit")
    state.total_bytes += len(data)
    state.chunks.append(text)
    state.events.append(_chunk_observation(data, len(state.events)))


def _validated_chunk(event: ProviderAdapterChunk, limit: int) -> tuple[str, bytes]:
    if not isinstance(event.text, str):
        raise ContractError("invalid_provider_event", "provider stream chunk must contain text")
    text = str.__str__(event.text)
    _check_chunk_size(len(text), limit)
    data = _utf8_bytes(text)
    _check_chunk_size(len(data), limit)
    return text, data


def _check_chunk_size(size: int, limit: int) -> None:
    if size > limit:
        raise ContractError("provider_chunk_too_large", "provider stream chunk exceeds the byte limit")


def _chunk_observation(data: bytes, sequence: int) -> dict[str, object]:
    return {"kind": "chunk", "sequence": sequence, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
