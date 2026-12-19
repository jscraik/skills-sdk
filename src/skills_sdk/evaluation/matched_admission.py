"""Whole-batch matched execution admission without accessing host capabilities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.matched_calibration import DimensionalJudgeAdapter
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext, _request_matches_plugin_context
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput, assess_pre_execution_safety
from skills_sdk.evaluation.selected_case import (
    SelectedCaseDefinition,
    _revalidate_definition,
)
from skills_sdk.models.evaluation_v2 import ScenarioSetV2
from skills_sdk.models.matched_comparison import MatchedCaseBinding, MatchedComparisonPlan, MatchedLaneSpec
from skills_sdk.models.matched_ingress import _canonical_matched_input
from skills_sdk.models.matched_plugin_calibration import _require_variant_calibration
from skills_sdk.models.matched_plugin_scope import MatchedPluginCaseScope
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers.types import CompleteTextProviderAdapter, StreamingTextProviderAdapter

if TYPE_CHECKING:
    from skills_sdk.models.plugin_safety import PluginPreExecutionSafetyEvidence


class MatchedCompleteProviderAdapter(CompleteTextProviderAdapter, Protocol):
    """Complete-mode provider exposing the frozen matched generation settings."""

    if TYPE_CHECKING:

        @property
        def parameters(self) -> ScorerJudgeParameters: ...
    else:
        parameters: ScorerJudgeParameters


class MatchedStreamingProviderAdapter(StreamingTextProviderAdapter, Protocol):
    """Pull-stream provider exposing the frozen matched generation settings."""

    if TYPE_CHECKING:

        @property
        def parameters(self) -> ScorerJudgeParameters: ...
    else:
        parameters: ScorerJudgeParameters


type MatchedProviderAdapter = MatchedCompleteProviderAdapter | MatchedStreamingProviderAdapter


@dataclass(frozen=True, slots=True)
class MatchedTrialAdapters:
    """Fresh host capabilities for one additional trial, with single-call cleanup."""

    provider: MatchedProviderAdapter
    judge: DimensionalJudgeAdapter


@dataclass(frozen=True, slots=True)
class MatchedVariantExecution:
    """Private execution capabilities retained outside portable receipt models."""

    definition: SelectedCaseDefinition
    request: ProviderExecutionRequest
    inputs: SelectedCaseExecutionInput
    provider: MatchedProviderAdapter
    judge: DimensionalJudgeAdapter
    plugin_context: PluginExecutionContext | None = None
    additional_trials: tuple[MatchedTrialAdapters, ...] = ()


@dataclass(frozen=True, slots=True)
class MatchedCaseExecution:
    """One ordered active case executed independently against both variants."""

    baseline: MatchedVariantExecution
    candidate: MatchedVariantExecution


def _require_calibration(plan: MatchedComparisonPlan, lane: MatchedLaneSpec, variant: str, raw: object) -> None:
    _require_variant_calibration(plan, lane, variant, raw)


_VariantName = Literal["baseline", "candidate"]
_VARIANT_NAMES: tuple[_VariantName, _VariantName] = ("baseline", "candidate")


@dataclass(frozen=True, slots=True)
class _VariantBinding:
    scenarios: ScenarioSetV2
    scope: MatchedPluginCaseScope
    case: MatchedCaseBinding
    capture: PluginPackageValidation
    input_digest: str
    scenario_set_id: str


def _variant_binding(plan: MatchedComparisonPlan, index: int, name: _VariantName) -> _VariantBinding:
    case = plan.case_bindings[index]
    scope = plan.plugin_scope.cases[index]
    if name == "baseline":
        scenarios, capture = plan.baseline_scenarios[index], plan.plugin_scope.baseline
        identities = case.baseline_input_sha256, case.baseline_scenario_set_id
    else:
        scenarios, capture = plan.candidate_scenarios[index], plan.plugin_scope.candidate
        identities = case.candidate_input_sha256, case.candidate_scenario_set_id
    return _VariantBinding(scenarios, scope, case, capture, *identities)


def _require_variant(
    plan: MatchedComparisonPlan, lane: MatchedLaneSpec, index: int, variant: _VariantName, item: MatchedVariantExecution
) -> None:
    if type(item) is not MatchedVariantExecution or type(item.inputs) is not SelectedCaseExecutionInput:
        raise ValueError("matched execution requires explicit private capabilities")
    definition = _revalidate_definition(item.definition)
    request = ProviderExecutionRequest.model_validate(_canonical_matched_input(item.request))
    binding = _variant_binding(plan, index, variant)
    _require_case_binding(definition, request, binding, lane)
    context = _require_plugin_context(item, binding)
    _require_variant_safety(definition, request, item.inputs, context)


def _require_case_binding(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    expected: _VariantBinding,
    lane: MatchedLaneSpec,
) -> None:
    if not _case_matches(definition, expected) or (request.provider, request.input_sha256) != (
        lane.generator,
        expected.input_digest,
    ):
        raise ValueError("matched execution case, candidate, assertions or generator changed")


def _case_matches(definition: SelectedCaseDefinition, expected: _VariantBinding) -> bool:
    scenario = definition.scenario_set
    scenario_binding = scenario.candidate, scenario.scenario_set_id, scenario.cases
    frozen = expected.scenarios.candidate, expected.scenario_set_id, expected.scenarios.cases
    if scenario_binding != frozen:
        return False
    assertions = definition.assertion_contract_sha256, definition.check_contract_sha256, definition.semantic_signal_ids
    case = expected.case
    return assertions == (case.assertion_contract_sha256, case.check_contract_sha256, case.semantic_signal_ids)


def _require_plugin_context(item: MatchedVariantExecution, expected: _VariantBinding) -> PluginExecutionContext:
    context = item.plugin_context
    if type(context) is not PluginExecutionContext or not _context_matches(context, expected):
        raise ValueError("matched execution requires its exact whole-plugin case context")
    return context


def _context_matches(context: PluginExecutionContext, expected: _VariantBinding) -> bool:
    routes = context.driver_skill_path, context.selected_skill_paths, context.reference_paths
    scope = expected.scope
    return context.validation == expected.capture and routes == (
        scope.driver_skill_path,
        scope.selected_skill_paths,
        scope.reference_paths,
    )


def _require_variant_safety(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    inputs: SelectedCaseExecutionInput,
    context: PluginExecutionContext,
) -> None:
    if not _request_matches_plugin_context(definition, request, inputs.payload, context):
        raise ValueError("matched execution request does not bind the complete plugin context")
    blocker = assess_pre_execution_safety(request, inputs.safety_evidence, package_root=definition._package_root)
    if blocker is not None:
        raise ValueError("matched execution requires current source-bound safety")
    _require_context_safety(context)


def _require_plugin_safety(item: MatchedVariantExecution) -> None:
    context = item.plugin_context
    if type(context) is not PluginExecutionContext:
        raise ContractError("matched_plugin_safety_evidence_required", "Whole-plugin safety evidence is required.")
    _require_context_safety(context)


def _require_context_safety(context: PluginExecutionContext) -> None:
    """Keep whole-plugin safety proof independent from the selected child's review."""
    from skills_sdk.evaluation.plugin_safety import assess_plugin_pre_execution_safety

    evidence = _parse_safety_evidence(context)
    blocker = assess_plugin_pre_execution_safety(context.root, evidence, policy=context.policy)
    if blocker is not None:
        raise ContractError("matched_plugin_safety_rejected", "Whole-plugin safety evidence failed current assessment.")


def _parse_safety_evidence(context: PluginExecutionContext) -> PluginPreExecutionSafetyEvidence:
    from skills_sdk.models.plugin_safety import PluginPreExecutionSafetyEvidence

    if context.safety_evidence is None:
        raise ContractError("matched_plugin_safety_evidence_required", "Whole-plugin safety evidence is required.")
    try:
        evidence = PluginPreExecutionSafetyEvidence.model_validate(context.safety_evidence)
        if evidence.validation != context.validation:
            raise ValueError("matched plugin safety must bind the complete frozen capture")
        return evidence
    except (AttributeError, TypeError, ValueError, RecursionError):
        raise ContractError("matched_plugin_safety_rejected", "Whole-plugin safety evidence is invalid.") from None


def preflight_matched_lane(
    plan: object, lane: str, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
) -> PackageSafetyBlocker | None:
    """Validate supplied commitments and the entire batch before host property access."""
    try:
        return _admit_matched_lane(plan, lane, calibrations, executions)
    except ContractError as error:
        return _admission_error(error)
    except (AttributeError, TypeError, ValueError):
        return PackageSafetyBlocker(
            code="invalid_matched_execution",
            message="Matched execution requires a complete source-bound calibrated batch.",
        )


def _admit_matched_lane(
    plan: object, lane: str, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
) -> PackageSafetyBlocker | None:
    parsed = MatchedComparisonPlan.model_validate(plan)
    specification = _require_calibrated_lane(parsed, lane, calibrations)
    budget = _budget_blocker(specification)
    if budget is not None:
        return budget
    for variant, receipt in zip(_VARIANT_NAMES, calibrations, strict=True):
        _require_calibration(parsed, specification, variant, receipt)
    _require_complete_batch(parsed, specification, executions)
    return None


def _require_calibrated_lane(
    plan: MatchedComparisonPlan, lane: str, calibrations: tuple[object, object]
) -> MatchedLaneSpec:
    selected = next((item for item in plan.lanes if item.lane == lane), None)
    if selected is None or not _calibration_pair(calibrations):
        raise ValueError("matched lane and both calibrations are required")
    return selected


def _calibration_pair(calibrations: tuple[object, object]) -> bool:
    return type(calibrations) is tuple and len(calibrations) == 2


def _budget_blocker(specification: MatchedLaneSpec) -> PackageSafetyBlocker | None:
    budget = specification.budget
    if budget.maximum_reported_cost is not None:
        return PackageSafetyBlocker(
            code="matched_cost_budget_unavailable",
            message="Matched adapters do not supply cost observations; requested cost limits cannot be enforced.",
        )
    required = specification.generator_parameters.trial_count * 20
    if min(budget.maximum_provider_invocations, budget.maximum_judge_invocations) < required:
        return PackageSafetyBlocker(
            code="matched_run_budget_insufficient",
            message="The declared callback budget cannot cover all frozen case trials.",
        )
    return None


def _require_complete_batch(
    plan: MatchedComparisonPlan, lane: MatchedLaneSpec, executions: tuple[MatchedCaseExecution, ...]
) -> None:
    if type(executions) is not tuple or len(executions) != 10:
        raise ValueError("matched execution must cover all ten active cases")
    adapter_ids: set[int] = set()
    for index, pair in enumerate(executions):
        if type(pair) is not MatchedCaseExecution:
            raise ValueError("matched execution requires paired capabilities")
        _require_variant(plan, lane, index, "baseline", pair.baseline)
        _require_variant(plan, lane, index, "candidate", pair.candidate)
        _require_trial_adapters(pair.baseline, lane.generator_parameters.trial_count, adapter_ids)
        _require_trial_adapters(pair.candidate, lane.generator_parameters.trial_count, adapter_ids)


def _admission_error(error: ContractError) -> PackageSafetyBlocker:
    if error.code in {"matched_plugin_safety_evidence_required", "matched_plugin_safety_rejected"}:
        return PackageSafetyBlocker(code=error.code, message="Matched execution requires current whole-plugin safety.")
    return PackageSafetyBlocker(code="invalid_matched_execution", message="Matched source input is invalid.")


def _require_trial_adapters(item: MatchedVariantExecution, trials: int, seen: set[int]) -> None:
    """Admit a bounded fresh-capability schedule without inspecting host properties."""
    additional = item.additional_trials
    if type(additional) is not tuple or len(additional) != trials - 1:
        raise ValueError("matched execution requires fresh capabilities for every declared trial")
    schedule = (MatchedTrialAdapters(item.provider, item.judge), *additional)
    for adapters in schedule:
        if type(adapters) is not MatchedTrialAdapters:
            raise ValueError("matched trial capabilities require the public adapter pair")
        _require_unique_adapter(adapters.provider, seen)
        _require_unique_adapter(adapters.judge, seen)


def _require_unique_adapter(adapter: object, seen: set[int]) -> None:
    identity = id(adapter)
    if identity in seen:
        raise ValueError("matched trials cannot reuse an adapter after cleanup")
    seen.add(identity)
