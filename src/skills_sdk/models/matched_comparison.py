"""Matched comparison inputs and supplied judgment assessment contracts."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, ClassVar, Literal, TypedDict

from pydantic import Field, field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.evaluation import ScorerProfile
from skills_sdk.models.evaluation_v2 import ScenarioSetV2
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _literal_field, _model_field
from skills_sdk.models.matched_ingress import _MatchedContractModel
from skills_sdk.models.matched_plugin_scope import MatchedPluginCaseScope, MatchedPluginScope
from skills_sdk.models.matched_policy import MatchedRunBudget, MatchedSelectionPolicy
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.safety import PackageSafetyBlocker, _public_text_is_redaction_safe
from skills_sdk.models.scorer_quality import ScorerJudgeParameters, _JudgeParameters
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence

_ComparisonVersions = Literal["matched-comparison-plan/v1", "native-matched-comparison-plan/v1"]
_ComparisonV1 = Annotated[_ComparisonVersions, _literal_field("matched-comparison-plan/v1")]
_PairVersions = Literal["matched-pair-assessment/v1", "native-matched-pair-assessment/v1"]
_PairV1 = Annotated[_PairVersions, _literal_field("matched-pair-assessment/v1")]


class _MatchedPublicModel(_MatchedContractModel):
    @field_validator("*", mode="before")
    @classmethod
    def public_strings_are_normalized(cls, value: object) -> object:
        if isinstance(value, str) and (value != value.strip() or not _public_text_is_redaction_safe(value)):
            raise ValueError("matched public text must be normalized and redacted")
        return value


class MatchedRubricDimension(_MatchedPublicModel):
    """One hidden scoring criterion with a frozen positive weight."""

    dimension_id: NonEmptyText
    criterion: NonEmptyText
    weight: float = Field(gt=0, le=1, strict=True, allow_inf_nan=False)


class MatchedComparisonRubric(_MatchedPublicModel):
    """Versioned dimensions and winner policy, stable across both model lanes."""

    rubric_id: NonEmptyText
    version_or_digest: NonEmptyText
    dimensions: tuple[MatchedRubricDimension, ...] = Field(min_length=1, max_length=16)
    minimum_normalized_delta: float = Field(gt=0, le=1, strict=True, allow_inf_nan=False)
    minimum_confidence: Literal["medium", "high"] = "medium"

    @model_validator(mode="after")
    def dimensions_are_normalized(self) -> MatchedComparisonRubric:
        ids = tuple(item.dimension_id for item in self.dimensions)
        if len(ids) != len(set(ids)) or sum(Decimal(str(item.weight)) for item in self.dimensions) != Decimal(1):
            raise ValueError("matched rubric requires unique dimensions with weights totaling one")
        return self


class MatchedCaseBinding(_MatchedPublicModel):
    """Bind the same hidden assertions to each visible case in both variants."""

    case_id: NonEmptyText
    baseline_scenario_set_id: NonEmptyText
    candidate_scenario_set_id: NonEmptyText
    assertion_contract_sha256: Sha256
    check_contract_sha256: Sha256
    baseline_input_sha256: Sha256
    candidate_input_sha256: Sha256
    semantic_signal_ids: tuple[NonEmptyText, ...]

    @field_validator("semantic_signal_ids")
    @classmethod
    def semantic_ids_are_public(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)) or any(
            value != value.strip() or not _public_text_is_redaction_safe(value) for value in values
        ):
            raise ValueError("matched semantic signal IDs must be unique and public")
        return values


class MatchedLaneSpec(_MatchedContractModel):
    """Actual model identities/settings, not a discovered host profile name."""

    lane: Literal["local", "cloud"]
    generator: ProviderIdentityV2
    generator_mode: Literal["complete", "stream"]
    generator_parameters: ScorerJudgeParameters
    judge: ProviderIdentityV2
    judge_parameters: Annotated[_JudgeParameters, _model_field(ScorerJudgeParameters)]
    baseline_calibration_sha256: Sha256
    candidate_calibration_sha256: Sha256
    budget: MatchedRunBudget

    @model_validator(mode="after")
    def settings_bind_models(self) -> MatchedLaneSpec:
        if (
            self.generator_parameters.model != self.generator.model_id
            or self.judge_parameters.model != self.judge.model_id
        ):
            raise ValueError("matched settings must bind their actual models")
        if self.generator_parameters.trial_count != self.judge_parameters.trial_count:
            raise ValueError("matched generator and judge trial coverage must agree")
        return self


class MatchedComparisonPlan(_MatchedContractModel):
    """Freeze two variants, ten cases, calibrated lanes and one hidden rubric."""

    schema_version: _ComparisonV1 = "matched-comparison-plan/v1"
    plugin_scope: MatchedPluginScope
    baseline_scenarios: tuple[ScenarioSetV2, ...] = Field(min_length=10, max_length=10)
    candidate_scenarios: tuple[ScenarioSetV2, ...] = Field(min_length=10, max_length=10)
    case_bindings: tuple[MatchedCaseBinding, ...] = Field(min_length=10, max_length=10)
    rubric: MatchedComparisonRubric
    lanes: tuple[MatchedLaneSpec, ...] = Field(min_length=2, max_length=2)
    selection_policy: MatchedSelectionPolicy

    _ingress_work_limit: ClassVar[int] = 1048576

    @property
    def baseline(self) -> PackageCandidateIdentity:
        """Expose the complete baseline plugin identity, never a child alias."""
        assert self.plugin_scope.baseline.candidate is not None
        return self.plugin_scope.baseline.candidate

    @property
    def candidate(self) -> PackageCandidateIdentity:
        """Expose the complete candidate plugin identity, including every captured file."""
        assert self.plugin_scope.candidate.candidate is not None
        return self.plugin_scope.candidate.candidate

    @model_validator(mode="after")
    def variants_are_matched(self) -> MatchedComparisonPlan:
        cases = zip(
            self.plugin_scope.cases, self.case_bindings, self.baseline_scenarios, self.candidate_scenarios, strict=True
        )
        for scope, binding, left, right in cases:
            _require_paired_scenarios(scope, binding, left, right)
        self._require_managed_lane_coverage()
        return self

    def _require_managed_lane_coverage(self) -> None:
        if not self._has_regression_case():
            raise ValueError("managed matched coverage requires a regression case")
        if tuple(item.lane for item in self.lanes) != ("local", "cloud"):
            raise ValueError("matched lanes must declare local before cloud")
        self._require_trial_budget()

    def _has_regression_case(self) -> bool:
        return any(item.cases[0].category == "regression" for item in self.baseline_scenarios)

    def _require_trial_budget(self) -> None:
        minimum = self.selection_policy.minimum_trials_per_case
        trial_counts = tuple(item.generator_parameters.trial_count for item in self.lanes)
        if min(trial_counts) < minimum:
            raise ValueError("matched lane trials cannot satisfy the frozen selection policy")
        if sum(trial_counts) * 20 > 128:
            raise ValueError("matched comparison exceeds its execution budget")

    @property
    def digest(self) -> str:
        """Include every frozen case, model, setting and rubric in experiment identity."""
        return canonical_json_sha256(self.model_dump(mode="json"))


def _require_paired_scenarios(
    scope: MatchedPluginCaseScope, binding: MatchedCaseBinding, left: ScenarioSetV2, right: ScenarioSetV2
) -> None:
    if not _same_singleton_case(left, right):
        raise ValueError("matched variants require identical singleton child scenarios")
    case = left.cases[0]
    if not _same_case_identifier(scope.case_id, case.case_id, binding.case_id):
        raise ValueError("matched scope, scenarios and hidden bindings must follow the same active order")
    _require_scenario_identity(left, scope.baseline_scorer, binding.baseline_scenario_set_id)
    _require_scenario_identity(right, scope.candidate_scorer, binding.candidate_scenario_set_id)
    if not set(binding.semantic_signal_ids) <= set(case.expected_signals):
        raise ValueError("matched semantic signals must belong to their frozen scenario")


def _same_singleton_case(left: ScenarioSetV2, right: ScenarioSetV2) -> bool:
    return len(left.cases) == 1 and len(right.cases) == 1 and left.cases == right.cases


def _same_case_identifier(scope: str, scenario: str, binding: str) -> bool:
    return scope == binding and scenario == binding


def _require_scenario_identity(scenarios: ScenarioSetV2, scorer: ScorerProfile, identifier: str) -> None:
    if scenarios.candidate != scorer.candidate or scenarios.scenario_set_id != identifier or scenarios.release:
        raise ValueError("matched singleton scenario must bind its selected child and case identity")
    public = (scorer.scorer_id, scorer.version_or_digest, scenarios.scenario_set_id)
    _require_public_identifiers(public)


def _require_public_identifiers(identifiers: tuple[str, ...]) -> None:
    if any(value != value.strip() or not _public_text_is_redaction_safe(value) for value in identifiers):
        raise ValueError("matched child and scorer identifiers must be public")


class MatchedDimensionJudgment(_MatchedPublicModel):
    """One supplied numeric dimension with a public rationale and evidence."""

    dimension_id: NonEmptyText
    score: float = Field(ge=0, le=5, strict=True, allow_inf_nan=False)
    rationale: NonEmptyText
    evidence_refs: tuple[PortablePath, ...] = Field(min_length=1)

    @field_validator("rationale")
    @classmethod
    def rationale_is_public(cls, value: str) -> str:
        if not _public_text_is_redaction_safe(value):
            raise ValueError("matched rationale must not retain private data")
        return value

    @field_validator("evidence_refs")
    @classmethod
    def references_are_public(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("matched evidence references must be unique")
        for value in values:
            require_portable_relative_path(value)
            if not _public_text_is_redaction_safe(value):
                raise ValueError("matched evidence references must not retain private data")
        return values


class MatchedVariantJudgment(_MatchedContractModel):
    """Digest-bound evidence supplied for one variant, never invocation proof."""

    evidence: SelectedCaseJudgeEvidence
    dimensions: tuple[MatchedDimensionJudgment, ...] = Field(min_length=1, max_length=16)
    confidence: Literal["low", "medium", "high"]


class MatchedPairAssessment(_MatchedContractModel):
    """Recomputed comparison of supplied judgments; no executed-lane claim."""

    schema_version: _PairV1 = "matched-pair-assessment/v1"
    plan: MatchedComparisonPlan | None = None
    lane: Literal["local", "cloud"] | None
    status: Literal["assessed", "blocked"]
    baseline: MatchedVariantJudgment | None = None
    candidate: MatchedVariantJudgment | None = None
    baseline_score: float | None = Field(default=None, ge=0, le=1, strict=True, allow_inf_nan=False)
    candidate_score: float | None = Field(default=None, ge=0, le=1, strict=True, allow_inf_nan=False)
    normalized_delta: float | None = Field(default=None, ge=-1, le=1, strict=True, allow_inf_nan=False)
    decision: Literal["baseline", "candidate", "inconclusive"] | None = None
    regression_required: bool = Field(default=False, strict=True)
    blocker: PackageSafetyBlocker | None = None
    execution_performed: Literal[False] = False
    promotion_authorized: Literal[False] = False

    @field_validator("execution_performed", "promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        if value is not False:
            raise ValueError("supplied matched assessments cannot claim execution or promotion")
        return value

    @model_validator(mode="after")
    def assessment_matches_evidence(self) -> MatchedPairAssessment:
        if self.status == "blocked":
            self._require_assessment_blocker()
        else:
            self._require_assessed_evidence()
        return self

    def _require_assessment_blocker(self) -> None:
        if self.blocker is None or self.blocker.code != "invalid_matched_judgments":
            raise ValueError("blocked matched assessment requires its input blocker")
        if self._retains_completed_decision() or self.regression_required:
            raise ValueError("blocked matched assessment cannot retain completed decisions")

    def _retains_completed_decision(self) -> bool:
        values = (
            self.baseline,
            self.candidate,
            self.baseline_score,
            self.candidate_score,
            self.normalized_delta,
            self.decision,
        )
        return any(value is not None for value in values)

    def _require_assessed_evidence(self) -> None:
        plan, baseline, candidate = self._assessed_judgments()
        if self.lane is None:
            raise ValueError("assessed matched evidence requires a declared lane")
        values = _matched_pair_values(plan, self.lane, baseline, candidate)
        if self._retained_values() != _expected_assessment(values):
            raise ValueError("matched decision must equal its complete dimensional evidence")

    def _assessed_judgments(self) -> tuple[MatchedComparisonPlan, MatchedVariantJudgment, MatchedVariantJudgment]:
        plan, baseline, candidate = self.plan, self.baseline, self.candidate
        if plan is None or baseline is None or candidate is None or self.blocker is not None:
            raise ValueError("matched assessment requires both judgments and a plan")
        return plan, baseline, candidate

    def _retained_values(self) -> tuple[object, ...]:
        return self.baseline_score, self.candidate_score, self.normalized_delta, self.decision, self.regression_required


_MatchDecision = Literal["baseline", "candidate", "inconclusive"]
_MatchedScores = tuple[float, float, _MatchDecision]


def _expected_assessment(values: _MatchedScores) -> tuple[object, ...]:
    baseline, candidate, decision = values
    return baseline, candidate, candidate - baseline, decision, candidate < baseline


def _matched_weighted_score(judgment: MatchedVariantJudgment, rubric: MatchedComparisonRubric) -> Decimal:
    return sum(
        Decimal(str(row.score)) * Decimal(str(dimension.weight))
        for row, dimension in zip(judgment.dimensions, rubric.dimensions, strict=True)
    ) / Decimal(5)


def _matched_pair_values(
    plan: MatchedComparisonPlan,
    lane: Literal["local", "cloud"],
    baseline: MatchedVariantJudgment,
    candidate: MatchedVariantJudgment,
) -> _MatchedScores:
    """Bind supplied judgments and recompute within-model scores and tie policy."""
    specification = _comparison_lane(plan, lane)
    binding = _comparison_case(plan, baseline, candidate)
    scope = next(item for item in plan.plugin_scope.cases if item.case_id == binding.case_id)
    paired = _JudgmentBinding(specification, binding, plan.rubric)
    left, right = _variant_scores(paired, scope, baseline, candidate)
    decision = _pair_decision(plan.rubric, baseline.confidence, candidate.confidence, (left, right))
    return float(left), float(right), decision


def _comparison_lane(plan: MatchedComparisonPlan, lane: str) -> MatchedLaneSpec:
    specification = next((item for item in plan.lanes if item.lane == lane), None)
    if specification is None:
        raise ValueError("matched judgments require a declared lane")
    return specification


def _comparison_case(
    plan: MatchedComparisonPlan, baseline: MatchedVariantJudgment, candidate: MatchedVariantJudgment
) -> MatchedCaseBinding:
    case_id = baseline.evidence.case_id
    binding = next((item for item in plan.case_bindings if item.case_id == case_id), None)
    if binding is None or candidate.evidence.case_id != case_id:
        raise ValueError("matched judgments must cover one declared identical case")
    return binding


@dataclass(frozen=True, slots=True)
class _JudgmentBinding:
    lane: MatchedLaneSpec
    case: MatchedCaseBinding
    rubric: MatchedComparisonRubric


def _variant_scores(
    binding: _JudgmentBinding,
    scope: MatchedPluginCaseScope,
    baseline: MatchedVariantJudgment,
    candidate: MatchedVariantJudgment,
) -> tuple[Decimal, Decimal]:
    left = _bound_variant_score(
        binding, scope.baseline_scorer.candidate, binding.case.baseline_scenario_set_id, baseline
    )
    right = _bound_variant_score(
        binding, scope.candidate_scorer.candidate, binding.case.candidate_scenario_set_id, candidate
    )
    return left, right


def _bound_variant_score(
    binding: _JudgmentBinding,
    identity: PackageCandidateIdentity,
    scenario_set_id: str,
    judgment: MatchedVariantJudgment,
) -> Decimal:
    evidence = judgment.evidence
    if not set(evidence.satisfied_assertion_ids) <= set(binding.case.semantic_signal_ids):
        raise ValueError("matched judgment contains undeclared semantic assertions")
    if not _matches_judgment_identity(binding, identity, scenario_set_id, evidence):
        raise ValueError("matched judgment identity or hidden criteria drifted")
    _require_judgment_dimensions(binding.rubric, judgment)
    return _matched_weighted_score(judgment, binding.rubric)


def _matches_judgment_identity(
    binding: _JudgmentBinding,
    candidate: PackageCandidateIdentity,
    scenario_set_id: str,
    evidence: SelectedCaseJudgeEvidence,
) -> bool:
    if evidence.candidate != candidate or evidence.scenario_set_id != scenario_set_id:
        return False
    return _matches_judgment_lane(binding, evidence)


def _matches_judgment_lane(binding: _JudgmentBinding, evidence: SelectedCaseJudgeEvidence) -> bool:
    return (
        evidence.provider == binding.lane.generator
        and evidence.judge == binding.lane.judge
        and evidence.assertion_contract_sha256 == binding.case.assertion_contract_sha256
    )


def _require_judgment_dimensions(rubric: MatchedComparisonRubric, judgment: MatchedVariantJudgment) -> None:
    expected = tuple(item.dimension_id for item in rubric.dimensions)
    actual = tuple(item.dimension_id for item in judgment.dimensions)
    if actual != expected:
        raise ValueError("matched judgments require each frozen dimension exactly once")
    if not _references_are_retained(judgment):
        raise ValueError("matched dimensions must reference retained judge evidence")


def _references_are_retained(judgment: MatchedVariantJudgment) -> bool:
    return all(set(row.evidence_refs).issubset(judgment.evidence.evidence_refs) for row in judgment.dimensions)


_RANKS = {"low": 0, "medium": 1, "high": 2}


def _pair_decision(
    rubric: MatchedComparisonRubric, baseline: str, candidate: str, scores: tuple[Decimal, Decimal]
) -> _MatchDecision:
    if min(_RANKS[baseline], _RANKS[candidate]) < _RANKS[rubric.minimum_confidence]:
        return "inconclusive"
    delta = scores[1] - scores[0]
    if abs(delta) < Decimal(str(rubric.minimum_normalized_delta)) or delta == 0:
        return "inconclusive"
    return "candidate" if delta > 0 else "baseline"


class _PairEvidence(TypedDict):
    baseline: MatchedVariantJudgment
    candidate: MatchedVariantJudgment
    baseline_score: float
    candidate_score: float
    normalized_delta: float
    decision: _MatchDecision
    regression_required: bool


def _assessed_pair_evidence(
    plan: MatchedComparisonPlan, lane: Literal["local", "cloud"], judgments: tuple[object, object]
) -> _PairEvidence:
    left = MatchedVariantJudgment.model_validate(judgments[0])
    right = MatchedVariantJudgment.model_validate(judgments[1])
    left_score, right_score, decision = _matched_pair_values(plan, lane, left, right)
    return _PairEvidence(
        baseline=left,
        candidate=right,
        baseline_score=left_score,
        candidate_score=right_score,
        normalized_delta=right_score - left_score,
        decision=decision,
        regression_required=right_score < left_score,
    )


def _require_comparison_lane(lane: Literal["local", "cloud"]) -> Literal["local", "cloud"]:
    if lane not in ("local", "cloud"):
        raise ValueError("matched comparison requires a declared lane")
    return lane


def assess_matched_pair(
    plan: object, lane: Literal["local", "cloud"], baseline: object, candidate: object
) -> MatchedPairAssessment:
    """Recompute matched lift from supplied evidence."""
    parsed, selected_lane = None, None
    try:
        selected_lane = _require_comparison_lane(lane)
        parsed = MatchedComparisonPlan.model_validate(plan)
        evidence = _assessed_pair_evidence(parsed, selected_lane, (baseline, candidate))
        return MatchedPairAssessment(plan=parsed, lane=selected_lane, status="assessed", **evidence)
    except (TypeError, ValueError):
        return _blocked_pair_assessment(parsed, selected_lane)


def _blocked_pair_assessment(
    plan: MatchedComparisonPlan | None, lane: Literal["local", "cloud"] | None
) -> MatchedPairAssessment:
    return MatchedPairAssessment(
        plan=plan,
        lane=lane,
        status="blocked",
        blocker=PackageSafetyBlocker(
            code="invalid_matched_judgments",
            message="Matched comparison requires complete bound dimensional evidence.",
        ),
    )
