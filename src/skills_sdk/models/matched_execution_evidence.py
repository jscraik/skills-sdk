"""Bind retained matched observations to the declared lane, cases and budgets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.matched_calibration import _dimension_digest, _dimension_score
from skills_sdk.models.matched_comparison import (
    MatchedComparisonPlan,
    MatchedLaneSpec,
    MatchedVariantJudgment,
    _matched_pair_values,
)
from skills_sdk.models.matched_plugin_calibration import _require_variant_calibration
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import _public_text_is_redaction_safe

if TYPE_CHECKING:
    from skills_sdk.models.matched_execution import MatchedExecutedPair, MatchedExecutionReceipt


def matched_trial_identity(
    plan_sha256: str, lane: str, case_id: str, variant: str, trial_index: int
) -> tuple[str, str]:
    """Namespace request and idempotency identities without changing input bytes."""
    digest = canonical_json_sha256(
        {
            "schema_version": "matched-trial-identity/v1",
            "plan_sha256": plan_sha256,
            "lane": lane,
            "case_id": case_id,
            "variant": variant,
            "trial_index": trial_index,
        }
    )
    return f"matched-trial-{digest}", digest


def _require_selected_result(judgment: MatchedVariantJudgment, evaluation: EvaluationReceiptV2) -> None:
    """Retained results must describe the selected-case expected-signal route."""
    result = evaluation.case_results[0]
    if not _matches_judge_runner(evaluation, judgment):
        raise ValueError("matched result requires its actual judge runner and expected-signal oracle")
    public_values = (*result.evidence_refs, *result.missing_signals, *result.forbidden_commands_observed)
    if not all(map(_normalized_public_text, public_values)):
        raise ValueError("matched result evidence must be normalized and public")


def _matches_judge_runner(evaluation: EvaluationReceiptV2, judgment: MatchedVariantJudgment) -> bool:
    result, judge = evaluation.case_results[0], judgment.evidence.judge
    return (
        result.runner_id == judge.adapter_id
        and result.runner_version_or_digest == judge.adapter_version_or_digest
        and result.expected_output_sha256 is None
        and not result.output_digest_mismatch
    )


def _normalized_public_text(value: str) -> bool:
    return value == value.strip() and _public_text_is_redaction_safe(value)


def _validate_matched_execution(receipt: MatchedExecutionReceipt) -> None:
    _require_invocation_prefix(receipt)
    expected_count = _validate_bound_batch(receipt)
    if receipt.status == "blocked":
        _require_blocked_evidence(receipt, expected_count)
    elif receipt.blocker is not None or len(receipt.calibrations) != 2:
        raise ValueError("completed matched execution requires both calibrations and no blocker")


def _require_invocation_prefix(receipt: MatchedExecutionReceipt) -> None:
    minimum = 2 * len(receipt.pairs)
    if not minimum <= receipt.judge_invocation_count <= receipt.provider_invocation_count:
        raise ValueError("matched observations require actual provider then judge coverage")
    if receipt.provider_invocation_count > minimum + 2:
        raise ValueError("first-stop matched execution can retain at most one unfinished pair")
    if receipt.provider_invocation_count == minimum + 2 and receipt.judge_invocation_count < minimum + 1:
        raise ValueError("candidate provider requires the preceding baseline judge invocation")


def _validate_bound_batch(receipt: MatchedExecutionReceipt) -> int:
    plan, lane = receipt.plan, receipt.lane
    if plan is None or lane is None:
        _require_unbound_blocker(receipt)
        return 0
    specification = _selected_specification(plan, lane)
    _require_budget_evidence(receipt, specification)
    _require_calibration_evidence(receipt, plan, specification)
    expected = _declared_pairs(plan, specification)
    scope = _MatchedBatchBinding(plan, lane, plan.digest)
    _require_ordered_pairs(receipt, scope, expected)
    return len(expected)


def _selected_specification(plan: MatchedComparisonPlan, lane: str) -> MatchedLaneSpec:
    return next(item for item in plan.lanes if item.lane == lane)


def _require_unbound_blocker(receipt: MatchedExecutionReceipt) -> None:
    if receipt.status != "blocked" or _has_retained_execution(receipt):
        raise ValueError("unbound matched receipt requires a pre-execution blocker")


def _has_retained_execution(receipt: MatchedExecutionReceipt) -> bool:
    return bool(receipt.pairs or receipt.calibrations or receipt.provider_invocation_count)


def _require_calibration_evidence(
    receipt: MatchedExecutionReceipt, plan: MatchedComparisonPlan, specification: MatchedLaneSpec
) -> None:
    if receipt.calibrations:
        if len(receipt.calibrations) != 2:
            raise ValueError("matched receipt requires both frozen calibrations")
        for variant, calibration in zip(("baseline", "candidate"), receipt.calibrations, strict=True):
            _require_variant_calibration(plan, specification, variant, calibration)
    elif receipt.provider_invocation_count:
        raise ValueError("matched invocations require retained calibration evidence")


def _declared_pairs(plan: MatchedComparisonPlan, specification: MatchedLaneSpec) -> list[tuple[str, int]]:
    return [
        (binding.case_id, trial)
        for binding in plan.case_bindings
        for trial in range(specification.generator_parameters.trial_count)
    ]


@dataclass(frozen=True, slots=True)
class _MatchedBatchBinding:
    plan: MatchedComparisonPlan
    lane: Literal["local", "cloud"]
    digest: str


def _require_ordered_pairs(
    receipt: MatchedExecutionReceipt, scope: _MatchedBatchBinding, expected: list[tuple[str, int]]
) -> None:
    if len(receipt.pairs) > len(expected) or receipt.provider_invocation_count > 2 * len(expected):
        raise ValueError("matched execution cannot exceed its declared coverage")
    for pair, label in zip(receipt.pairs, expected[: len(receipt.pairs)], strict=True):
        _require_bound_pair(pair, label, scope)
    if receipt.status == "completed":
        _require_complete_batch(receipt, len(expected))


def _require_complete_batch(receipt: MatchedExecutionReceipt, expected: int) -> None:
    if len(receipt.pairs) != expected or receipt.judge_invocation_count != 2 * expected:
        raise ValueError("completed matched lane requires all declared pairs and invocations")


def _require_bound_pair(pair: MatchedExecutedPair, expected: tuple[str, int], scope: _MatchedBatchBinding) -> None:
    if (pair.case_id, pair.trial_index) != expected:
        raise ValueError("matched execution must retain its ordered case/trial prefix")
    _require_pair_input_digests(pair, scope.plan)
    _matched_pair_values(scope.plan, scope.lane, pair.baseline, pair.candidate)
    _require_trial_requests(pair, scope.digest, scope.lane)
    _require_bound_evaluation(scope.plan, pair.case_id, pair.baseline, pair.baseline_evaluation)
    _require_bound_evaluation(scope.plan, pair.case_id, pair.candidate, pair.candidate_evaluation)


def _require_pair_input_digests(pair: MatchedExecutedPair, plan: MatchedComparisonPlan) -> None:
    binding = next(item for item in plan.case_bindings if item.case_id == pair.case_id)
    if (
        pair.baseline_input_sha256 != binding.baseline_input_sha256
        or pair.candidate_input_sha256 != binding.candidate_input_sha256
    ):
        raise ValueError("matched observations require the frozen variant input digests")


def _require_bound_evaluation(
    plan: MatchedComparisonPlan,
    case_id: str,
    judgment: MatchedVariantJudgment,
    evaluation: EvaluationReceiptV2,
) -> None:
    if not _valid_evaluation_for_variant(evaluation, judgment, case_id):
        raise ValueError("matched pair requires the bound selected-case evaluation receipt")
    if judgment.evidence.case_id != case_id:
        raise ValueError("matched pair must retain judgments for its declared case")
    _require_selected_result(judgment, evaluation)
    _require_rubric_binding(plan, judgment)


def _valid_evaluation_for_variant(
    evaluation: EvaluationReceiptV2, judgment: MatchedVariantJudgment, case_id: str
) -> bool:
    return (
        evaluation.status != "blocked"
        and _matches_evaluation_identity(evaluation, judgment)
        and _matches_scorer(evaluation)
        and _matches_case_result(evaluation, judgment, case_id)
    )


def _matches_evaluation_identity(evaluation: EvaluationReceiptV2, judgment: MatchedVariantJudgment) -> bool:
    evidence = judgment.evidence
    return (
        evaluation.candidate == evidence.candidate
        and evaluation.provider == evidence.provider
        and evaluation.scenario_set_id == evidence.scenario_set_id
    )


def _matches_scorer(evaluation: EvaluationReceiptV2) -> bool:
    scorer = evaluation.scorer
    return (
        scorer.pass_threshold == 1.0
        and scorer.scorer_id == "selected-case-deterministic-v1"
        and scorer.version_or_digest == "selected-case-v1"
        and _valid_scorer_calibration(evaluation)
    )


def _valid_scorer_calibration(evaluation: EvaluationReceiptV2) -> bool:
    scorer = evaluation.scorer
    return (
        scorer.deterministic_checks_first
        and not scorer.calibration_required
        and not scorer.calibration_probe_ids
        and not evaluation.completed_calibration_probe_ids
    )


def _matches_case_result(evaluation: EvaluationReceiptV2, judgment: MatchedVariantJudgment, case_id: str) -> bool:
    if len(evaluation.case_results) != 1:
        return False
    result = evaluation.case_results[0]
    return result.case_id == case_id and result.observation_sha256 == judgment.evidence.output_sha256


def _require_rubric_binding(plan: MatchedComparisonPlan, judgment: MatchedVariantJudgment) -> None:
    _dimension_score(plan.rubric, judgment)
    result_digest = judgment.evidence.judge_result_sha256
    if result_digest != _dimension_digest(plan.rubric, judgment):
        raise ValueError("matched execution requires complete rubric-bound judgments")
    refs = tuple(ref for ref in judgment.evidence.evidence_refs if ref.startswith("judge-results/"))
    if refs != (f"judge-results/{result_digest}",):
        raise ValueError("matched execution requires its bound dimensional result reference")


_InputVariant = tuple[str, ProviderExecutionRequest, MatchedVariantJudgment, str]


def _require_trial_requests(pair: MatchedExecutedPair, plan_digest: str, lane: str) -> None:
    """Bind the actual request retained for each independent case/variant/trial."""
    variants = (
        ("baseline", pair.baseline_request, pair.baseline, pair.baseline_input_sha256),
        ("candidate", pair.candidate_request, pair.candidate, pair.candidate_input_sha256),
    )
    for variant in variants:
        _require_variant_request(pair, plan_digest, lane, variant)


def _require_variant_request(pair: MatchedExecutedPair, plan_digest: str, lane: str, variant: _InputVariant) -> None:
    name, request, judgment, input_sha256 = variant
    request_id, idempotency = matched_trial_identity(plan_digest, lane, pair.case_id, name, pair.trial_index)
    if not _request_is_bound(request, request_id, idempotency):
        raise ValueError("matched trial requires its unique bound observed request")
    if not _request_matches_judgment(request, judgment, pair.case_id, input_sha256):
        raise ValueError("matched trial requires its unique bound observed request")


def _request_is_bound(request: ProviderExecutionRequest, request_id: str, idempotency: str) -> bool:
    return (
        request.status == "prepared"
        and request.declared_capability == "response_generation"
        and request.request_id == request_id
        and request.idempotency_key_sha256 == idempotency
    )


def _request_matches_judgment(
    request: ProviderExecutionRequest, judgment: MatchedVariantJudgment, case_id: str, input_sha256: str
) -> bool:
    evidence = judgment.evidence
    return (
        request.candidate == evidence.candidate
        and request.provider == evidence.provider
        and request.scenario_set_id == evidence.scenario_set_id
        and _request_matches_input(request, case_id, input_sha256)
    )


def _request_matches_input(request: ProviderExecutionRequest, case_id: str, input_sha256: str) -> bool:
    return request.case_id == case_id and request.input_sha256 == input_sha256


_INPUT_BLOCKERS = {
    "invalid_matched_execution",
    "matched_cost_budget_unavailable",
    "matched_run_budget_insufficient",
    "matched_plugin_safety_evidence_required",
    "matched_plugin_safety_rejected",
}
_EXECUTION_BLOCKERS = {
    "matched_execution_incomplete",
    "matched_plugin_source_changed",
    "matched_plugin_safety_changed",
    "matched_time_budget_exhausted",
    "matched_provider_budget_exhausted",
    "matched_judge_budget_exhausted",
}


def _require_blocked_evidence(receipt: MatchedExecutionReceipt, expected: int) -> None:
    if receipt.blocker is None:
        raise ValueError("blocked matched execution requires a typed blocker")
    code = receipt.blocker.code
    if code in _INPUT_BLOCKERS:
        _require_pre_execution_stop(receipt)
    elif code in _EXECUTION_BLOCKERS:
        _require_unfinished_bound_batch(receipt, expected)
    else:
        raise ValueError("matched blocker must describe its retained evidence")


def _require_pre_execution_stop(receipt: MatchedExecutionReceipt) -> None:
    if _has_retained_execution(receipt):
        raise ValueError("input blocker cannot retain completed matched observations")
    if receipt.elapsed_seconds != 0.0:
        raise ValueError("input blocker cannot claim callback elapsed time")


def _require_unfinished_bound_batch(receipt: MatchedExecutionReceipt, expected: int) -> None:
    if receipt.plan is None or receipt.lane is None or len(receipt.calibrations) != 2 or len(receipt.pairs) == expected:
        raise ValueError("execution blocker requires an unfinished bound batch")


def _require_budget_evidence(receipt: MatchedExecutionReceipt, specification: MatchedLaneSpec) -> None:
    code = receipt.blocker.code if receipt.blocker is not None else None
    _require_callback_budget(receipt, specification)
    _require_cost_budget(specification, code)
    _require_run_budget(specification, code)
    _require_time_budget(receipt, specification, code)
    _require_exhausted_budget(receipt, specification, code)


def _require_callback_budget(receipt: MatchedExecutionReceipt, specification: MatchedLaneSpec) -> None:
    budget = specification.budget
    if (
        receipt.provider_invocation_count > budget.maximum_provider_invocations
        or receipt.judge_invocation_count > budget.maximum_judge_invocations
    ):
        raise ValueError("matched observations cannot exceed their callback budgets")


def _require_cost_budget(specification: MatchedLaneSpec, code: str | None) -> None:
    cost_bound = specification.budget.maximum_reported_cost
    if code == "matched_cost_budget_unavailable" and cost_bound is None:
        raise ValueError("cost-budget blocker requires an actual requested cost bound")
    if cost_bound is not None and code not in {"matched_cost_budget_unavailable", "invalid_matched_execution"}:
        raise ValueError("unsupported cost budgets cannot admit callbacks")


def _require_run_budget(specification: MatchedLaneSpec, code: str | None) -> None:
    budget = specification.budget
    required = specification.generator_parameters.trial_count * 20
    if (
        code == "matched_run_budget_insufficient"
        and min(budget.maximum_provider_invocations, budget.maximum_judge_invocations) >= required
    ):
        raise ValueError("run-budget blocker requires inadequate declared coverage")


def _require_time_budget(receipt: MatchedExecutionReceipt, specification: MatchedLaneSpec, code: str | None) -> None:
    limit = specification.budget.maximum_elapsed_seconds
    if code == "matched_time_budget_exhausted" and receipt.elapsed_seconds < limit:
        raise ValueError("time-budget blocker requires the elapsed admission deadline")
    if receipt.status == "completed" and receipt.elapsed_seconds >= limit:
        raise ValueError("completed execution cannot exceed its elapsed admission budget")


def _require_exhausted_budget(
    receipt: MatchedExecutionReceipt, specification: MatchedLaneSpec, code: str | None
) -> None:
    budget = specification.budget
    if (
        code == "matched_provider_budget_exhausted"
        and receipt.provider_invocation_count != budget.maximum_provider_invocations
    ):
        raise ValueError("provider-budget blocker requires exhausted callback allowance")
    if code == "matched_judge_budget_exhausted" and receipt.judge_invocation_count != budget.maximum_judge_invocations:
        raise ValueError("judge-budget blocker requires exhausted callback allowance")
