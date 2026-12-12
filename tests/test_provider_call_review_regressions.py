from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Literal, TypeVar

import pytest
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider_call import ProviderCallPublicResult, ProviderCostObservation
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import (
    ProviderAdapterChunk,
    ProviderAdapterComplete,
    ProviderAdapterFailure,
    ProviderAdapterTerminal,
    ProviderCallLimits,
    execute_provider_call,
)
from skills_sdk.providers.types import AsyncioProviderCallClock, ProviderCallOutcome
from tests.test_provider_call import FakeAdapter, _provider_request, _run

_T = TypeVar("_T")


def test_limits_subclass_cannot_bypass_default_ceilings() -> None:
    class BypassLimits(ProviderCallLimits):
        def __post_init__(self) -> None:
            pass

    request = _provider_request(None)
    limits = BypassLimits(output_bytes=ProviderCallLimits().output_bytes + 1)
    with pytest.raises(ContractError, match="invalid_provider_limits"):
        _run(request, None, FakeAdapter(request), limits=limits)


@pytest.mark.parametrize("missing_member", ["now", "wait_for"])
def test_malformed_clock_protocol_is_rejected_before_adapter_execution(missing_member: str) -> None:
    request = _provider_request(None)

    adapter = FakeAdapter(request)
    with pytest.raises(ContractError, match="invalid_provider_clock") as error:
        asyncio.run(execute_provider_call(request, None, adapter, clock=_MalformedClock(missing_member)))
    assert "private missing clock member" not in str(error.value)
    assert adapter.complete_calls == adapter.cleanup_calls == 0


class _MalformedClock:
    def __init__(self, missing_member: str) -> None:
        self.missing_member = missing_member

    def now(self) -> datetime:
        return datetime(2026, 9, 8, 10, 0, tzinfo=UTC)

    async def wait_for(self, awaitable: Awaitable[_T], timeout_seconds: float) -> _T:
        return await awaitable

    def __getattribute__(self, name: str) -> object:
        if name == object.__getattribute__(self, "missing_member"):
            raise AttributeError("private missing clock member")
        return super().__getattribute__(name)


def test_clock_scheduler_must_return_an_awaitable() -> None:
    request = _provider_request(None)

    def synchronous(operand: Awaitable[_T], timeout_seconds: float) -> None:
        return None

    clock = _MalformedClock("")
    object.__setattr__(clock, "wait_for", synchronous)
    adapter = FakeAdapter(request)
    with pytest.raises(ContractError, match="invalid_provider_clock"):
        asyncio.run(execute_provider_call(request, None, adapter, clock=clock))
    assert adapter.cleanup_calls == 0


@pytest.mark.parametrize(
    "failure",
    [RuntimeError("private scheduler state"), ContractError("private_code", "private scheduler detail")],
)
def test_synchronous_clock_scheduler_failures_are_redacted(failure: BaseException) -> None:
    request = _provider_request(None)

    def raising(operand: Awaitable[_T], timeout_seconds: float) -> Awaitable[_T]:
        raise failure

    clock = _MalformedClock("")
    object.__setattr__(clock, "wait_for", raising)
    with pytest.raises(ContractError, match="invalid_provider_clock") as error:
        asyncio.run(execute_provider_call(request, None, FakeAdapter(request), clock=clock))
    assert "private" not in str(error.value)


def test_asynchronous_clock_scheduler_failures_are_redacted() -> None:
    request = _provider_request(None)

    class RaisingClock:
        def now(self) -> datetime:
            return datetime(2026, 9, 8, 10, 0, tzinfo=UTC)

        async def wait_for(self, awaitable: Awaitable[_T], timeout_seconds: float) -> _T:
            raise RuntimeError("private scheduler state")

    with pytest.raises(ContractError, match="invalid_provider_clock") as error:
        asyncio.run(execute_provider_call(request, None, FakeAdapter(request), clock=RaisingClock()))
    assert "private" not in str(error.value)


def test_cleanup_originated_cancellation_is_reported_as_cleanup_failure() -> None:
    request = _provider_request(None)
    outcome = asyncio.run(execute_provider_call(request, None, _CancelledCleanupAdapter(request)))
    assert outcome.complete_text == "answer"
    assert outcome.public_result.cleanup_succeeded is False


class _CancelledCleanupAdapter(FakeAdapter):
    async def cleanup(self) -> None:
        raise asyncio.CancelledError


def test_complete_hook_must_be_declared_async() -> None:
    request = _provider_request(None)
    base = FakeAdapter(request)

    original = base.complete

    def synchronous(request: ProviderExecutionRequest, input_payload: object) -> Awaitable[ProviderAdapterComplete]:
        return original(request, input_payload)

    object.__setattr__(base, "complete", synchronous)
    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, base))


@pytest.mark.parametrize("invalid_stream", [[], object()])
def test_stream_factory_must_return_an_async_iterator(invalid_stream: object) -> None:
    request = _provider_request(None)
    base = FakeAdapter(request, mode="stream")

    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, _malformed_stream(base, invalid_stream)))
    assert base.cleanup_calls == 1


def _malformed_stream(base: FakeAdapter, value: object) -> FakeAdapter:
    async def stream(request: ProviderExecutionRequest, input_payload: object) -> object:
        return value

    object.__setattr__(base, "stream", stream)
    return base


def test_asyncio_clock_rejects_late_result_after_deadline() -> None:
    request = _provider_request(None)
    outcome = _timed_late_completion(request, _LateCompletion(request))
    assert outcome.public_result.status == "failed"
    assert outcome.public_result.execution.error is not None
    assert outcome.public_result.execution.error.code == "provider_call_timeout"
    assert outcome.complete_text is None


def test_asyncio_clock_cancels_nested_task_when_caller_is_cancelled() -> None:
    asyncio.run(_cancel_scheduled_clock_task())


async def _cancel_scheduled_clock_task() -> None:
    cancelled = asyncio.Event()

    async def nested() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()

    waiter = asyncio.create_task(AsyncioProviderCallClock().wait_for(nested(), 60))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    await asyncio.wait_for(cancelled.wait(), 1)


def test_cleanup_must_return_an_awaitable() -> None:
    request = _provider_request(None)
    base = FakeAdapter(request)

    def cleanup() -> None:
        return None

    object.__setattr__(base, "cleanup", cleanup)
    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, base))


def test_cleanup_must_resolve_to_none() -> None:
    request = _provider_request(None)

    async def invalid_cleanup() -> str:
        return "not-none"

    adapter = FakeAdapter(request)
    object.__setattr__(adapter, "cleanup", invalid_cleanup)
    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, adapter))


def test_stream_pull_must_return_an_awaitable() -> None:
    request = _provider_request(None)
    base = FakeAdapter(request, mode="stream")

    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, _malformed_stream(base, _InvalidIterator())))
    assert base.cleanup_calls == 1


class _InvalidIterator:
    def __aiter__(self) -> _InvalidIterator:
        return self

    def __anext__(self) -> object:
        return ProviderAdapterTerminal(("evidence/output.json",))


def test_synchronous_stream_factory_is_rejected_before_execution() -> None:
    request = _provider_request(None)
    base = FakeAdapter(request, mode="stream")

    def synchronous(request: ProviderExecutionRequest, input_payload: object) -> object:
        return iter(())

    object.__setattr__(base, "stream", synchronous)
    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, base))
    assert base.cleanup_calls == 0


def test_provider_outcome_repr_redacts_private_text() -> None:
    request = _provider_request(None)
    result = _run(request, None, FakeAdapter(request))
    outcome = ProviderCallOutcome(public_result=result.public_result, complete_text="private provider text")
    assert "private provider text" not in repr(outcome)


@pytest.mark.parametrize("payload", [{"value": "\ud800"}, {"\ud800": "value"}])
def test_provider_input_strings_must_be_valid_utf8(payload: object) -> None:
    request = _provider_request(payload)
    adapter = FakeAdapter(request)
    with pytest.raises(ContractError, match="invalid_provider_input"):
        _run(request, payload, adapter)
    assert adapter.complete_calls == adapter.cleanup_calls == 0


def test_blocked_timeout_failure_maps_to_a_typed_blocker() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    adapter.complete_value = ProviderAdapterFailure(
        code="provider_temporarily_unavailable",
        category="timeout",
        retryable=True,
        evidence_refs=("provider-call/timeout",),
        status="blocked",
    )

    outcome = _run(request, None, adapter)
    assert outcome.public_result.status == "blocked"
    assert outcome.public_result.execution.blocker is not None
    assert outcome.public_result.execution.blocker.category == "transport"


def test_mutated_exported_defaults_do_not_raise_limit_ceilings() -> None:
    from skills_sdk.providers import DEFAULT_PROVIDER_CALL_LIMITS

    original = DEFAULT_PROVIDER_CALL_LIMITS.output_bytes
    object.__setattr__(DEFAULT_PROVIDER_CALL_LIMITS, "output_bytes", original + 1)
    try:
        with pytest.raises(ValueError, match="positive tightening"):
            ProviderCallLimits(output_bytes=original + 1)
    finally:
        object.__setattr__(DEFAULT_PROVIDER_CALL_LIMITS, "output_bytes", original)


@pytest.mark.parametrize("mode", ["complete", "stream"])
def test_unpaired_surrogate_adapter_text_is_an_invalid_event(mode: Literal["complete", "stream"]) -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request, mode=mode)
    if mode == "complete":
        adapter.complete_value = ProviderAdapterComplete("\ud800", ())
    else:
        adapter.stream_values = [ProviderAdapterChunk("\ud800"), ProviderAdapterTerminal(())]
    with pytest.raises(ContractError, match="invalid_provider_event"):
        _run(request, None, adapter)
    assert adapter.cleanup_calls == 1


@pytest.mark.parametrize("amount", ["1e3", "-0"])
def test_cost_amount_rejects_noncanonical_wire_forms(amount: str) -> None:
    with pytest.raises(ValueError, match="decimal string"):
        ProviderCostObservation(amount=amount, currency="USD", observed_at="2026-09-08T10:00:00Z")

    valid = ProviderCostObservation(amount="0", currency="USD", observed_at="2026-09-08T10:00:00Z")
    assert str(valid.amount) == "0"


def test_timeout_waits_for_cancelled_adapter_before_cleanup() -> None:
    request = _provider_request(None)
    outcome = _timed_late_completion(request, _DelayedCancellation(request))
    assert outcome.public_result.execution.error is not None
    assert outcome.public_result.execution.error.code == "provider_call_timeout"


class _LateCompletion(FakeAdapter):
    async def complete(self, request: object, input_payload: object) -> ProviderAdapterComplete:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            return await self._after_cancel()
        raise AssertionError("unreachable")

    async def _after_cancel(self) -> ProviderAdapterComplete:
        return ProviderAdapterComplete("late", ())


class _DelayedCancellation(_LateCompletion):
    runner_finished = False

    async def _after_cancel(self) -> ProviderAdapterComplete:
        await asyncio.sleep(0)
        self.runner_finished = True
        return await super()._after_cancel()

    async def cleanup(self) -> None:
        assert self.runner_finished
        await super().cleanup()


def _timed_late_completion(request: ProviderExecutionRequest, adapter: FakeAdapter) -> ProviderCallOutcome:
    return asyncio.run(execute_provider_call(request, None, adapter, limits=ProviderCallLimits(overall_seconds=0.01)))


def test_selected_adapter_hook_signature_is_validated() -> None:
    request = _provider_request(None)
    base = FakeAdapter(request)

    async def wrong_arity() -> ProviderAdapterComplete:
        return ProviderAdapterComplete("unreachable", ())

    object.__setattr__(base, "complete", wrong_arity)
    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, base))


def test_nested_public_result_serialization_failure_is_typed() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    cost = ProviderCostObservation(amount="1", currency="USD", observed_at="2026-09-08T10:00:00Z")
    result = _run(request, None, adapter).public_result
    forged_cost = cost.model_copy(update={"amount": object()})
    forged = result.model_copy(update={"cost": forged_cost})

    with pytest.raises(ValidationError, match="provider call result failed revalidation"):
        ProviderCallPublicResult.model_validate(forged)
