from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol, TypeVar, cast

import pytest
from installed_observed_calibration_smoke import _invoke_untyped_fixture
from test_provider_execution_contracts import _request

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider_call import (
    ProviderCostObservation,
    TextProviderAdapterDescriptor,
)
from skills_sdk.models.provider_execution import ProviderExecutionRequest, ProviderUsageMetadata
from skills_sdk.providers import (
    DEFAULT_PROVIDER_CALL_LIMITS,
    ProviderAdapterBatch,
    ProviderAdapterChunk,
    ProviderAdapterComplete,
    ProviderAdapterFailure,
    ProviderAdapterStreamItem,
    ProviderAdapterTerminal,
    ProviderCallClock,
    ProviderCallLimits,
    ProviderCallOutcome,
    execute_provider_call,
)

_T = TypeVar("_T")


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _provider_request(
    input_payload: object = None, *, capability: str = "response_generation"
) -> ProviderExecutionRequest:
    payload = _request()
    payload["declared_capability"] = capability
    payload["input_sha256"] = hashlib.sha256(_canonical_bytes(input_payload)).hexdigest()
    return ProviderExecutionRequest.model_validate(payload)


class FakeClock:
    def __init__(self, *timeouts_to_fail: float) -> None:
        self.current: datetime = datetime(2026, 9, 8, 10, 0, tzinfo=UTC)
        self.timeouts_to_fail = list(timeouts_to_fail)
        self.observed_timeouts: list[float] = []

    def now(self) -> datetime:
        value = self.current
        self.current += timedelta(seconds=1)
        return value

    async def wait_for(self, awaitable: Awaitable[_T], timeout_seconds: float) -> _T:
        self.observed_timeouts.append(timeout_seconds)
        if timeout_seconds in self.timeouts_to_fail:
            self.timeouts_to_fail.remove(timeout_seconds)
            if isinstance(awaitable, Coroutine):
                awaitable.close()
            raise TimeoutError
        return await awaitable


def _default_stream_values() -> list[object]:
    return [
        ProviderAdapterChunk("an"),
        ProviderAdapterChunk("swer"),
        ProviderAdapterTerminal(("evidence/provider-stream.json",)),
    ]


class FakeAdapter:
    def __init__(
        self,
        request: ProviderExecutionRequest,
        *,
        mode: Literal["complete", "stream"] = "complete",
        clock: FakeClock | None = None,
    ) -> None:
        provider = request.provider.model_dump(mode="json")
        self.descriptor = TextProviderAdapterDescriptor.model_validate({"provider": provider, "mode": mode})
        self.clock = clock or FakeClock()
        self.complete_value: object = ProviderAdapterComplete("answer", ("evidence/provider-output.json",))
        self.stream_values: list[object] = _default_stream_values()
        self._reset_tracking()

    def _reset_tracking(self) -> None:
        self.cleanup_calls = 0
        self.cleanup_error: BaseException | None = None
        self.complete_calls = 0
        self.stream_pulls = 0
        self.inflight_pulls = 0
        self.maximum_inflight_pulls = 0

    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        self.complete_calls += 1
        if isinstance(self.complete_value, BaseException):
            raise self.complete_value
        return cast(ProviderAdapterComplete, self.complete_value)

    async def _stream(self) -> AsyncIterator[ProviderAdapterStreamItem]:
        for value in self.stream_values:
            self.stream_pulls += 1
            self.inflight_pulls += 1
            self.maximum_inflight_pulls = max(self.maximum_inflight_pulls, self.inflight_pulls)
            self.inflight_pulls -= 1
            if isinstance(value, BaseException):
                raise value
            yield cast(ProviderAdapterStreamItem, value)

    async def stream(
        self,
        request: ProviderExecutionRequest,
        input_payload: object,
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        return self._stream()

    async def cleanup(self) -> None:
        self.cleanup_calls += 1
        if self.cleanup_error is not None:
            raise self.cleanup_error


class _ClockedAdapter(Protocol):
    @property
    def clock(self) -> ProviderCallClock: ...


def _run(
    request: ProviderExecutionRequest,
    payload: object,
    adapter: _ClockedAdapter,
    *,
    limits: ProviderCallLimits = DEFAULT_PROVIDER_CALL_LIMITS,
    clock: ProviderCallClock | None = None,
) -> ProviderCallOutcome:
    return asyncio.run(
        _invoke_untyped_fixture(
            execute_provider_call, request, payload, adapter, clock=clock or adapter.clock, limits=limits
        )
    )


def test_complete_call_returns_private_output_and_public_bound_evidence() -> None:
    payload = {"prompt": "hello", "metadata": {"case": 1}}
    request = _provider_request(payload)
    adapter = FakeAdapter(request)
    outcome = _run(request, payload, adapter)
    assert outcome.complete_text == "answer"
    assert outcome.public_result.status == "completed"
    assert outcome.public_result.execution.validate_against_request(request)
    assert outcome.public_result.output_bytes == 6
    assert outcome.public_result.event_count == 1
    assert outcome.public_result.retry_attempts == 0
    assert outcome.public_result.cleanup_succeeded is True
    assert adapter.complete_calls == adapter.cleanup_calls == 1
    public_json = outcome.public_result.model_dump_json()
    assert all(text not in public_json for text in ("answer", "hello"))


def test_non_ascii_input_uses_the_repository_canonical_digest() -> None:
    payload = {"prompt": "héllo"}
    request_payload = _request()
    request_payload["input_sha256"] = canonical_json_sha256(payload)
    request = ProviderExecutionRequest.model_validate(request_payload)

    assert _run(request, payload, FakeAdapter(request)).public_result.status == "completed"


def test_stream_call_is_pull_driven_and_has_one_terminal_result() -> None:
    payload = {"prompt": "hello"}
    request = _provider_request(payload)
    adapter = FakeAdapter(request, mode="stream")

    outcome = _run(request, payload, adapter)

    assert outcome.complete_text == "answer"
    assert outcome.public_result.event_count == 3
    assert outcome.public_result.max_inflight_pulls == 1
    assert outcome.public_result.max_buffered_events == 0
    assert adapter.maximum_inflight_pulls == 1
    assert adapter.stream_pulls == 3


def test_buffered_event_boundary_accepts_eight() -> None:
    request = _provider_request(None)
    accepted = FakeAdapter(request, mode="stream")
    accepted.stream_values = [
        ProviderAdapterBatch(
            (*[ProviderAdapterChunk("x") for _ in range(7)], ProviderAdapterTerminal(("evidence/output.json",)))
        )
    ]
    outcome = _run(request, None, accepted)
    assert outcome.public_result.max_buffered_events == 8
    assert outcome.public_result.event_count == 8
    assert accepted.stream_pulls == 1


def test_buffered_event_boundary_rejects_nine() -> None:
    request = _provider_request(None)
    rejected = FakeAdapter(request, mode="stream")
    rejected.stream_values = [ProviderAdapterBatch(tuple(ProviderAdapterChunk("x") for _ in range(9)))]
    with pytest.raises(ContractError, match="provider_buffer_limit_exceeded"):
        _run(request, None, rejected)


def test_zero_buffer_limit_accepts_direct_events_and_rejects_batches() -> None:
    request = _provider_request(None)
    direct = FakeAdapter(request, mode="stream")
    limits = ProviderCallLimits(buffered_events=0)
    assert _run(request, None, direct, limits=limits).public_result.max_buffered_events == 0

    batched = FakeAdapter(request, mode="stream")
    batched.stream_values = [ProviderAdapterBatch((ProviderAdapterTerminal(("evidence/output.json",)),))]
    with pytest.raises(ContractError, match="provider_buffer_limit_exceeded"):
        _run(request, None, batched, limits=limits)


def test_event_after_terminal_inside_buffer_is_rejected() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request, mode="stream")
    adapter.stream_values = [
        ProviderAdapterBatch((ProviderAdapterTerminal(("evidence/output.json",)), ProviderAdapterChunk("late")))
    ]
    with pytest.raises(ContractError, match="provider_event_after_terminal"):
        _run(request, None, adapter)


def test_unsupported_capability_is_blocked_without_adapter_execution() -> None:
    payload = None
    request = _provider_request(payload, capability="embedding")
    adapter = FakeAdapter(request)

    outcome = _run(request, payload, adapter)

    assert outcome.public_result.status == "blocked"
    assert outcome.public_result.execution.blocker is not None
    assert outcome.public_result.execution.blocker.code == "unsupported_provider_capability"
    assert adapter.complete_calls == adapter.stream_pulls == 0
    assert adapter.cleanup_calls == 1


@pytest.mark.parametrize(
    ("payload", "limits", "code"),
    [
        ({"prompt": "xx"}, ProviderCallLimits(input_bytes=10), "provider_input_too_large"),
        ({"metadata": "xx"}, ProviderCallLimits(metadata_bytes=3), "provider_metadata_too_large"),
        ([[[0]]], ProviderCallLimits(nesting_depth=2), "provider_input_depth_exceeded"),
        (("not", "json"), ProviderCallLimits(), "invalid_provider_input"),
    ],
)
def test_input_boundaries_fail_closed(payload: object, limits: ProviderCallLimits, code: str) -> None:
    request = _provider_request(payload)
    adapter = FakeAdapter(request)
    with pytest.raises(ContractError, match=code):
        _run(request, payload, adapter, limits=limits)
    assert adapter.complete_calls == 0


@pytest.mark.parametrize("field_name", ["overall_seconds", "idle_seconds", "cleanup_seconds"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), 0.0, -1.0, 30.0001])
def test_timeout_limits_require_finite_positive_tightening(field_name: str, value: float) -> None:
    with pytest.raises(ValueError, match=field_name):
        if field_name == "overall_seconds":
            ProviderCallLimits(overall_seconds=value)
        elif field_name == "idle_seconds":
            ProviderCallLimits(idle_seconds=value)
        else:
            assert field_name == "cleanup_seconds"
            ProviderCallLimits(cleanup_seconds=value)


def test_timeout_limits_accept_defaults_and_exact_tightening_and_revalidate_forgery() -> None:
    request = _provider_request(None)
    assert _run(request, None, FakeAdapter(request), limits=ProviderCallLimits()).public_result.status == "completed"
    tightened = ProviderCallLimits(overall_seconds=0.5, idle_seconds=0.25, cleanup_seconds=0.125)
    assert _run(request, None, FakeAdapter(request), limits=tightened).public_result.status == "completed"

    forged = ProviderCallLimits()
    object.__setattr__(forged, "overall_seconds", float("nan"))
    with pytest.raises(ContractError, match="invalid_provider_limits"):
        _run(request, None, FakeAdapter(request), limits=forged)


def test_input_digest_and_adapter_identity_must_match() -> None:
    payload = {"prompt": "hello"}
    request = _provider_request(payload)
    adapter = FakeAdapter(request)
    forged_provider = adapter.descriptor.provider.model_copy(update={"adapter_id": "different-adapter"})
    adapter.descriptor = adapter.descriptor.model_copy(update={"provider": forged_provider})

    with pytest.raises(ContractError, match="provider_adapter_mismatch"):
        _run(request, payload, adapter)
    with pytest.raises(ContractError, match="provider_input_digest_mismatch"):
        _run(request, {"prompt": "changed"}, FakeAdapter(request))


def test_input_metadata_and_depth_accept_exact_limits() -> None:
    payload = {"metadata": "abcd"}
    payload_bytes = len(_canonical_bytes(payload))
    metadata_bytes = len(_canonical_bytes(payload["metadata"]))
    request = _provider_request(payload)
    limits = ProviderCallLimits(input_bytes=payload_bytes, metadata_bytes=metadata_bytes, nesting_depth=1)

    assert _run(request, payload, FakeAdapter(request), limits=limits).public_result.status == "completed"

    deeper = {"metadata": [0]}
    deep_request = _provider_request(deeper)
    with pytest.raises(ContractError, match="provider_input_depth_exceeded"):
        _run(deep_request, deeper, FakeAdapter(deep_request), limits=limits)


def test_stream_missing_terminal_fails() -> None:
    request = _provider_request(None)
    missing = FakeAdapter(request, mode="stream")
    missing.stream_values = [ProviderAdapterChunk("x")]
    with pytest.raises(ContractError, match="provider_stream_missing_terminal"):
        _run(request, None, missing)


def test_stream_does_not_pull_events_after_terminal() -> None:
    request = _provider_request(None)
    extra = FakeAdapter(request, mode="stream")
    extra.stream_values = [
        ProviderAdapterChunk("x"),
        ProviderAdapterTerminal(("evidence/output.json",)),
        ProviderAdapterChunk("ignored"),
    ]
    outcome = _run(request, None, extra)
    assert outcome.complete_text == "x"
    assert extra.stream_pulls == 2


def _expected_failure(code: str, status: Literal["failed", "blocked", "indeterminate"]) -> ProviderAdapterFailure:
    return ProviderAdapterFailure(
        code=code,
        category="policy" if status == "blocked" else "provider",
        retryable=False,
        evidence_refs=("evidence/failure.json",),
        status=status,
    )


@pytest.mark.parametrize("status", ["failed", "blocked", "indeterminate"])
def test_expected_failures_become_redacted_terminal_outcomes(
    status: Literal["failed", "blocked", "indeterminate"],
) -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    adapter.complete_value = _expected_failure("synthetic_failure", status)
    outcome = _run(request, None, adapter)

    assert outcome.complete_text is None
    assert outcome.public_result.status == status
    assert "synthetic_failure" in outcome.public_result.model_dump_json()


@pytest.mark.parametrize("failure", [RuntimeError("private provider response"), KeyError("private mapping value")])
def test_unknown_exception_is_indeterminate_without_exception_text(failure: Exception) -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    adapter.complete_value = failure

    outcome = _run(request, None, adapter)

    public_json = outcome.public_result.model_dump_json()
    assert outcome.public_result.status == "indeterminate"
    assert str(failure) not in public_json


@pytest.mark.parametrize(("timeout", "code"), [(30.0, "provider_call_timeout"), (5.0, "provider_idle_timeout")])
def test_overall_and_idle_timeout_are_typed(timeout: float, code: str) -> None:
    request = _provider_request(None)
    mode: Literal["complete", "stream"] = "complete" if timeout == 30.0 else "stream"
    adapter = FakeAdapter(request, mode=mode, clock=FakeClock(timeout))

    outcome = _run(request, None, adapter)

    assert outcome.public_result.status == "failed"
    assert outcome.public_result.execution.error is not None
    assert outcome.public_result.execution.error.code == code
    assert adapter.cleanup_calls == 1


def test_idle_deadline_applies_after_a_stream_chunk() -> None:
    class EndOfStreamClock(FakeClock):
        async def wait_for(self, awaitable: Awaitable[_T], timeout_seconds: float) -> _T:
            if timeout_seconds == 5.0 and self.observed_timeouts.count(5.0) == 1:
                if isinstance(awaitable, Coroutine):
                    awaitable.close()
                raise TimeoutError
            return await super().wait_for(awaitable, timeout_seconds)

    request = _provider_request(None)
    adapter = FakeAdapter(request, mode="stream", clock=EndOfStreamClock())
    outcome = _run(request, None, adapter)
    assert outcome.public_result.execution.error is not None
    assert outcome.public_result.execution.error.code == "provider_idle_timeout"
    assert adapter.stream_pulls == 1


def test_cleanup_failure_preserves_primary_success_with_diagnostic() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    adapter.cleanup_error = RuntimeError("private cleanup detail")

    outcome = _run(request, None, adapter)

    assert outcome.public_result.status == "completed"
    assert outcome.public_result.cleanup_succeeded is False
    assert outcome.public_result.cleanup_error_code == "cleanup_failed"
    assert "private cleanup detail" not in outcome.public_result.model_dump_json()


def test_cleanup_timeout_is_bounded_and_preserves_primary_success() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request, clock=FakeClock(1.0))

    outcome = _run(request, None, adapter)

    assert outcome.public_result.status == "completed"
    assert outcome.public_result.cleanup_error_code == "cleanup_failed"
    assert 1.0 in adapter.clock.observed_timeouts


def test_cleanup_failure_preserves_primary_failure() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    adapter.complete_value = _expected_failure("provider_failed", "failed")
    adapter.cleanup_error = RuntimeError("private cleanup detail")

    outcome = _run(request, None, adapter)

    assert outcome.public_result.status == "failed"
    assert outcome.public_result.execution.error is not None
    assert outcome.public_result.execution.error.code == "provider_failed"
    assert outcome.public_result.cleanup_error_code == "cleanup_failed"


def test_cancellation_stops_and_cleans_up_once() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    adapter.complete_value = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        _run(request, None, adapter)
    assert adapter.complete_calls == 1
    assert adapter.cleanup_calls == 1


def _cost_observation(amount: str, currency: str) -> ProviderCostObservation:
    return ProviderCostObservation.model_validate(
        {"amount": amount, "currency": currency, "observed_at": "2026-09-08T10:00:00Z"}
    )


def test_usage_and_decimal_cost_are_preserved_as_adapter_observations() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    usage = ProviderUsageMetadata(unit_kind="tokens", input_units=2, output_units=3, total_units=5)
    cost = _cost_observation("0.1250", "USD")
    adapter.complete_value = ProviderAdapterComplete("answer", ("evidence/output.json",), usage, cost)

    outcome = _run(request, None, adapter)

    assert outcome.public_result.usage == usage
    assert outcome.public_result.cost == cost
    assert outcome.public_result.cost is not None
    assert str(outcome.public_result.cost.amount) == "0.1250"
    assert outcome.public_result.execution.cost_claimed is False


def test_public_evidence_is_deterministic_for_same_fixture_and_clock() -> None:
    request = _provider_request({"prompt": "hello"})
    first = _run(request, {"prompt": "hello"}, FakeAdapter(request))
    second = _run(request, {"prompt": "hello"}, FakeAdapter(request))

    assert first.public_result.model_dump(mode="json") == second.public_result.model_dump(mode="json")


def test_forged_request_and_malformed_stream_event_are_rejected() -> None:
    request = _provider_request(None)
    forged = request.model_copy(update={"credentials_included": True})
    with pytest.raises(ContractError, match="invalid_provider_request"):
        _run(forged, None, FakeAdapter(request))

    adapter = FakeAdapter(request, mode="stream")
    adapter.stream_values = [object()]
    with pytest.raises(ContractError, match="invalid_provider_event"):
        _run(request, None, adapter)
