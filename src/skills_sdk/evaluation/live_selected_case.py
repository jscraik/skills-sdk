"""Run one selected case through injected provider and semantic-judge adapters."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import re
from asyncio import CancelledError, gather
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Protocol, cast

from pydantic_core import PydanticSerializationError

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.deterministic_v2 import evaluate_scenario_set_v2
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput, assess_pre_execution_safety
from skills_sdk.evaluation.selected_case import (
    SelectedCaseDefinition,
    SemanticAssertion,
    _blocked_observation,
    _canonical_input_payload,
    _request_matches_definition,
    _revalidate_definition,
    _validated_judge_artifact,
    _validated_observation,
)
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import _public_text_is_redaction_safe
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers import (
    DEFAULT_PROVIDER_CALL_CLOCK,
    DEFAULT_PROVIDER_CALL_LIMITS,
    JsonValue,
    ProviderCallLimits,
    ProviderCallOutcome,
    TextProviderAdapter,
    execute_provider_call,
)


@dataclass(frozen=True, slots=True)
class SelectedCaseJudgeInput:
    """Private actual output and public identities supplied to one host judge."""

    request: ProviderExecutionRequest
    output_text: str = field(repr=False)
    output_sha256: str
    assertion_contract_sha256: str
    assertions: tuple[SemanticAssertion, ...]


class SelectedCaseJudgeAdapter(Protocol):
    """Host-owned judge that returns evidence for the actual provider output."""

    @property
    def identity(self) -> ProviderIdentityV2: ...

    async def judge(self, inputs: SelectedCaseJudgeInput) -> object: ...

    async def cleanup(self) -> None: ...


@dataclass(frozen=True, slots=True)
class _JudgeBindings:
    identity: ProviderIdentityV2
    judge: Callable[[SelectedCaseJudgeInput], Awaitable[object]]
    cleanup: Callable[[], Awaitable[None]]


def _blocked(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    code: str,
    evidence_refs: tuple[str, ...] = (),
    *,
    runner: ProviderIdentityV2 | None = None,
) -> EvaluationReceiptV2:
    if type(code) is not str or re.fullmatch(r"[a-z0-9_]+", code) is None or not _public_text_is_redaction_safe(code):
        code = "invalid_provider_error_code"
    observation = _blocked_observation(definition, request, code, f"selected-case {code}", evidence_refs, runner=runner)
    return evaluate_scenario_set_v2(definition.scenario_set, (observation,), scorer=definition.scorer)


def _request_matches_snapshot(request: ProviderExecutionRequest, snapshot: dict[str, object]) -> bool:
    try:
        return request.model_dump(mode="json") == snapshot
    except (TypeError, ValueError, PydanticSerializationError):
        return False


async def _judge_bindings(judge: SelectedCaseJudgeAdapter | None) -> _JudgeBindings | None:
    if judge is None:
        return None

    observed = (await gather(_read_judge_bindings(judge), return_exceptions=True))[0]
    if isinstance(observed, BaseException):
        return None
    return observed


async def _read_judge_bindings(judge: SelectedCaseJudgeAdapter) -> _JudgeBindings | None:
    raw_identity, raw_judge, raw_cleanup = judge.identity, judge.judge, judge.cleanup
    if not isinstance(raw_identity, ProviderIdentityV2):
        return None
    identity = ProviderIdentityV2.model_validate(raw_identity.model_dump(mode="json"))
    if not _valid_async_hooks(raw_judge, raw_cleanup):
        return None
    if not _public_adapter_identity(identity):
        return None
    return _JudgeBindings(identity, raw_judge, raw_cleanup)


def _valid_async_hooks(judge: Callable[..., object], cleanup: Callable[..., object]) -> bool:
    if not inspect.iscoroutinefunction(judge) or not inspect.iscoroutinefunction(cleanup):
        return False
    inspect.signature(judge).bind(None)
    inspect.signature(cleanup).bind()
    return True


def _public_adapter_identity(identity: ProviderIdentityV2) -> bool:
    fields = (
        identity.provider_id,
        identity.model_id,
        identity.version_or_digest,
        identity.adapter_id,
        identity.adapter_version_or_digest,
    )
    return all(map(_public_text_is_redaction_safe, fields))


def _consume_detached_judge_result(task: asyncio.Task[object]) -> None:
    if task.cancelled():
        return
    try:
        task.exception()
    except CancelledError:
        return


async def _bounded_judge_wait(awaitable: Awaitable[object], seconds: float) -> object:
    """Return at the deadline even when a host hook ignores cancellation."""
    waiter = asyncio.create_task(DEFAULT_PROVIDER_CALL_CLOCK.wait_for(awaitable, seconds))
    try:
        done, _pending = await asyncio.wait({waiter}, timeout=seconds)
        if waiter in done:
            return waiter.result()
        waiter.cancel()
        waiter.add_done_callback(_consume_detached_judge_result)
        raise TimeoutError
    except CancelledError:
        waiter.cancel()
        waiter.add_done_callback(_consume_detached_judge_result)
        raise


async def _judge_once(
    judge: _JudgeBindings, inputs: SelectedCaseJudgeInput, limits: ProviderCallLimits
) -> tuple[object | None, str | None]:
    evidence: object | None = None
    failure: str | None = None
    try:
        evidence, failure = await _invoke_judge(judge, inputs, limits.overall_seconds)
    finally:
        cleanup_failure = await _cleanup_judge(judge, limits.cleanup_seconds)
        if failure is None:
            failure = cleanup_failure
    return evidence, failure


async def _invoke_judge(
    judge: _JudgeBindings, inputs: SelectedCaseJudgeInput, seconds: float
) -> tuple[object | None, str | None]:
    observed = (await gather(_bounded_judge_wait(_call_judge(judge, inputs), seconds), return_exceptions=True))[0]
    if isinstance(observed, CancelledError):
        return None, "judge_execution_failed"
    if isinstance(observed, TimeoutError):
        return None, "judge_timeout"
    if isinstance(observed, BaseException):
        return None, "judge_execution_failed"
    return observed, None


async def _call_judge(judge: _JudgeBindings, inputs: SelectedCaseJudgeInput) -> object:
    return await judge.judge(inputs)


async def _cleanup_judge(judge: _JudgeBindings, seconds: float) -> str | None:
    result = (await gather(_bounded_judge_wait(_call_judge_cleanup(judge), seconds), return_exceptions=True))[0]
    if isinstance(result, CancelledError):
        return "judge_cleanup_failed"
    if isinstance(result, TimeoutError):
        return "judge_cleanup_timeout"
    if result is not None:
        return "judge_cleanup_failed"
    return None


async def _call_judge_cleanup(judge: _JudgeBindings) -> object:
    cleanup = cast(Callable[[], Awaitable[object]], judge.cleanup)
    return await cleanup()


async def _convert_judge_evidence(value: object) -> SelectedCaseJudgeEvidence:
    return _validated_judge_artifact(value)


async def execute_selected_case_with_judge(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    input_payload: JsonValue | SelectedCaseExecutionInput,
    adapter: TextProviderAdapter | None,
    judge: SelectedCaseJudgeAdapter | None,
) -> EvaluationReceiptV2:
    """Execute one provider call, then judge its actual output before scoring."""

    return await _execute_selected_case_with_judge(
        definition, request, input_payload, adapter, judge, _request_matches_definition
    )


async def _execute_selected_case_with_judge(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    input_payload: JsonValue | SelectedCaseExecutionInput,
    adapter: TextProviderAdapter | None,
    judge: SelectedCaseJudgeAdapter | None,
    matches_request: Callable[[SelectedCaseDefinition, ProviderExecutionRequest, JsonValue], bool],
) -> EvaluationReceiptV2:
    """Share the bounded lifecycle with an explicitly selected private binding check."""

    run = await _prepare_live_run(definition, request, input_payload)
    blocked = _pre_execution_blocker(run, matches_request)
    if blocked is not None:
        return blocked
    return await _execute_bound_judge(run, adapter, judge)


@dataclass(frozen=True, slots=True)
class _LiveSelectedRun:
    definition: SelectedCaseDefinition
    request: ProviderExecutionRequest
    payload: JsonValue
    safety: object

    def block(self, code: str, refs: tuple[str, ...] = ()) -> EvaluationReceiptV2:
        return _blocked(self.definition, self.request, code, refs)


async def _prepare_live_run(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    input_payload: JsonValue | SelectedCaseExecutionInput,
) -> _LiveSelectedRun:
    safety = None
    if isinstance(input_payload, SelectedCaseExecutionInput):
        safety = input_payload.safety_evidence
        input_payload = input_payload.payload
    stable_definition = await _await_definition(definition)
    validated_request = await _await_request(request)
    payload = _canonical_input_payload(input_payload)
    return _LiveSelectedRun(stable_definition, validated_request, payload, safety)


async def _await_definition(definition: SelectedCaseDefinition) -> SelectedCaseDefinition:
    observed = (await gather(_check_definition(definition), return_exceptions=True))[0]
    if isinstance(observed, BaseException):
        raise ContractError(
            "invalid_selected_case_definition", "selected-case definition failed revalidation"
        ) from None
    return observed


async def _check_definition(definition: SelectedCaseDefinition) -> SelectedCaseDefinition:
    return _revalidate_definition(definition)


async def _await_request(request: ProviderExecutionRequest) -> ProviderExecutionRequest:
    observed = (await gather(_check_request(request), return_exceptions=True))[0]
    if isinstance(observed, BaseException):
        raise ContractError("invalid_provider_request", "provider request failed revalidation") from None
    if not _public_adapter_identity(observed.provider):
        raise ContractError("invalid_provider_request", "provider identity contains private values")
    return observed


async def _check_request(request: ProviderExecutionRequest) -> ProviderExecutionRequest:
    return ProviderExecutionRequest.model_validate(request)


def _pre_execution_blocker(
    run: _LiveSelectedRun,
    matches_request: Callable[[SelectedCaseDefinition, ProviderExecutionRequest, JsonValue], bool],
) -> EvaluationReceiptV2 | None:
    if not matches_request(run.definition, run.request, run.payload):
        return run.block("selected_case_request_mismatch")
    if run.request.status != "prepared":
        return _blocked_request(run)
    safety = assess_pre_execution_safety(run.request, run.safety, package_root=run.definition._package_root)
    if safety is not None:
        return run.block(safety.code, safety.evidence_refs)
    return None


def _blocked_request(run: _LiveSelectedRun) -> EvaluationReceiptV2:
    blocker = run.request.blocker
    code = blocker.code if blocker is not None else "provider_request_blocked"
    refs = blocker.evidence_refs if blocker is not None else run.request.evidence_refs
    return run.block(code, refs)


async def _execute_bound_judge(
    run: _LiveSelectedRun, adapter: TextProviderAdapter | None, judge: SelectedCaseJudgeAdapter | None
) -> EvaluationReceiptV2:
    if adapter is None:
        return run.block("provider_adapter_required")
    bindings = await _judge_bindings(judge)
    if bindings is None:
        return run.block("judge_adapter_required")
    try:
        limits = replace(DEFAULT_PROVIDER_CALL_LIMITS)
    except (AttributeError, TypeError, ValueError):
        return run.block("invalid_judge_limits")
    return await _dispatch_with_bound_judge(run, adapter, bindings, limits)


async def _dispatch_with_bound_judge(
    run: _LiveSelectedRun, adapter: TextProviderAdapter, bindings: _JudgeBindings, limits: ProviderCallLimits
) -> EvaluationReceiptV2:
    dispatched = _snapshot_call(run)
    output = await _run_provider(run, adapter, dispatched)
    if isinstance(output, EvaluationReceiptV2):
        return output
    return await _evaluate_judged_output(run, dispatched, output, bindings, limits)


@dataclass(frozen=True, slots=True)
class _DispatchedCall:
    definition: SelectedCaseDefinition
    request_snapshot: dict[str, object]
    stable_request: ProviderExecutionRequest

    def block(
        self, code: str, refs: tuple[str, ...] = (), *, runner: ProviderIdentityV2 | None = None
    ) -> EvaluationReceiptV2:
        return _blocked(self.definition, self.stable_request, code, refs, runner=runner)


def _snapshot_call(run: _LiveSelectedRun) -> _DispatchedCall:
    payload = run.request.model_dump(mode="json")
    return _DispatchedCall(run.definition, payload, ProviderExecutionRequest.model_validate(payload))


@dataclass(frozen=True, slots=True)
class _LiveOutput:
    text: str
    digest: str
    refs: tuple[str, ...]


async def _run_provider(
    run: _LiveSelectedRun, adapter: TextProviderAdapter, dispatched: _DispatchedCall
) -> _LiveOutput | EvaluationReceiptV2:
    try:
        outcome = await execute_provider_call(run.request, run.payload, adapter)
    except ContractError as exc:
        return dispatched.block(exc.code)
    if not _request_matches_snapshot(run.request, dispatched.request_snapshot):
        return dispatched.block("selected_case_request_mutated")
    return _verified_provider_outcome(dispatched, outcome)


def _verified_provider_outcome(
    dispatched: _DispatchedCall, outcome: ProviderCallOutcome
) -> _LiveOutput | EvaluationReceiptV2:
    execution = outcome.public_result.execution
    try:
        execution.validate_against_request(dispatched.stable_request)
    except ValueError:
        return dispatched.block("selected_case_request_mutated", execution.evidence_refs)
    if not outcome.public_result.cleanup_succeeded:
        return _provider_failure(dispatched, outcome, "provider_cleanup_failed", execution.evidence_refs)
    return _read_live_output(dispatched, outcome)


def _provider_failure(
    dispatched: _DispatchedCall, outcome: ProviderCallOutcome, code: str, refs: tuple[str, ...]
) -> EvaluationReceiptV2:
    execution = outcome.public_result.execution
    failure = execution.blocker or execution.error
    return (
        dispatched.block(failure.code, failure.evidence_refs) if failure is not None else dispatched.block(code, refs)
    )


def _read_live_output(dispatched: _DispatchedCall, outcome: ProviderCallOutcome) -> _LiveOutput | EvaluationReceiptV2:
    text, digest = outcome.complete_text, outcome.public_result.output_sha256
    if text is None or digest is None:
        return _provider_failure(dispatched, outcome, "provider_output_unavailable", ())
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
        return dispatched.block("invalid_provider_output")
    refs = outcome.public_result.execution.evidence_refs
    if not all(map(_public_text_is_redaction_safe, refs)):
        return dispatched.block("private_provider_evidence_ref")
    return _LiveOutput(text, digest, refs)


async def _evaluate_judged_output(
    run: _LiveSelectedRun, call: _DispatchedCall, output: _LiveOutput, judge: _JudgeBindings, limits: ProviderCallLimits
) -> EvaluationReceiptV2:
    inputs = _judge_input(call.definition, call.request_snapshot, output)
    judge_request = inputs.request
    raw, failure = await _judge_once(judge, inputs, limits)
    if not _judge_requests_match(run.request, judge_request, call.request_snapshot):
        return call.block("selected_case_request_mutated", output.refs, runner=judge.identity)
    if failure is not None:
        return call.block(failure, output.refs, runner=judge.identity)
    return await _evaluate_live_evidence(call, output, judge.identity, raw)


def _judge_input(
    definition: SelectedCaseDefinition, request_snapshot: dict[str, object], output: _LiveOutput
) -> SelectedCaseJudgeInput:
    return SelectedCaseJudgeInput(
        request=ProviderExecutionRequest.model_validate(request_snapshot),
        output_text=output.text,
        output_sha256=output.digest,
        assertion_contract_sha256=definition.assertion_contract_sha256,
        assertions=definition.semantic_assertions,
    )


def _judge_requests_match(
    provider: ProviderExecutionRequest, judge: ProviderExecutionRequest, snapshot: dict[str, object]
) -> bool:
    return _request_matches_snapshot(provider, snapshot) and _request_matches_snapshot(judge, snapshot)


async def _evaluate_live_evidence(
    call: _DispatchedCall, output: _LiveOutput, identity: ProviderIdentityV2, raw: object
) -> EvaluationReceiptV2:
    evidence = (await gather(_convert_judge_evidence(raw), return_exceptions=True))[0]
    if isinstance(evidence, BaseException):
        return call.block("invalid_judge_evidence", output.refs, runner=identity)
    if evidence.judge != identity:
        return call.block("judge_identity_mismatch", output.refs, runner=identity)
    definition = call.definition
    observation = _validated_observation(
        definition, call.stable_request, evidence, output.text, output.digest, output.refs
    )
    return evaluate_scenario_set_v2(definition.scenario_set, (observation,), scorer=definition.scorer)


__all__ = ["SelectedCaseJudgeAdapter", "SelectedCaseJudgeInput", "execute_selected_case_with_judge"]
