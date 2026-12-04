"""Observed matched-lane execution and ordered comparison evidence."""

from __future__ import annotations

from typing import ClassVar, Literal, TypedDict

from pydantic import Field, field_validator, model_validator

from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.matched_comparison import (
    MatchedComparisonPlan,
    MatchedPairAssessment,
    MatchedVariantJudgment,
    _matched_pair_values,
    _matched_weighted_score,
)
from skills_sdk.models.matched_execution_evidence import _require_selected_result as _require_selected_result
from skills_sdk.models.matched_execution_evidence import _validate_matched_execution
from skills_sdk.models.matched_ingress import _MatchedContractModel
from skills_sdk.models.matched_plugin_calibration import MatchedVariantCalibrationBundle
from skills_sdk.models.matched_policy import MatchedLaneSummary, build_matched_lane_summary
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import PackageSafetyBlocker


class MatchedExecutedPair(_MatchedContractModel):
    """One case/trial observed independently against both candidate variants."""

    case_id: str
    trial_index: int = Field(ge=0, strict=True)
    baseline: MatchedVariantJudgment
    candidate: MatchedVariantJudgment
    baseline_evaluation: EvaluationReceiptV2
    candidate_evaluation: EvaluationReceiptV2
    baseline_request: ProviderExecutionRequest
    candidate_request: ProviderExecutionRequest
    baseline_input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidate_input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class MatchedExecutionReceipt(_MatchedContractModel):
    """Observed callbacks are not authenticated provider or promotion evidence."""

    schema_version: Literal["matched-execution/v1"] = "matched-execution/v1"
    plan: MatchedComparisonPlan | None = None
    lane: Literal["local", "cloud"] | None = None
    status: Literal["completed", "blocked"]
    calibrations: tuple[MatchedVariantCalibrationBundle, ...] = Field(default=(), max_length=2)
    pairs: tuple[MatchedExecutedPair, ...] = Field(default=(), max_length=60)
    provider_invocation_count: int = Field(ge=0, le=128, strict=True)
    judge_invocation_count: int = Field(ge=0, le=128, strict=True)
    elapsed_seconds: float = Field(ge=0, strict=True, allow_inf_nan=False)
    blocker: PackageSafetyBlocker | None = None
    evidence_scope: Literal["observed_adapter_callbacks"] = "observed_adapter_callbacks"
    external_authenticity_verified: Literal[False] = False
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 3000000

    @field_validator("external_authenticity_verified", "promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        if value is not False:
            raise ValueError("matched execution cannot claim authenticity or authorise promotion")
        return value

    @model_validator(mode="after")
    def observations_match_declared_prefix(self) -> MatchedExecutionReceipt:
        _validate_matched_execution(self)
        return self

    @property
    def summary(self) -> MatchedLaneSummary | None:
        """Recompute descriptive selection only for a completed ten-case lane."""
        if self.status != "completed" or self.plan is None:
            return None
        observations = _lane_observations(self.pairs, self.plan)
        return build_matched_lane_summary(
            observations,
            policy=self.plan.selection_policy,
            minimum_normalized_delta=self.plan.rubric.minimum_normalized_delta,
        )

    @property
    def requires_regression(self) -> bool:
        """Failing candidate checks or within-model decline require feedback closure."""
        return any(
            pair.candidate_evaluation.status != "pass"
            or any(item.status != "pass" for item in pair.candidate_evaluation.case_results)
            or self._pair_regression_required(pair)
            for pair in self.pairs
        )

    def _pair_regression_required(self, pair: MatchedExecutedPair) -> bool:
        """Reuse bound scores without rebuilding the complete public assessment."""
        if self.plan is None or self.lane is None:
            raise ValueError("matched receipt has no bound comparison")
        left, right, _ = _matched_pair_values(self.plan, self.lane, pair.baseline, pair.candidate)
        return right < left

    def comparison(self, index: int) -> MatchedPairAssessment:
        """Recompute one retained within-model comparison, never a cross-model score."""
        if self.plan is None or self.lane is None:
            raise ValueError("matched receipt has no bound comparison")
        pair = self.pairs[index]
        left, right, decision = _matched_pair_values(self.plan, self.lane, pair.baseline, pair.candidate)
        scores = (left, right, decision)
        return _pair_comparison(self.plan, self.lane, pair, scores)


_CONFIDENCE_RANKS = {"low": 0, "medium": 1, "high": 2}


def _lane_observations(
    pairs: tuple[MatchedExecutedPair, ...],
    plan: MatchedComparisonPlan,
) -> tuple[tuple[str, tuple[float, ...], tuple[bool, ...]], ...]:
    return tuple(_case_observations(binding.case_id, pairs, plan) for binding in plan.case_bindings)


def _case_observations(
    case_id: str, pairs: tuple[MatchedExecutedPair, ...], plan: MatchedComparisonPlan
) -> tuple[str, tuple[float, ...], tuple[bool, ...]]:
    chosen = tuple(pair for pair in pairs if pair.case_id == case_id)
    deltas = tuple(_pair_delta(pair, plan) for pair in chosen)
    confidence = tuple(_confident_pair(pair, plan) for pair in chosen)
    return case_id, deltas, confidence


def _pair_delta(pair: MatchedExecutedPair, plan: MatchedComparisonPlan) -> float:
    return float(
        _matched_weighted_score(pair.candidate, plan.rubric) - _matched_weighted_score(pair.baseline, plan.rubric)
    )


def _confident_pair(pair: MatchedExecutedPair, plan: MatchedComparisonPlan) -> bool:
    lowest = min(_CONFIDENCE_RANKS[pair.baseline.confidence], _CONFIDENCE_RANKS[pair.candidate.confidence])
    return lowest >= _CONFIDENCE_RANKS[plan.rubric.minimum_confidence]


_PairScores = tuple[float, float, Literal["baseline", "candidate", "inconclusive"]]


def _pair_comparison(
    plan: MatchedComparisonPlan, lane: Literal["local", "cloud"], pair: MatchedExecutedPair, scores: _PairScores
) -> MatchedPairAssessment:
    return MatchedPairAssessment(
        plan=plan,
        lane=lane,
        status="assessed",
        baseline=pair.baseline,
        candidate=pair.candidate,
        **_score_evidence(scores),
    )


class _ScoreEvidence(TypedDict):
    baseline_score: float
    candidate_score: float
    normalized_delta: float
    decision: Literal["baseline", "candidate", "inconclusive"]
    regression_required: bool


def _score_evidence(scores: _PairScores) -> _ScoreEvidence:
    left, right, decision = scores
    return {
        "baseline_score": left,
        "candidate_score": right,
        "normalized_delta": right - left,
        "decision": decision,
        "regression_required": right < left,
    }
