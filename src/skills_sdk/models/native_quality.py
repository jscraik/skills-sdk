"""Additive native calibration joins for read-only local quality."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, ClassVar, Literal, Self, cast

from pydantic import BaseModel, ConfigDict, model_validator

from skills_sdk.models.inventory import NonEmptyText, _literal_field, _model_field
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.observed_calibration import (
    NativeCalibrationPlan,
    NativeCalibrationReceipt,
    _audit_copied_members,
)
from skills_sdk.models.quality_workflow import (
    _QUALITY_TYPES,
    LocalCheckRequestV2,
    LocalCheckResultV2,
    LocalQualityStage,
    QualityStageReceipt,
    _LocalCheckRequestV2Versions,
    _LocalCheckResultV2Versions,
    _revalidate_quality_input,
    _revalidate_quality_result_input,
)
from skills_sdk.models.scorer_quality import (
    ScorerCalibrationMetrics,
    ScorerCalibrationReceipt,
    ScorerQualityReceipt,
    _JudgeParameters,
    _ScorerCalibrationReceiptVersions,
    _ScorerQualityReceiptVersions,
)

_PROOF_FLAGS = (
    "mutation_performed",
    "network_used",
    "execution_performed",
    "release_ready",
    "execution_authorized",
    "evaluation_executed",
    "promotion_authorized",
    "external_authenticity_verified",
)
_OBSERVATION_FIELDS = ("calibration_plan", "calibration", "observation")


@dataclass(slots=True)
class _NativeInputAudit:
    pending: list[object]
    seen: set[int] = field(default_factory=set)
    audited: set[int] = field(default_factory=set)

    def inspect(self) -> None:
        while self.pending:
            if len(self.seen) > 131072:
                raise ValueError("native quality input exceeds its work boundary")
            item = self.pending.pop()
            if id(item) in self.seen:
                continue
            self.seen.add(id(item))
            self.inspect_member(item)

    def inspect_member(self, item: object) -> None:
        _require_native_type(item)
        if isinstance(item, (NativeCalibrationPlan, NativeCalibrationReceipt)):
            self.audit_once(item)
        if isinstance(item, BaseModel):
            self.pending.append(item.__dict__)
        elif isinstance(item, Mapping):
            self.inspect_mapping(item)
        elif isinstance(item, (list, tuple)):
            self.pending.extend(item)

    def inspect_mapping(self, item: Mapping[object, object]) -> None:
        _require_false_proof_flags(item)
        for name in _OBSERVATION_FIELDS:
            if name in item:
                self.audit_once(item[name])
        self.pending.extend(item.values())

    def audit_once(self, value: object) -> None:
        identity = id(value)
        if identity not in self.audited:
            _audit_copied_members(value)
            self.audited.add(identity)


def _require_false_proof_flags(item: Mapping[object, object]) -> None:
    for name in _PROOF_FLAGS:
        if name in item and item[name] is not False:
            raise ValueError("native quality proof flags require literal false")


def _require_native_type(item: object) -> None:
    canonical = (
        CodexNativeJudgeParameters,
        NativeCalibrationPlan,
        NativeCalibrationReceipt,
        NativeScorerQualityReceipt,
        NativeScorerCalibrationReceipt,
        NativeLocalCheckRequest,
        NativeLocalQualityStage,
        NativeLocalCheckResult,
    )
    if isinstance(item, canonical) and type(item) not in canonical:
        raise ValueError("native quality requires canonical SDK native models")


def _native_quality_input(value: object) -> object:
    """Reject native subclasses before shared quality normalization loses their class."""
    _NativeInputAudit([value]).inspect()
    return _revalidate_quality_input(value)


def native_calibration_matrix(observation: NativeCalibrationReceipt) -> ScorerCalibrationMetrics:
    """Recompute counts from retained ordered native outcomes."""
    counts = {"tp": 0, "tn": 0, "fp": 0, "fn": 0}
    keys = {("pass", "pass"): "tp", ("fail", "fail"): "tn", ("fail", "pass"): "fp", ("pass", "fail"): "fn"}
    for result in observation.results:
        counts[keys[(result.expected_label, result.predicted_label)]] += 1
    return ScorerCalibrationMetrics(**counts)


class NativeScorerQualityReceipt(ScorerQualityReceipt):
    """Native declaration assessment; no numeric temperature is invented."""

    schema_version: Annotated[_ScorerQualityReceiptVersions, _literal_field("native-scorer-quality/v1")] = (
        "native-scorer-quality/v1"
    )
    model_config = ConfigDict(revalidate_instances="always")
    parameters: Annotated[_JudgeParameters | None, _model_field(CodexNativeJudgeParameters | None)] = None
    calibration_probe_ids: tuple[NonEmptyText, ...] = ()
    calibration_expected_labels: tuple[Literal["pass", "fail"], ...] = ()
    scorer_type: Literal["deterministic", "llm_judge", "hybrid", "external"] | None = None

    @model_validator(mode="before")
    @classmethod
    def revalidate_native_members(cls, value: object) -> object:
        return _native_quality_input(value)

    @model_validator(mode="after")
    def native_declaration_is_complete(self) -> Self:
        if self.status == "pass" and not self._complete_native_settings():
            raise ValueError("native scorer declaration requires exact unique probe IDs and native settings")
        return self

    def _complete_native_settings(self) -> bool:
        return self.parameters is not None and self.scorer_type is not None and self._probes_complete()

    def _probes_complete(self) -> bool:
        return (
            len(self.calibration_probe_ids) == self.calibration_probe_count
            and len(set(self.calibration_probe_ids)) == self.calibration_probe_count
            and len(self.calibration_expected_labels) == self.calibration_probe_count
        )


def require_native_declaration(plan: NativeCalibrationPlan, declaration: ScorerQualityReceipt) -> None:
    """Require the candidate's declared scorer, settings and ordered held-out IDs."""
    if not _matches_declaration(plan, declaration):
        raise ValueError("native observation differs from declared scorer or coverage")


def _matches_declaration(plan: NativeCalibrationPlan, declaration: ScorerQualityReceipt) -> bool:
    if not isinstance(declaration, NativeScorerQualityReceipt) or declaration.status != "pass":
        return False
    return _matches_scorer_identity(plan, declaration) and _matches_probe_declaration(plan, declaration)


def _matches_scorer_identity(plan: NativeCalibrationPlan, declaration: NativeScorerQualityReceipt) -> bool:
    if declaration.candidate != plan.candidate or declaration.parameters != plan.parameters:
        return False
    return (
        declaration.scorer_id == plan.scorer.scorer_id
        and declaration.scorer_version_or_digest == plan.scorer.version_or_digest
        and declaration.pass_threshold == plan.policy.threshold
    )


def _matches_probe_declaration(plan: NativeCalibrationPlan, declaration: NativeScorerQualityReceipt) -> bool:
    if declaration.calibration_probe_ids != plan.scorer.calibration_probe_ids:
        return False
    labels = tuple(probe.expected_label for probe in plan.probes)
    return labels == declaration.calibration_expected_labels and _matches_score_policy(plan, declaration)


def _matches_score_policy(plan: NativeCalibrationPlan, declaration: NativeScorerQualityReceipt) -> bool:
    return (
        declaration.scorer_type == plan.scorer.scorer_type
        and plan.scorer.deterministic_checks_first
        and len(plan.probes) >= 6
    )


class NativeScorerCalibrationReceipt(ScorerCalibrationReceipt):
    """Retain a supplied native observation alongside its recomputed summary."""

    schema_version: Annotated[_ScorerCalibrationReceiptVersions, _literal_field("native-scorer-calibration/v1")] = (
        "native-scorer-calibration/v1"
    )
    model_config = ConfigDict(revalidate_instances="always")
    parameters: Annotated[_JudgeParameters | None, _model_field(CodexNativeJudgeParameters | None)] = None
    observation: NativeCalibrationReceipt | None = None

    @model_validator(mode="before")
    @classmethod
    def revalidate_native_members(cls, value: object) -> object:
        return _native_quality_input(value)

    @model_validator(mode="after")
    def summary_binds_observation(self) -> Self:
        if self.status == "pass":
            observed = _passing_native_observation(self.observation)
            if not _native_summary_matches(self, observed):
                raise ValueError("native summary must retain exact observation bindings")
        return self


def _passing_native_observation(observation: NativeCalibrationReceipt | None) -> NativeCalibrationReceipt:
    if observation is None or not _complete_native_observation(observation):
        raise ValueError("native quality requires a complete native observation")
    return observation


def _complete_native_observation(observation: NativeCalibrationReceipt) -> bool:
    return observation.status == "pass" and observation.plan is not None and len(observation.plan.probes) >= 6


def _native_summary_matches(summary: NativeScorerCalibrationReceipt, observed: NativeCalibrationReceipt) -> bool:
    plan = observed.plan
    assert plan is not None
    return (
        _matches_native_plan(summary, plan)
        and summary.example_count == len(observed.results)
        and summary.confusion_matrix == native_calibration_matrix(observed)
    )


def _matches_native_plan(summary: NativeScorerCalibrationReceipt, plan: NativeCalibrationPlan) -> bool:
    if summary.candidate != plan.candidate or summary.parameters != plan.parameters:
        return False
    return _matches_native_plan_receipt(summary, plan)


def _matches_native_plan_receipt(summary: NativeScorerCalibrationReceipt, plan: NativeCalibrationPlan) -> bool:
    return (
        summary.scorer_id == plan.scorer.scorer_id
        and summary.scorer_version_or_digest == plan.scorer.version_or_digest
        and summary.prompt_version == plan.assertion_contract_sha256
        and summary.effective_policy == plan.policy
    )


class NativeLocalCheckRequest(LocalCheckRequestV2):
    """Freeze the complete expected calibration before accepting supplied evidence."""

    schema_version: Annotated[_LocalCheckRequestV2Versions, _literal_field("native-local-check-request/v1")]
    calibration_plan: NativeCalibrationPlan
    calibration: NativeCalibrationReceipt | None = None

    @model_validator(mode="before")
    @classmethod
    def native_members_are_canonical(cls, value: object) -> object:
        return _native_quality_input(value)

    @model_validator(mode="after")
    def calibration_binds_candidate(self) -> Self:
        if self.calibration_plan.candidate != self.candidate:
            raise ValueError("native calibration plan must bind the selected child")
        return self


_NATIVE_TYPES = {
    **_QUALITY_TYPES,
    "scorer-quality": (NativeScorerQualityReceipt,),
    "scorer-calibration": (NativeScorerCalibrationReceipt,),
}


class NativeLocalQualityStage(LocalQualityStage):
    """Use native receipt families only at their explicit quality stages."""

    receipt: QualityStageReceipt | NativeScorerQualityReceipt | NativeScorerCalibrationReceipt
    _stage_types: ClassVar[dict] = _NATIVE_TYPES

    @model_validator(mode="before")
    @classmethod
    def stage_evidence_is_revalidated(cls, value: object) -> object:
        return _native_quality_input(value)


class NativeLocalCheckResult(LocalCheckResultV2):
    """Native local quality is supplied evidence, never live authentication."""

    schema_version: Annotated[_LocalCheckResultV2Versions, _literal_field("native-local-check/v1")] = (
        "native-local-check/v1"
    )
    request: NativeLocalCheckRequest | None
    stages: tuple[NativeLocalQualityStage, ...] = ()
    _stage_types: ClassVar[dict] = _NATIVE_TYPES

    @model_validator(mode="before")
    @classmethod
    def evidence_is_revalidated(cls, value: object) -> object:
        return _revalidate_quality_result_input(_native_quality_input(value))

    @model_validator(mode="after")
    def calibration_matches_frozen_plan(self) -> Self:
        if self.request is not None:
            for stage in self.stages:
                if isinstance(stage.receipt, NativeScorerCalibrationReceipt):
                    self._require_selected_calibration(self.request, stage)
        return self

    def _require_selected_calibration(self, request: NativeLocalCheckRequest, stage: NativeLocalQualityStage) -> None:
        receipt = stage.receipt
        assert isinstance(receipt, NativeScorerCalibrationReceipt)
        observed = receipt.observation
        if observed != request.calibration:
            raise ValueError("native quality requires its exact selected calibration observation")
        if stage.passed():
            self._require_frozen_plan(request, observed)

    def _require_frozen_plan(self, request: NativeLocalCheckRequest, observed: NativeCalibrationReceipt | None) -> None:
        if observed is None or observed.plan != request.calibration_plan:
            raise ValueError("native quality requires its exact frozen calibration plan")
        declared = next(item.receipt for item in self.stages if item.name == "scorer-quality")
        require_native_declaration(request.calibration_plan, cast(ScorerQualityReceipt, declared))
