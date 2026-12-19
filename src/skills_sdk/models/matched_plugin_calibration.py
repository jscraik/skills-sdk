"""Retain child-specific calibration without relabelling it as plugin proof."""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal, cast

from pydantic import Field, field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.evaluation import ScorerProfile
from skills_sdk.models.inventory import PortablePath, Sha256, _literal_field, _model_field
from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedComparisonRubric, MatchedLaneSpec
from skills_sdk.models.matched_ingress import _MatchedContractModel
from skills_sdk.models.observed_calibration import ObservedCalibrationPlan, ObservedCalibrationReceipt
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.safety import _public_text_is_redaction_safe
from skills_sdk.models.scorer_quality import ScorerJudgeParameters, _JudgeParameters

_MatchedVariantCalibrationBundleVersions = Literal[
    "matched-variant-calibration/v1", "native-matched-variant-calibration/v1"
]


class MatchedCalibrationTarget(_MatchedContractModel):
    """One observed child/assertion/scorer target, not unspecified sibling cover."""

    skill_path: PortablePath
    child_candidate: PackageCandidateIdentity
    assertion_contract_sha256: Sha256
    scorer: ScorerProfile
    receipt: MatchedCalibrationReceipt

    _ingress_work_limit: ClassVar[int] = 131072

    @field_validator("skill_path", mode="before")
    @classmethod
    def path_is_canonical(cls, value: object) -> str:
        if type(value) is not str or value != value.strip():
            raise ValueError("calibration target requires an exact unpadded child path")
        require_portable_relative_path(value)
        if not _public_text_is_redaction_safe(value):
            raise ValueError("calibration target requires a public child path")
        return value

    @model_validator(mode="after")
    def observed_target_is_exact(self) -> MatchedCalibrationTarget:
        observed, plan = self._completed_calibration()
        if not observed.judge_execution_performed or not self._matches_plan(plan):
            raise ValueError("calibration target must retain its exact child, scorer, assertions and held-out coverage")
        return self

    def _completed_calibration(self) -> tuple[ObservedCalibrationReceipt, ObservedCalibrationPlan]:
        observed = cast(ObservedCalibrationReceipt | None, self.receipt.calibration)
        if self.receipt.status != "pass" or observed is None or observed.plan is None:
            raise ValueError("calibration target requires completed observed calibration")
        return observed, observed.plan

    def _matches_plan(self, plan: ObservedCalibrationPlan) -> bool:
        candidates = plan.candidate, self.scorer.candidate
        binding = plan.scorer, plan.assertion_contract_sha256
        return (
            len(plan.probes) >= 6
            and candidates == (self.child_candidate, self.child_candidate)
            and binding == (self.scorer, self.assertion_contract_sha256)
        )


class MatchedVariantCalibrationBundle(_MatchedContractModel):
    """A shared judge configuration with explicit child-specific observations."""

    schema_version: Annotated[
        _MatchedVariantCalibrationBundleVersions, _literal_field("matched-variant-calibration/v1")
    ] = "matched-variant-calibration/v1"
    plugin_candidate: PackageCandidateIdentity
    mode_manifest_sha256: Sha256
    judge: ProviderIdentityV2
    judge_parameters: Annotated[_JudgeParameters, _model_field(ScorerJudgeParameters)]
    rubric: MatchedComparisonRubric
    targets: tuple[MatchedCalibrationTarget, ...] = Field(min_length=1, max_length=10)
    external_authenticity_verified: Literal[False] = False
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 1048576

    @field_validator("external_authenticity_verified", "promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        if value is not False:
            raise ValueError("calibration bundles cannot authenticate callbacks or authorise promotion")
        return value

    @model_validator(mode="after")
    def targets_share_only_the_declared_configuration(self) -> MatchedVariantCalibrationBundle:
        keys = tuple((item.skill_path, item.assertion_contract_sha256) for item in self.targets)
        if keys != tuple(sorted(set(keys))):
            raise ValueError("calibration targets require unique sorted child/assertion keys")
        if self.judge_parameters.model != self.judge.model_id:
            raise ValueError("calibration bundle parameters must bind the declared judge")
        for target in self.targets:
            self._require_shared_configuration(target)
        return self

    def _require_shared_configuration(self, target: MatchedCalibrationTarget) -> None:
        # Target validation has already required a completed calibration plan.
        receipt = target.receipt
        calibration = cast(ObservedCalibrationReceipt, receipt.calibration)
        observed = cast(ObservedCalibrationPlan, calibration.plan)
        actual = receipt.rubric, observed.judge, observed.parameters
        if actual != (self.rubric, self.judge, self.judge_parameters):
            raise ValueError("each calibration target must retain the shared judge, settings and rubric")


_CalibrationTargets = tuple[tuple[str, str, ScorerProfile], ...]


def _require_plugin_calibration_bundle(
    raw: object,
    plugin: PluginPackageValidation,
    rubric: MatchedComparisonRubric,
    lane_binding: tuple[MatchedLaneSpec, str],
    targets: _CalibrationTargets,
) -> MatchedVariantCalibrationBundle:
    """Join the complete required target set to a frozen plugin and lane digest."""
    bundle = MatchedVariantCalibrationBundle.model_validate(raw)
    return _bind_plugin_calibration_bundle(bundle, plugin, rubric, lane_binding, targets)


def _bind_plugin_calibration_bundle(
    bundle: MatchedVariantCalibrationBundle,
    plugin: PluginPackageValidation,
    rubric: MatchedComparisonRubric,
    lane_binding: tuple[MatchedLaneSpec, str],
    targets: _CalibrationTargets,
) -> MatchedVariantCalibrationBundle:
    """Share exact target binding after the family-specific canonical ingress."""
    _require_bundle_commitment(bundle, plugin, rubric, lane_binding)
    children = {item.path: item.validation.candidate for item in plugin.skills}
    required = _required_target_scorers(children, targets)
    if required != _retained_target_scorers(bundle):
        raise ValueError("calibration bundle must cover the exact required child/assertion/scorer targets")
    return bundle


def _require_bundle_commitment(
    bundle: MatchedVariantCalibrationBundle,
    plugin: PluginPackageValidation,
    rubric: MatchedComparisonRubric,
    lane_binding: tuple[MatchedLaneSpec, str],
) -> None:
    lane, digest = lane_binding
    actual = bundle.plugin_candidate, bundle.mode_manifest_sha256, bundle.rubric, bundle.judge, bundle.judge_parameters
    expected = plugin.candidate, plugin.mode_manifest_sha256, rubric, lane.judge, lane.judge_parameters
    if plugin.status != "pass" or actual != expected or canonical_json_sha256(bundle.model_dump(mode="json")) != digest:
        raise ValueError("calibration bundle differs from the frozen plugin, modes, judge or commitment")


def _required_target_scorers(
    children: dict[str, PackageCandidateIdentity | None], targets: _CalibrationTargets
) -> dict[tuple[str, str], ScorerProfile]:
    required: dict[tuple[str, str], ScorerProfile] = {}
    for path, assertions, scorer in targets:
        key = (path, assertions)
        if path not in children or children[path] != scorer.candidate:
            raise ValueError("calibration target must bind a captured child")
        if required.get(key, scorer) != scorer:
            raise ValueError("one child/assertion target cannot substitute another scorer")
        required[key] = scorer
    return required


def _retained_target_scorers(bundle: MatchedVariantCalibrationBundle) -> dict[tuple[str, str], ScorerProfile]:
    return {(item.skill_path, item.assertion_contract_sha256): item.scorer for item in bundle.targets}


def _require_variant_calibration(
    plan: MatchedComparisonPlan, lane: MatchedLaneSpec, variant: str, raw: object
) -> MatchedVariantCalibrationBundle:
    """Require all case-driver assertion targets before accessing any host adapter."""
    if variant not in {"baseline", "candidate"}:
        raise ValueError("matched calibration variant is undeclared")
    capture = getattr(plan.plugin_scope, variant)
    targets = _variant_targets(plan, variant)
    return _require_plugin_calibration_bundle(
        raw, capture, plan.rubric, (lane, getattr(lane, variant + "_calibration_sha256")), targets
    )


def _variant_targets(plan: MatchedComparisonPlan, variant: str) -> _CalibrationTargets:
    return tuple(
        (scope.driver_skill_path, binding.assertion_contract_sha256, getattr(scope, variant + "_scorer"))
        for scope, binding in zip(plan.plugin_scope.cases, plan.case_bindings, strict=True)
    )
