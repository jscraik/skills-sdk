"""Explicit intent and applicable policy for the additive local quality workflow."""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal, cast

from pydantic import ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator

from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.content_review import (
    ContentReviewExecutionResult,
    ContentReviewResult,
)
from skills_sdk.models.coverage import ScenarioCoveragePlan, ScenarioCoverageResult
from skills_sdk.models.intake import (
    SkillPackageIntakeContext,
    SkillPackageIntakeContextV2,
    SkillPackageIntakeContextV3,
    SkillPackageIntakeReceipt,
    SkillPackageIntakeReceiptV2,
    SkillPackageIntakeReceiptV3,
    _intake_evidence_data,
)
from skills_sdk.models.inventory import PortablePath, _ContractModel, _literal_field, _model_field
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.quality_evidence import (
    _review_types_are_canonical,
    _validation_manifest_matches,
    _verify_quality_result,
)
from skills_sdk.models.scorer_quality import ScorerCalibrationReceipt, ScorerQualityReceipt
from skills_sdk.models.validation import SkillPackageValidation

_LocalCheckRequestV2Versions = Literal[
    "local-check-request/v2", "local-check-request/v3", "local-check-request/v4", "native-local-check-request/v1"
]
_LocalCheckResultV2Versions = Literal["local-check/v2", "local-check/v3", "local-check/v4", "native-local-check/v1"]

_IntakeContext = SkillPackageIntakeContext | SkillPackageIntakeContextV2 | SkillPackageIntakeContextV3


class LocalQualityPolicy(_ContractModel):
    """Persist selected deterministic checks without asserting that they ran."""

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    max_entrypoint_lines: StrictInt | None = Field(default=None, ge=0)
    max_reference_depth: StrictInt | None = Field(default=None, ge=0)
    required_files: tuple[PortablePath, ...] = Field(default=(), json_schema_extra={"uniqueItems": True})
    check_reference_content: StrictBool = False

    @field_validator("required_files", mode="before")
    @classmethod
    def required_files_are_materialized(cls, value: object) -> object:
        """Reject streaming selectors instead of silently consuming caller state."""
        if not isinstance(value, (list, tuple)):
            raise ValueError("required files must be a list or tuple")
        return value

    @field_validator("required_files")
    @classmethod
    def required_files_are_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Require distinct package-relative file selectors."""
        for value in values:
            require_portable_relative_path(value)
        if len(values) != len(set(values)):
            raise ValueError("required files must be unique")
        return values


def _revalidate_quality_input(value: object) -> object:
    _review_types_are_canonical(value)
    normalized = _intake_evidence_data(value)
    pending = [normalized]
    while pending:
        item = pending.pop()
        if isinstance(item, (bytes, bytearray, memoryview)):
            raise ValueError("quality workflow inputs require JSON text")
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return normalized


class LocalCheckRequestV2(_ContractModel):
    """Bind supplied workflow inputs; baseline and source still need observation."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        revalidate_instances="always",
        json_schema_extra={
            "allOf": [
                {
                    "if": {"properties": {"intent": {"const": "update"}}, "required": ["intent"]},
                    "then": {"required": ["update_baseline"], "properties": {"update_baseline": {"type": "object"}}},
                    "else": {"properties": {"update_baseline": {"type": "null"}}},
                }
            ],
            "$comment": "Candidate equality and update lineage require the model or SchemaRegistry semantic validator.",
        },
    )

    schema_version: Annotated[_LocalCheckRequestV2Versions, _literal_field("local-check-request/v2")] = (
        "local-check-request/v2"
    )
    intent: Literal["create", "update", "external-check"]
    candidate: PackageCandidateIdentity
    intake: Annotated[_IntakeContext, _model_field(SkillPackageIntakeContext)]
    policy: LocalQualityPolicy
    coverage_plan: ScenarioCoveragePlan
    content_review_mode: Literal["supplied", "observed"]
    update_baseline: PackageCandidateIdentity | None = None

    @model_validator(mode="before")
    @classmethod
    def inputs_are_revalidated(cls, value: object) -> object:
        """Reuse bounded contract traversal so forged nested instances are checked."""
        return _revalidate_quality_input(value)

    @model_validator(mode="after")
    def inputs_bind_candidate_and_intent(self) -> LocalCheckRequestV2:
        """Reject contradictory bindings without treating declarations as proof."""
        if self.intake.source_revision != self.candidate.source_revision:
            raise ValueError("intake revision must match the selected candidate")
        if self.coverage_plan.candidate != self.candidate:
            raise ValueError("coverage plan must match the selected candidate")
        self._require_update_baseline()
        return self

    def _require_update_baseline(self) -> None:
        if self.intent == "update":
            if self.update_baseline is None:
                raise ValueError("update baseline is required for update intent")
            if self.update_baseline.package_id != self.candidate.package_id:
                raise ValueError("update baseline must identify the same package")
        elif self.update_baseline is not None:
            raise ValueError("only update intent accepts an update baseline")


QualityStageName = Literal[
    "baseline", "intake", "validate", "scenario-coverage", "scorer-quality", "scorer-calibration", "content-review"
]
QualityStageReceipt = (
    SkillPackageValidation
    | SkillPackageIntakeReceipt
    | ScenarioCoverageResult
    | ScorerQualityReceipt
    | ScorerCalibrationReceipt
    | ContentReviewResult
    | ContentReviewExecutionResult
)
_QUALITY_TYPES = {
    "baseline": (SkillPackageValidation,),
    "intake": (SkillPackageIntakeReceipt,),
    "validate": (SkillPackageValidation,),
    "scenario-coverage": (ScenarioCoverageResult,),
    "scorer-quality": (ScorerQualityReceipt,),
    "scorer-calibration": (ScorerCalibrationReceipt,),
    "content-review": (ContentReviewResult, ContentReviewExecutionResult),
}


class LocalQualityStage(_ContractModel):
    """Retain each actual upstream service receipt without altering its meaning."""

    model_config = ConfigDict(revalidate_instances="always")
    _stage_types: ClassVar[dict] = _QUALITY_TYPES
    name: QualityStageName
    receipt: QualityStageReceipt

    @model_validator(mode="before")
    @classmethod
    def stage_evidence_is_revalidated(cls, value: object) -> object:
        """Inspect typed nested evidence at the standalone stage boundary too."""
        return _revalidate_quality_input(value)

    @model_validator(mode="after")
    def receipt_matches_name(self) -> LocalQualityStage:
        """Require the stage's canonical receipt type and consistent validation manifests."""
        if type(self.receipt) not in self._stage_types[self.name]:
            raise ValueError("quality stage must use its canonical receipt type")
        if isinstance(self.receipt, SkillPackageValidation):
            _validation_manifest_matches(self.receipt)
        elif isinstance(self.receipt, SkillPackageIntakeReceipt):
            _validation_manifest_matches(self.receipt.validation)
        return self

    def passed(self) -> bool:
        """Distinguish admission and complete coverage from a passing audit."""
        if isinstance(self.receipt, SkillPackageIntakeReceipt):
            return _intake_stage_passed(self.receipt)
        if isinstance(self.receipt, ScenarioCoverageResult):
            return self.receipt.status == "pass" and self.receipt.coverage_complete
        return self.receipt.status == "pass"


def _intake_stage_passed(receipt: SkillPackageIntakeReceipt) -> bool:
    return (
        receipt.status == "normalized" and receipt.decision is not None and receipt.decision.decision.value == "admit"
    )


def _revalidate_quality_result_input(value: object) -> object:
    normalized = _revalidate_quality_input(value)
    if isinstance(normalized, dict):
        for name in ("promotion_authorized", "evaluation_executed"):
            if name in normalized and normalized[name] is not False:
                raise ValueError("quality proof flags require literal false")
    return normalized


class LocalCheckResultV2(_ContractModel):
    """Ordered local quality evidence; never admission or promotion permission."""

    model_config = ConfigDict(revalidate_instances="always")
    _stage_types: ClassVar[dict] = _QUALITY_TYPES
    schema_version: Annotated[_LocalCheckResultV2Versions, _literal_field("local-check/v2")] = "local-check/v2"
    status: Literal["local_checks_passed", "blocked"]
    request: LocalCheckRequestV2 | None
    applied_policy: LocalQualityPolicy | None = None
    stages: tuple[LocalQualityStage, ...] = ()
    final_capture: SkillPackageValidation | None = None
    baseline_final_capture: SkillPackageValidation | None = None
    blocked_stage: QualityStageName | Literal["request", "candidate_changed", "final-capture"] | None = None
    blocker: PackageReceiptBlocker | None = None
    promotion_authorized: Literal[False] = False
    evaluation_executed: Literal[False] = False

    @model_validator(mode="before")
    @classmethod
    def evidence_is_revalidated(cls, value: object) -> object:
        """Revalidate nested evidence and require literal false values for proof flags."""
        return _revalidate_quality_result_input(value)

    @model_validator(mode="after")
    def result_matches_ordered_evidence(self) -> LocalCheckResultV2:
        """Require ordered, candidate-bound receipts and captures that justify the result."""
        _verify_quality_result(self)
        return self


class LocalCheckRequestV3(LocalCheckRequestV2):
    """Explicit saved-release quality input; v2 retains repository-only intake."""

    schema_version: Annotated[_LocalCheckRequestV2Versions, _literal_field("local-check-request/v3")] = (
        "local-check-request/v3"
    )
    intake: Annotated[_IntakeContext, _model_field(SkillPackageIntakeContextV2)]

    @model_validator(mode="after")
    def saved_child_matches(self) -> LocalCheckRequestV3:
        """Reject another child or revision before any quality stage starts."""
        source = cast(SkillPackageIntakeContextV2, self.intake).source
        if self.candidate != source.candidate or self.intent != "external-check":
            raise ValueError("saved-release quality requires its exact external-check child")
        return self


class LocalQualityStageV2(LocalQualityStage):
    """Carry the new intake receipt without broadening old stage envelopes."""

    receipt: (
        SkillPackageValidation
        | SkillPackageIntakeReceiptV2
        | ScenarioCoverageResult
        | ScorerQualityReceipt
        | ScorerCalibrationReceipt
        | ContentReviewResult
        | ContentReviewExecutionResult
    )

    @model_validator(mode="after")
    def receipt_matches_name(self) -> LocalQualityStageV2:
        """Reuse all existing stage kinds except the explicitly versioned intake."""
        expected = (SkillPackageIntakeReceiptV2,) if self.name == "intake" else _QUALITY_TYPES[self.name]
        if type(self.receipt) not in expected:
            raise ValueError("quality stage must use its canonical receipt type")
        capture = self.receipt.validation if isinstance(self.receipt, SkillPackageIntakeReceiptV2) else self.receipt
        if isinstance(capture, SkillPackageValidation):
            _validation_manifest_matches(capture)
        return self


class LocalCheckResultV3(LocalCheckResultV2):
    """Saved-release quality result preserving ordered checks and authority limits."""

    schema_version: Annotated[_LocalCheckResultV2Versions, _literal_field("local-check/v3")] = "local-check/v3"
    request: LocalCheckRequestV3 | None
    stages: tuple[LocalQualityStageV2, ...] = ()


class LocalCheckRequestV4(LocalCheckRequestV3):
    """Archive-backed external check, preserving old request source boundaries."""

    schema_version: Annotated[_LocalCheckRequestV2Versions, _literal_field("local-check-request/v4")] = (
        "local-check-request/v4"
    )
    intake: Annotated[_IntakeContext, _model_field(SkillPackageIntakeContextV3)]


class LocalQualityStageV3(LocalQualityStageV2):
    """Only the new archive intake receipt changes the stage envelope."""

    receipt: (
        SkillPackageValidation
        | SkillPackageIntakeReceiptV3
        | ScenarioCoverageResult
        | ScorerQualityReceipt
        | ScorerCalibrationReceipt
        | ContentReviewResult
        | ContentReviewExecutionResult
    )

    @model_validator(mode="after")
    def receipt_matches_name(self) -> LocalQualityStageV3:
        """Keep canonical receipt checks and captured manifest consistency."""
        expected = (SkillPackageIntakeReceiptV3,) if self.name == "intake" else _QUALITY_TYPES[self.name]
        if type(self.receipt) not in expected:
            raise ValueError("quality stage must use its canonical receipt type")
        capture = self.receipt.validation if isinstance(self.receipt, SkillPackageIntakeReceiptV3) else self.receipt
        if isinstance(capture, SkillPackageValidation):
            _validation_manifest_matches(capture)
        return self


class LocalCheckResultV4(LocalCheckResultV3):
    """Archive quality result; never execution, publication or release clearance."""

    schema_version: Annotated[_LocalCheckResultV2Versions, _literal_field("local-check/v4")] = "local-check/v4"
    request: LocalCheckRequestV4 | None
    stages: tuple[LocalQualityStageV3, ...] = ()


__all__ = [
    "LocalCheckRequestV2",
    "LocalCheckRequestV3",
    "LocalCheckRequestV4",
    "LocalCheckResultV2",
    "LocalCheckResultV3",
    "LocalCheckResultV4",
    "LocalQualityPolicy",
    "LocalQualityStage",
    "LocalQualityStageV2",
    "LocalQualityStageV3",
]
