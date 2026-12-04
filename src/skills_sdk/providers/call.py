"""Bounded orchestration for one injected offline text-provider adapter."""

from __future__ import annotations

from asyncio import CancelledError
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import ValidationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider_call import (
    ProviderCallPublicResult,
)
from skills_sdk.models.provider_execution import (
    ProviderExecutionBlocker,
    ProviderExecutionError,
    ProviderExecutionRequest,
    ProviderExecutionResult,
)
from skills_sdk.providers._call_boundaries import (
    _AdapterBindings,
    _captured,
    _cleanup,
    _clock_wait_for,
    _ClockBindings,
    _read_adapter,
    _read_clock,
    _read_clock_bindings,
)
from skills_sdk.providers._call_stream import _event_digest, _run_complete, _run_stream, _Terminal, _utf8_bytes
from skills_sdk.providers._payload import (
    _metadata_text,
    _require_metadata_budget,
    _validate_evidence_refs,
    _validate_request_and_input,
)
from skills_sdk.providers._payload import _normalize_json as _normalize_json
from skills_sdk.providers.types import (
    DEFAULT_PROVIDER_CALL_CLOCK,
    DEFAULT_PROVIDER_CALL_LIMITS,
    JsonValue,
    ProviderAdapterFailure,
    ProviderCallClock,
    ProviderCallLimits,
    ProviderCallOutcome,
    TextProviderAdapter,
)

type _FailureCategory = Literal["provider", "adapter", "transport", "timeout", "policy", "unknown"]
type _FailureStatus = Literal["failed", "blocked", "indeterminate"]


def _contract_error(code: str, message: str) -> ContractError:
    return ContractError(code, message)


@dataclass(frozen=True, slots=True)
class _FailureEvidence:
    code: str
    category: _FailureCategory
    status: _FailureStatus
    retryable: bool
    refs: tuple[str, ...]


def _failure_terminal(failure: ProviderAdapterFailure) -> _Terminal:
    evidence = _failure_evidence(failure)
    _check_failure_budget(evidence)
    event_sha256 = _event_digest([{"kind": "terminal", "sequence": 0, "status": evidence.status}])
    try:
        return _bind_failure_terminal(evidence, event_sha256)
    except ValidationError:
        raise _contract_error("invalid_provider_failure", "provider failure evidence failed validation") from None


def _failure_evidence(failure: ProviderAdapterFailure) -> _FailureEvidence:
    code = _metadata_text(failure.code, "invalid_provider_failure")
    category = cast(_FailureCategory, _metadata_text(failure.category, "invalid_provider_failure"))
    status = cast(_FailureStatus, _metadata_text(failure.status, "invalid_provider_failure"))
    if type(failure.retryable) is not bool:
        raise _contract_error("invalid_provider_failure", "provider failure evidence failed validation")
    evidence_refs = _validate_evidence_refs(failure.evidence_refs, "invalid_provider_failure")
    return _FailureEvidence(code, category, status, failure.retryable, evidence_refs)


def _check_failure_budget(evidence: _FailureEvidence) -> None:
    _require_metadata_budget(
        {
            "category": evidence.category,
            "code": evidence.code,
            "evidence_refs": list(evidence.refs),
            "retryable": evidence.retryable,
            "status": evidence.status,
        },
        "invalid_provider_failure",
    )


def _bind_failure_terminal(evidence: _FailureEvidence, digest: str) -> _Terminal:
    code, category, refs = evidence.code, evidence.category, evidence.refs
    if evidence.status == "blocked":
        blocker = ProviderExecutionBlocker(
            code=code, category="transport" if category == "timeout" else category, evidence_refs=refs
        )
        return _Terminal("blocked", None, None, digest, 1, 0, None, None, refs, blocker=blocker)
    error = ProviderExecutionError(code=code, category=category, retryable=evidence.retryable, evidence_refs=refs)
    return _Terminal(evidence.status, None, None, digest, 1, 0, None, None, refs, error=error)


def _execution_result(
    request: ProviderExecutionRequest, terminal: _Terminal, started_at: datetime, finished_at: datetime
) -> ProviderExecutionResult:
    try:
        payload = _execution_identity(request)
        payload.update(_execution_observation(terminal, started_at, finished_at))
        result = ProviderExecutionResult.model_validate(payload)
        return result.validate_against_request(request)
    except (ValidationError, ValueError):
        raise _contract_error("invalid_provider_result", "provider result evidence failed validation") from None


def _execution_identity(request: ProviderExecutionRequest) -> dict[str, object]:
    return {
        "schema_version": "provider-execution-result/v1",
        "result_id": f"{request.request_id}.result",
        "request_id": request.request_id,
        "request_sha256": canonical_json_sha256(request.model_dump(mode="json")),
        "idempotency_key_sha256": request.idempotency_key_sha256,
        "candidate": request.candidate.model_dump(mode="json"),
        "scenario_set_id": request.scenario_set_id,
        "case_id": request.case_id,
        "provider": request.provider.model_dump(mode="json"),
    }


def _execution_observation(terminal: _Terminal, started_at: datetime, finished_at: datetime) -> dict[str, object]:
    return {
        "status": terminal.status,
        "started_at": started_at.isoformat().replace("+00:00", "Z"),
        "finished_at": finished_at.isoformat().replace("+00:00", "Z"),
        "output_sha256": terminal.output_sha256,
        "usage": terminal.usage.model_dump(mode="json") if terminal.usage else None,
        "evidence_refs": terminal.evidence_refs,
        "blocker": terminal.blocker.model_dump(mode="json") if terminal.blocker else None,
        "error": terminal.error.model_dump(mode="json") if terminal.error else None,
        "sdk_execution_performed": False,
        "credentials_retained": False,
        "raw_payloads_retained": False,
        "cost_claimed": False,
    }


def _terminal_from_observed(observed: object) -> _Terminal:
    if isinstance(observed, _Terminal):
        return observed
    if isinstance(observed, ProviderAdapterFailure):
        return _failure_terminal(observed)
    return _terminal_from_failure(observed)


def _terminal_from_failure(observed: object) -> _Terminal:
    if isinstance(observed, TimeoutError):
        return _failure_terminal(_call_timeout())
    if isinstance(observed, (ContractError, CancelledError)):
        raise observed
    if isinstance(observed, BaseException):
        return _failure_terminal(_call_indeterminate())
    raise _contract_error("invalid_provider_adapter", "provider adapter returned no terminal outcome")


def _call_timeout() -> ProviderAdapterFailure:
    return ProviderAdapterFailure(
        code="provider_call_timeout", category="timeout", retryable=True, evidence_refs=("provider-call/timeout",)
    )


def _call_indeterminate() -> ProviderAdapterFailure:
    return ProviderAdapterFailure(
        code="provider_call_indeterminate",
        category="unknown",
        retryable=False,
        evidence_refs=("provider-call/indeterminate",),
        status="indeterminate",
    )


@dataclass(frozen=True, slots=True)
class _CallInputs:
    request: ProviderExecutionRequest
    payload: JsonValue
    adapter: _AdapterBindings
    clock: _ClockBindings
    limits: ProviderCallLimits


async def execute_provider_call(
    request: ProviderExecutionRequest,
    input_payload: JsonValue,
    adapter: TextProviderAdapter,
    *,
    limits: ProviderCallLimits = DEFAULT_PROVIDER_CALL_LIMITS,
    clock: ProviderCallClock = DEFAULT_PROVIDER_CALL_CLOCK,
) -> ProviderCallOutcome:
    """Execute one bounded offline provider call through an injected adapter."""
    _validate_limits(limits)
    request, input_payload = _validate_request_and_input(request, input_payload, limits)
    clock_bindings = await _read_clock_bindings(clock)
    bindings = await _read_adapter(adapter, request)
    return await _execute_prepared_call(_CallInputs(request, input_payload, bindings, clock_bindings, limits))


def _validate_limits(limits: ProviderCallLimits) -> None:
    if type(limits) is not ProviderCallLimits:
        raise _contract_error("invalid_provider_limits", "provider call limits failed validation")
    try:
        limits.__post_init__()
    except ValueError:
        raise _contract_error("invalid_provider_limits", "provider call limits failed validation") from None


async def _execute_prepared_call(inputs: _CallInputs) -> ProviderCallOutcome:
    try:
        started_at = await _read_clock(inputs.clock.now)
        terminal = await _run_bounded_call(inputs)
    finally:
        cleanup_succeeded = await _cleanup(inputs.adapter, inputs.limits, inputs.clock)
    finished_at = await _read_clock(inputs.clock.now)
    execution = _execution_result(inputs.request, terminal, started_at, finished_at)
    return _public_outcome(inputs.adapter.descriptor.mode, terminal, execution, cleanup_succeeded)


async def _run_bounded_call(inputs: _CallInputs) -> _Terminal:
    if inputs.request.declared_capability != "response_generation":
        return _failure_terminal(_unsupported_capability())
    observed = await _captured(_run_with_deadline(inputs))
    return _terminal_from_observed(observed)


async def _run_with_deadline(inputs: _CallInputs) -> object:
    return await _clock_wait_for(inputs.clock, _adapter_operation(inputs), inputs.limits.overall_seconds)


def _adapter_operation(inputs: _CallInputs) -> Awaitable[_Terminal]:
    request, payload, adapter, limits = inputs.request, inputs.payload, inputs.adapter, inputs.limits
    if adapter.descriptor.mode == "stream":
        return _run_stream(request, payload, adapter, limits, inputs.clock)
    return _run_complete(request, payload, adapter, limits)


def _unsupported_capability() -> ProviderAdapterFailure:
    return ProviderAdapterFailure(
        code="unsupported_provider_capability",
        category="adapter",
        retryable=False,
        evidence_refs=("provider-call/capability",),
        status="blocked",
    )


def _public_outcome(
    mode: Literal["complete", "stream"], terminal: _Terminal, execution: ProviderExecutionResult, cleaned: bool
) -> ProviderCallOutcome:
    try:
        result = ProviderCallPublicResult(
            request_id=execution.request_id,
            mode=mode,
            execution=execution,
            **_public_observation(terminal, cleaned),
        )
    except ValidationError:
        raise _contract_error("invalid_provider_result", "provider result evidence failed validation") from None
    return ProviderCallOutcome(public_result=result, complete_text=terminal.text)


def _public_observation(terminal: _Terminal, cleaned: bool) -> dict[str, Any]:
    return {
        "status": terminal.status,
        "event_count": terminal.event_count,
        "output_bytes": len(_utf8_bytes(terminal.text)) if terminal.text is not None else 0,
        "output_sha256": terminal.output_sha256,
        "event_sha256": terminal.event_sha256,
        "max_buffered_events": terminal.max_buffered_events,
        "cleanup_attempted": True,
        "cleanup_succeeded": cleaned,
        "cleanup_error_code": None if cleaned else "cleanup_failed",
        "usage": terminal.usage,
        "cost": terminal.cost,
    }


__all__ = ["execute_provider_call"]
