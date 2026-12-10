"""Observed calibration with retained, rubric-bound dimensional judgments."""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal, cast

from pydantic import Field, field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.inventory import _literal_field, _model_field
from skills_sdk.models.matched_comparison import (
    _RANKS,
    MatchedComparisonRubric,
    MatchedVariantJudgment,
    _matched_weighted_score,
    _references_are_retained,
)
from skills_sdk.models.matched_ingress import _MatchedContractModel
from skills_sdk.models.observed_calibration import (
    CalibrationJudgeVerdict,
    NativeCalibrationReceipt,
    ObservedCalibrationPlan,
    ObservedCalibrationProbeResult,
    ObservedCalibrationReceipt,
)
from skills_sdk.models.safety import PackageSafetyBlocker

_MatchedCalibrationReceiptVersions = Literal["matched-calibration/v1", "native-matched-calibration/v1"]


def _dimension_score(rubric: MatchedComparisonRubric, judgment: MatchedVariantJudgment) -> float:
    if not _dimensions_match_rubric(rubric, judgment):
        raise ValueError("calibration must cover every rubric dimension exactly once")
    if not _references_are_retained(judgment):
        raise ValueError("calibration dimensions must reference retained judge evidence")
    if _uses_derived_result(judgment):
        raise ValueError("calibration dimensions require underlying evidence, not the derived result reference")
    if _RANKS[judgment.confidence] < _RANKS[rubric.minimum_confidence]:
        raise ValueError("calibration judgment confidence is below the frozen rubric policy")
    return float(_matched_weighted_score(judgment, rubric))


def _dimensions_match_rubric(rubric: MatchedComparisonRubric, judgment: MatchedVariantJudgment) -> bool:
    return tuple(item.dimension_id for item in judgment.dimensions) == tuple(
        item.dimension_id for item in rubric.dimensions
    )


def _uses_derived_result(judgment: MatchedVariantJudgment) -> bool:
    return any(reference.startswith("judge-results/") for row in judgment.dimensions for reference in row.evidence_refs)


def _underlying_references(references: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(reference for reference in references if not reference.startswith("judge-results/"))


def _derived_references(references: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(reference for reference in references if reference.startswith("judge-results/"))


def _dimension_digest(rubric: MatchedComparisonRubric, judgment: MatchedVariantJudgment) -> str:
    payload = judgment.model_dump(mode="json", exclude={"evidence": {"judge_result_sha256"}})
    payload["evidence"]["evidence_refs"] = list(_underlying_references(payload["evidence"]["evidence_refs"]))
    return canonical_json_sha256({"rubric": rubric.model_dump(mode="json"), "judgment": payload})


def _bind_dimension_result(rubric: MatchedComparisonRubric, judgment: MatchedVariantJudgment) -> MatchedVariantJudgment:
    digest = _dimension_digest(rubric, judgment)
    references = _underlying_references(judgment.evidence.evidence_refs)
    bound = judgment.evidence.model_copy(
        update={"judge_result_sha256": digest, "evidence_refs": (*references, f"judge-results/{digest}")}
    )
    return MatchedVariantJudgment.model_validate(judgment.model_copy(update={"evidence": bound}))


_CalibrationEvidence = ObservedCalibrationReceipt | NativeCalibrationReceipt | None


class MatchedCalibrationReceipt(_MatchedContractModel):
    """Retain observed numeric calibration and the dimensional proof behind it."""

    schema_version: Annotated[_MatchedCalibrationReceiptVersions, _literal_field("matched-calibration/v1")] = (
        "matched-calibration/v1"
    )
    rubric: MatchedComparisonRubric | None = None
    calibration: Annotated[_CalibrationEvidence, _model_field(ObservedCalibrationReceipt | None)] = None
    judgments: tuple[MatchedVariantJudgment, ...] = Field(default=(), max_length=128)
    status: Literal["pass", "blocked"]
    blocker: PackageSafetyBlocker | None = None
    external_authenticity_verified: Literal[False] = False
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 65536

    @field_validator("external_authenticity_verified", "promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        if value is not False:
            raise ValueError("matched calibration cannot claim authenticity or authorise promotion")
        return value

    @model_validator(mode="after")
    def dimensions_bind_observed_results(self) -> MatchedCalibrationReceipt:
        if self.calibration is None or self.rubric is None:
            self._require_unbound_state()
        else:
            calibration = cast(ObservedCalibrationReceipt, self.calibration)
            self._require_observed_dimensions(calibration, self.rubric)
            self._require_observed_status(calibration)
        return self

    def _require_unbound_state(self) -> None:
        if self.calibration is not None or self.rubric is not None:
            raise ValueError("unbound matched calibration cannot retain partial execution evidence")
        self._require_input_blocker()

    def _require_input_blocker(self) -> None:
        if self.status != "blocked" or self.blocker is None or self.judgments:
            raise ValueError("unbound matched calibration requires an input blocker and no judgments")
        if self.blocker.code != "invalid_matched_calibration":
            raise ValueError("unbound matched calibration requires its input blocker")

    def _require_observed_dimensions(
        self, calibration: ObservedCalibrationReceipt, rubric: MatchedComparisonRubric
    ) -> None:
        if len(self.judgments) != len(calibration.results):
            raise ValueError("matched calibration must retain each observed dimensional judgment")
        for judgment, result in zip(self.judgments, calibration.results, strict=True):
            _require_dimensional_observation(rubric, judgment, calibration.plan, result)

    def _require_observed_status(self, calibration: ObservedCalibrationReceipt) -> None:
        if self.status == "pass":
            self._require_complete_calibration(calibration)
        elif not self._matches_blocked_calibration(calibration):
            raise ValueError("blocked matched calibration must retain its observed blocker")

    def _require_complete_calibration(self, calibration: ObservedCalibrationReceipt) -> None:
        if calibration.status != "pass" or self.blocker is not None:
            raise ValueError("passing matched calibration requires complete observed calibration")

    def _matches_blocked_calibration(self, calibration: ObservedCalibrationReceipt) -> bool:
        return calibration.status == "blocked" and self.blocker == calibration.blocker


def _require_dimensional_observation(
    rubric: MatchedComparisonRubric,
    judgment: MatchedVariantJudgment,
    plan: ObservedCalibrationPlan | None,
    result: ObservedCalibrationProbeResult,
) -> None:
    score = _dimension_score(rubric, judgment)
    _require_dimension_reference(rubric, judgment)
    _require_observed_output(plan, judgment, result)
    numeric = CalibrationJudgeVerdict(evidence=judgment.evidence, score=score)
    if score != result.score or canonical_json_sha256(numeric.model_dump(mode="json")) != result.judge_result_sha256:
        raise ValueError("matched calibration scores must equal retained dimensional evidence")


def _require_dimension_reference(rubric: MatchedComparisonRubric, judgment: MatchedVariantJudgment) -> None:
    evidence = judgment.evidence
    if evidence.judge_result_sha256 != _dimension_digest(rubric, judgment):
        raise ValueError("matched calibration must bind complete dimensional evidence")
    if _derived_references(evidence.evidence_refs) != (f"judge-results/{evidence.judge_result_sha256}",):
        raise ValueError("matched calibration requires its bound dimensional result reference")


def _require_observed_output(
    plan: ObservedCalibrationPlan | None, judgment: MatchedVariantJudgment, result: ObservedCalibrationProbeResult
) -> None:
    evidence = judgment.evidence
    if plan is None or (evidence.candidate, evidence.judge) != (plan.candidate, plan.judge):
        raise ValueError("matched calibration judgments must bind candidate and judge")
    if (evidence.assertion_contract_sha256, evidence.output_sha256) != (
        plan.assertion_contract_sha256,
        result.output_sha256,
    ):
        raise ValueError("matched calibration judgments must bind held-out criteria and outputs")
