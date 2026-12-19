"""Additive native dimensional calibration and supplied matched-assessment contracts."""

from __future__ import annotations

from typing import Annotated, ClassVar, Self, cast

from pydantic import Field, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.inventory import _literal_field, _model_field
from skills_sdk.models.matched_calibration import (
    MatchedCalibrationReceipt,
    _CalibrationEvidence,
    _dimension_digest,
    _MatchedCalibrationReceiptVersions,
)
from skills_sdk.models.matched_comparison import (
    MatchedComparisonPlan,
    MatchedComparisonRubric,
    MatchedLaneSpec,
    MatchedPairAssessment,
    MatchedVariantJudgment,
    _ComparisonVersions,
    _PairVersions,
)
from skills_sdk.models.matched_plugin_calibration import (
    MatchedCalibrationTarget,
    MatchedVariantCalibrationBundle,
    _bind_plugin_calibration_bundle,
    _MatchedVariantCalibrationBundleVersions,
    _variant_targets,
)
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.observed_calibration import NativeCalibrationReceipt
from skills_sdk.models.provider_execution import _identity_is_public
from skills_sdk.models.scorer_quality import _JudgeParameters


class NativeMatchedCalibrationReceipt(MatchedCalibrationReceipt):
    """Retain actual dimensional judgments behind a native scalar observation."""

    schema_version: Annotated[_MatchedCalibrationReceiptVersions, _literal_field("native-matched-calibration/v1")] = (
        "native-matched-calibration/v1"
    )
    calibration: Annotated[_CalibrationEvidence, _model_field(NativeCalibrationReceipt | None)] = None
    _native_ingress: ClassVar[bool] = True

    @model_validator(mode="after")
    def native_rubric_is_bound(self) -> Self:
        calibration = cast(NativeCalibrationReceipt | None, self.calibration)
        if (
            calibration is not None
            and calibration.plan is not None
            and (
                self.rubric is None
                or calibration.plan.rubric_sha256 != canonical_json_sha256(self.rubric.model_dump(mode="json"))
            )
        ):
            raise ValueError("native dimensional calibration must bind the complete frozen rubric")
        return self


class NativeMatchedCalibrationTarget(MatchedCalibrationTarget):
    """One native child/assertion/scorer target with complete dimensional proof."""

    receipt: NativeMatchedCalibrationReceipt
    _native_ingress: ClassVar[bool] = True


class NativeMatchedVariantCalibrationBundle(MatchedVariantCalibrationBundle):
    """Exact native child targets with one shared judge, rubric and settings."""

    schema_version: Annotated[
        _MatchedVariantCalibrationBundleVersions, _literal_field("native-matched-variant-calibration/v1")
    ] = "native-matched-variant-calibration/v1"
    judge_parameters: Annotated[_JudgeParameters, _model_field(CodexNativeJudgeParameters)]
    targets: tuple[NativeMatchedCalibrationTarget, ...] = Field(min_length=1, max_length=10)
    _native_ingress: ClassVar[bool] = True


class NativeMatchedLaneSpec(MatchedLaneSpec):
    """Numeric generation settings and native settings for each fresh judge call."""

    judge_parameters: Annotated[_JudgeParameters, _model_field(CodexNativeJudgeParameters)]
    _native_ingress: ClassVar[bool] = True

    @model_validator(mode="after")
    def settings_bind_models(self) -> Self:
        if any(
            not _identity_is_public(name)
            for name in cast(CodexNativeJudgeParameters, self.judge_parameters).disabled_mcp_servers
        ):
            raise ValueError("native matched MCP names must be public identities")
        if (
            self.generator_parameters.model != self.generator.model_id
            or self.judge_parameters.model != self.judge.model_id
        ):
            raise ValueError("native matched settings must bind their actual models")
        # Native trial_count describes one fresh judge capability, not the
        # matched plan's minimum repeated-case coverage or an execution claim.
        return self


class NativeMatchedComparisonPlan(MatchedComparisonPlan):
    """Freeze the same ten-case policy with a separate native judge lane."""

    schema_version: Annotated[_ComparisonVersions, _literal_field("native-matched-comparison-plan/v1")] = (
        "native-matched-comparison-plan/v1"
    )
    lanes: tuple[NativeMatchedLaneSpec, ...] = Field(min_length=2, max_length=2)
    _native_ingress: ClassVar[bool] = True

    @model_validator(mode="after")
    def native_lane_identity_is_bound(self) -> Self:
        rubric_digest = canonical_json_sha256(self.rubric.model_dump(mode="json"))
        for lane in self.lanes:
            _require_native_judge_identity(lane, rubric_digest)
        return self


def _require_native_judge_identity(lane: NativeMatchedLaneSpec, rubric_digest: str) -> None:
    judge, parameters = lane.judge, cast(CodexNativeJudgeParameters, lane.judge_parameters)
    expected = canonical_json_sha256(
        {
            "settings": parameters.model_dump(mode="json", exclude={"schema_version"}),
            "rubric_sha256": rubric_digest,
        }
    )
    identity = judge.provider_id, judge.provider_kind, judge.adapter_id
    versions = judge.version_or_digest, judge.adapter_version_or_digest
    if identity != ("codex", "agent", "codex-cli-judge") or versions != (parameters.cli_version, expected):
        raise ValueError("native matched lane requires its complete rubric and settings identity")


def _require_native_variant_calibration(
    plan: NativeMatchedComparisonPlan, lane: NativeMatchedLaneSpec, variant: str, raw: object
) -> NativeMatchedVariantCalibrationBundle:
    """Join the exact native targets before accepting supplied pair evidence."""
    if variant not in {"baseline", "candidate"}:
        raise ValueError("native matched calibration variant is undeclared")
    bundle = NativeMatchedVariantCalibrationBundle.model_validate(raw)
    targets = _variant_targets(plan, variant)
    plugin = getattr(plan.plugin_scope, variant)
    commitment = lane, getattr(lane, variant + "_calibration_sha256")
    _bind_plugin_calibration_bundle(bundle, plugin, plan.rubric, commitment, targets)
    return bundle


class NativeMatchedPairAssessment(MatchedPairAssessment):
    """Supplied pair assessment retaining both exact native calibration joins."""

    schema_version: Annotated[_PairVersions, _literal_field("native-matched-pair-assessment/v1")] = (
        "native-matched-pair-assessment/v1"
    )
    plan: NativeMatchedComparisonPlan | None = None
    calibrations: tuple[NativeMatchedVariantCalibrationBundle, ...] = Field(default=(), max_length=2)

    _ingress_work_limit: ClassVar[int] = 4194304
    _native_ingress: ClassVar[bool] = True

    @model_validator(mode="after")
    def retained_native_joins_are_exact(self) -> Self:
        if self.status != "blocked":
            self._require_native_calibrations()
        elif self.calibrations:
            raise ValueError("blocked native assessment cannot retain completed calibration joins")
        return self

    def _require_native_calibrations(self) -> None:
        if self.plan is None or len(self.calibrations) != 2:
            raise ValueError("native assessment requires both complete calibration bundles")
        lane = self._selected_native_lane(self.plan)
        for variant, bundle in zip(("baseline", "candidate"), self.calibrations, strict=True):
            _require_native_variant_calibration(self.plan, lane, variant, bundle)
        self._require_dimensional_results(self.plan.rubric)

    def _selected_native_lane(self, plan: NativeMatchedComparisonPlan) -> NativeMatchedLaneSpec:
        return next(item for item in plan.lanes if item.lane == self.lane)

    def _require_dimensional_results(self, rubric: MatchedComparisonRubric) -> None:
        # The parent assessment validator has checked that both judgments are present.
        judgments = cast(tuple[MatchedVariantJudgment, MatchedVariantJudgment], (self.baseline, self.candidate))
        for judgment in judgments:
            _require_dimensional_result(rubric, judgment)


def _require_dimensional_result(rubric: MatchedComparisonRubric, judgment: MatchedVariantJudgment) -> None:
    digest = _dimension_digest(rubric, judgment)
    if judgment.evidence.judge_result_sha256 != digest or _result_references(judgment) != (f"judge-results/{digest}",):
        raise ValueError("native assessment requires complete bound dimensional result evidence")
    if _has_result_reference(judgment):
        raise ValueError("native assessment dimensions require underlying evidence")


def _result_references(judgment: MatchedVariantJudgment) -> tuple[str, ...]:
    return tuple(ref for ref in judgment.evidence.evidence_refs if ref.startswith("judge-results/"))


def _has_result_reference(judgment: MatchedVariantJudgment) -> bool:
    return any(ref.startswith("judge-results/") for row in judgment.dimensions for ref in row.evidence_refs)
