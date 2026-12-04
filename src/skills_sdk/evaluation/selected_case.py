"""Portable orchestration for one package-local behavioral evaluation case."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import cast

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.deterministic_v2 import evaluate_scenario_set_v2
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput, assess_pre_execution_safety
from skills_sdk.evaluation.selected_case_definition import (
    EvaluationMode as EvaluationMode,
)
from skills_sdk.evaluation.selected_case_definition import (
    SelectedCaseDefinition as SelectedCaseDefinition,
)
from skills_sdk.evaluation.selected_case_definition import (
    SemanticAssertion as SemanticAssertion,
)
from skills_sdk.evaluation.selected_case_definition import (
    _contract_error,
    _revalidate_definition,
)
from skills_sdk.evaluation.selected_case_definition import (
    load_selected_case as load_selected_case,
)
from skills_sdk.evaluation.selected_case_observation import (
    _blocked_observation,
    _has_judge_result,
    _judge_matches_case,
    _validated_observation,
)
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2, ScenarioObservationV2
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import _public_text_is_redaction_safe
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers import (
    DEFAULT_PROVIDER_CALL_LIMITS,
    JsonValue,
    ProviderAdapterComplete,
    ProviderCallOutcome,
    TextProviderAdapter,
    execute_provider_call,
)
from skills_sdk.providers.call import _normalize_json


@dataclass(frozen=True, slots=True)
class SuppliedTextProviderAdapter:
    """Controlled adapter for caller-supplied text; it performs no external I/O."""

    descriptor: TextProviderAdapterDescriptor
    text: str
    evidence_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        """Reject modes that this complete-only adapter cannot execute."""
        if self.descriptor.mode != "complete":
            raise _contract_error("unsupported_provider_mode", "supplied text adapter requires complete mode")

    async def complete(
        self,
        request: ProviderExecutionRequest,
        input_payload: JsonValue,
    ) -> ProviderAdapterComplete:
        """Return the caller-supplied text without performing external I/O."""
        del request, input_payload
        return ProviderAdapterComplete(text=self.text, evidence_refs=self.evidence_refs)

    async def cleanup(self) -> None:
        """Complete the no-op cleanup required by the adapter protocol."""
        return None


def _request_matches_definition(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    input_payload: JsonValue,
) -> bool:
    """Return whether the request and payload bind exactly to the selected case."""
    from skills_sdk.evaluation.skill_context import _request_matches_context_or_prompt

    return _request_matches_context_or_prompt(definition, request, input_payload)


def _canonical_input_payload(input_payload: JsonValue) -> JsonValue:
    """Freeze nested scalar subclasses before binding and provider dispatch."""
    plain_payload = _plain_input_containers(
        input_payload, depth=0, active=set(), remaining=[DEFAULT_PROVIDER_CALL_LIMITS.input_bytes]
    )
    _verify_json_input(plain_payload)
    normalized = _normalize_json(
        plain_payload, depth=0, maximum_depth=DEFAULT_PROVIDER_CALL_LIMITS.nesting_depth, active=set()
    )
    _verify_json_bytes(normalized)
    return cast(JsonValue, json.loads(json.dumps(normalized, ensure_ascii=False, allow_nan=False)))


def _verify_json_input(value: object) -> None:
    try:
        _verify_json_bytes(value)
    except ContractError:
        raise
    except RecursionError:
        raise _contract_error("provider_input_depth_exceeded", "provider input exceeds the depth limit") from None
    except (TypeError, ValueError, UnicodeError):
        raise _contract_error(
            "invalid_provider_input", "provider input must contain only JSON-compatible values"
        ) from None


def _verify_json_bytes(value: object) -> None:
    encoded_bytes = 0
    for part in json.JSONEncoder(sort_keys=True, separators=(",", ":")).iterencode(value):
        encoded_bytes += len(part.encode("utf-8"))
        if encoded_bytes > DEFAULT_PROVIDER_CALL_LIMITS.input_bytes:
            raise _contract_error("provider_input_too_large", "provider input exceeds the byte limit")


def _plain_input_containers(value: object, *, depth: int, active: set[int], remaining: list[int]) -> object:
    """Bound traversal and strip container overrides before JSON encoding."""
    _consume_input_budget(depth, remaining)
    if isinstance(value, (list, dict)):
        return _copy_input_children(value, depth + 1, active, remaining)
    return _plain_input_scalar(value)


def _consume_input_budget(depth: int, remaining: list[int]) -> None:
    remaining[0] -= 1
    if remaining[0] < 0:
        raise _contract_error("provider_input_too_large", "provider input exceeds the byte limit")
    if depth > DEFAULT_PROVIDER_CALL_LIMITS.nesting_depth:
        raise _contract_error("provider_input_depth_exceeded", "provider input exceeds the depth limit")


def _plain_input_scalar(value: object) -> object:
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    _verify_input_null(value)
    return None


def _verify_input_null(value: object) -> None:
    if value is not None:
        raise _contract_error("invalid_provider_input", "provider input must contain only JSON-compatible values")


def _copy_input_children(
    value: list[object] | dict[object, object], depth: int, active: set[int], remaining: list[int]
) -> object:
    identity = id(value)
    if identity in active:
        raise _contract_error("invalid_provider_input", "provider input contains a cyclic container")
    active.add(identity)
    try:
        if isinstance(value, dict):
            return _copy_input_mapping(value, depth, active, remaining)
        return _copy_input_list(value, depth, active, remaining)
    finally:
        active.remove(identity)


def _copy_input_list(value: list[object], depth: int, active: set[int], remaining: list[int]) -> list[object]:
    return [
        _plain_input_containers(item, depth=depth, active=active, remaining=remaining) for item in list.__iter__(value)
    ]


def _copy_input_mapping(
    value: dict[object, object], depth: int, active: set[int], remaining: list[int]
) -> dict[str, object]:
    items = _ordered_input_fields(value)
    return {key: _plain_input_containers(item, depth=depth, active=active, remaining=remaining) for key, item in items}


def _has_text_keys(value: dict[object, object]) -> bool:
    return all(isinstance(key, str) for key in dict.__iter__(value))


def _ordered_input_fields(value: dict[object, object]) -> list[tuple[str, object]]:
    if not _has_text_keys(value):
        raise _contract_error("invalid_provider_input", "provider input must contain only string keys")
    typed = cast(dict[str, object], value)
    ordered = sorted(((str.__str__(key), item) for key, item in dict.items(typed)), key=lambda pair: pair[0])
    if len({key for key, _item in ordered}) != len(ordered):
        raise _contract_error("invalid_provider_input", "provider input contains duplicate canonical keys")
    return ordered


def _validated_judge_artifact(value: object) -> SelectedCaseJudgeEvidence:
    """Validate raw host JSON and revalidate model instances alike."""
    if isinstance(value, SelectedCaseJudgeEvidence):
        value = value.model_dump(mode="json")
    return SelectedCaseJudgeEvidence.model_validate(value)


def _validated_selected_request(request: ProviderExecutionRequest) -> ProviderExecutionRequest:
    """Revalidate public request identity before observing execution adapters."""
    try:
        request = ProviderExecutionRequest.model_validate(request)
    except ValidationError:
        raise _contract_error("invalid_provider_request", "provider request failed revalidation") from None
    _verify_request_identity(request)
    return request


def _verify_request_identity(request: ProviderExecutionRequest) -> None:
    provider = request.provider
    identities = (
        provider.provider_id,
        provider.model_id,
        provider.version_or_digest,
        provider.adapter_id,
        provider.adapter_version_or_digest,
    )
    if not all(map(_public_text_is_redaction_safe, identities)):
        raise _contract_error("invalid_provider_request", "provider identity contains private values")


@dataclass(frozen=True, slots=True)
class _SelectedRun:
    definition: SelectedCaseDefinition
    request: ProviderExecutionRequest
    payload: JsonValue
    safety_evidence: object

    def receipt(self, observation: ScenarioObservationV2) -> EvaluationReceiptV2:
        return evaluate_scenario_set_v2(self.definition.scenario_set, (observation,), scorer=self.definition.scorer)

    def block(self, code: str, message: str, refs: tuple[str, ...] = ()) -> ScenarioObservationV2:
        return _blocked_observation(self.definition, self.request, code, message, refs)


async def execute_selected_case(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    input_payload: JsonValue | SelectedCaseExecutionInput,
    adapter: TextProviderAdapter | None,
    assertion_evidence: object,
) -> EvaluationReceiptV2:
    """Execute one injected provider call and evaluate bound assertion evidence."""
    run = _prepare_selected_run(definition, request, input_payload)
    blocker = _execution_blocker(run)
    if blocker is not None:
        return run.receipt(blocker)
    return run.receipt(await _execute_with_evidence(run, adapter, assertion_evidence))


def _prepare_selected_run(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    inputs: JsonValue | SelectedCaseExecutionInput,
) -> _SelectedRun:
    payload, safety = (
        (inputs.payload, inputs.safety_evidence) if isinstance(inputs, SelectedCaseExecutionInput) else (inputs, None)
    )
    definition = _revalidate_definition(definition)
    return _SelectedRun(definition, _validated_selected_request(request), _canonical_input_payload(payload), safety)


def _execution_blocker(run: _SelectedRun) -> ScenarioObservationV2 | None:
    if not _request_matches_definition(run.definition, run.request, run.payload):
        return run.block("selected_case_request_mismatch", "provider request does not bind the selected case")
    if run.request.status == "blocked":
        return _request_blocker(run)
    blocker = assess_pre_execution_safety(run.request, run.safety_evidence, package_root=run.definition._package_root)
    if blocker is not None:
        return run.block(blocker.code, blocker.message, blocker.evidence_refs)
    return None


def _request_blocker(run: _SelectedRun) -> ScenarioObservationV2:
    blocker = run.request.blocker
    code = blocker.code if blocker is not None else "provider_request_blocked"
    refs = blocker.evidence_refs if blocker is not None else run.request.evidence_refs
    return run.block(code, "provider request was blocked before execution", refs)


async def _execute_with_evidence(
    run: _SelectedRun, adapter: TextProviderAdapter | None, raw_evidence: object
) -> ScenarioObservationV2:
    if adapter is None or raw_evidence is None:
        return run.block("provider_adapter_required", "adapter and assertion evidence are required")
    try:
        evidence = _validated_judge_artifact(raw_evidence)
    except (AttributeError, TypeError, ValueError, ValidationError, PydanticSerializationError):
        return run.block("invalid_judge_evidence", "assertion evidence failed boundary validation")
    return await _execute_with_judge(run, adapter, evidence)


async def _execute_with_judge(
    run: _SelectedRun, adapter: TextProviderAdapter, evidence: SelectedCaseJudgeEvidence
) -> ScenarioObservationV2:
    if not _judge_matches_case(run.definition, run.request, evidence):
        return run.block("selected_case_identity_mismatch", "assertion evidence does not bind the selected case")
    if not _has_judge_result(evidence):
        return run.block("judge_result_ref_required", "judge result reference must be supplied by the host")
    try:
        outcome = await execute_provider_call(run.request, run.payload, adapter)
    except ContractError as exc:
        if exc.code not in {"invalid_provider_failure", "provider_output_too_large"}:
            raise
        return run.block(exc.code, "provider execution could not produce available output")
    return _observe_provider_outcome(run, evidence, outcome)


def _observe_provider_outcome(
    run: _SelectedRun, evidence: SelectedCaseJudgeEvidence, outcome: ProviderCallOutcome
) -> ScenarioObservationV2:
    text = outcome.complete_text
    digest = outcome.public_result.output_sha256
    if text is None or digest is None:
        return _unavailable_output(run, outcome)
    refs = outcome.public_result.execution.evidence_refs
    if not all(map(_public_text_is_redaction_safe, refs)):
        return run.block(
            "private_provider_evidence_ref", "provider evidence references contain credential-shaped values"
        )
    return _validated_observation(run.definition, run.request, evidence, text, digest, refs)


def _unavailable_output(run: _SelectedRun, outcome: ProviderCallOutcome) -> ScenarioObservationV2:
    execution = outcome.public_result.execution
    failure = execution.blocker or execution.error
    code = failure.code if failure is not None else "provider_output_unavailable"
    refs = failure.evidence_refs if failure is not None else ("references/evals.yaml",)
    retryable = execution.error.retryable if execution.error is not None else False
    return run.block(code, f"provider execution {execution.status}; retryable={str(retryable).lower()}", refs)


__all__ = [
    "EvaluationMode",
    "SelectedCaseDefinition",
    "SuppliedTextProviderAdapter",
    "execute_selected_case",
    "load_selected_case",
]
