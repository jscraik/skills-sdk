"""Bound matched inputs before coercion, using canonical SDK model members."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from importlib import import_module
from types import MappingProxyType, ModuleType
from typing import ClassVar, Literal, Self, cast, get_args, get_origin

from pydantic import BaseModel, ConfigDict, ModelWrapValidatorHandler, model_validator
from pydantic_core import TzInfo

from skills_sdk.models.inventory import _ContractModel
from skills_sdk.models.packaging import PackageFileRole
from skills_sdk.models.validation import ValidationSeverity

# Resolve this closed model graph after its public models have loaded.
_MATCHED_MODEL_NAMES = (
    ("evaluation", "ScorerProfile"),
    ("coverage", "ClaimCoverage"),
    ("coverage", "CoverageClaim"),
    ("coverage", "CoverageGap"),
    ("coverage", "ScenarioCoveragePlan"),
    ("evaluation_v2", "EvaluationReceiptV2"),
    ("evaluation_v2", "ScenarioCaseResultV2"),
    ("evaluation_v2", "ScenarioCaseV2"),
    ("evaluation_v2", "ScenarioSetV2"),
    ("matched_calibration", "MatchedCalibrationReceipt"),
    ("matched_comparison", "MatchedCaseBinding"),
    ("matched_comparison", "MatchedComparisonPlan"),
    ("matched_comparison", "MatchedComparisonRubric"),
    ("matched_comparison", "MatchedDimensionJudgment"),
    ("matched_comparison", "MatchedLaneSpec"),
    ("matched_comparison", "MatchedPairAssessment"),
    ("matched_comparison", "MatchedRubricDimension"),
    ("matched_comparison", "MatchedVariantJudgment"),
    ("matched_execution", "MatchedExecutedPair"),
    ("matched_execution", "MatchedExecutionReceipt"),
    ("matched_feedback", "MatchedCloudRegressionReceipt"),
    ("matched_feedback", "MatchedRegressionAssignment"),
    ("matched_feedback", "MatchedRegressionReceipt"),
    ("matched_handoff", "MatchedCloudExecutionReceipt"),
    ("matched_handoff", "MatchedCloudHandoff"),
    ("matched_plugin_calibration", "MatchedCalibrationTarget"),
    ("matched_plugin_calibration", "MatchedVariantCalibrationBundle"),
    ("matched_plugin_scope", "MatchedPluginCaseScope"),
    ("matched_plugin_scope", "MatchedPluginScope"),
    ("matched_policy", "MatchedCaseSummary"),
    ("matched_policy", "MatchedLaneSummary"),
    ("matched_policy", "MatchedRunBudget"),
    ("matched_policy", "MatchedSelectionPolicy"),
    ("observed_calibration", "CalibrationJudgeVerdict"),
    ("observed_calibration", "HeldOutCalibrationProbe"),
    ("observed_calibration", "ObservedCalibrationPlan"),
    ("observed_calibration", "ObservedCalibrationProbeResult"),
    ("observed_calibration", "ObservedCalibrationReceipt"),
    ("package", "PackageCandidateIdentity"),
    ("plugin", "PluginCapturedFile"),
    ("plugin", "PluginPackageValidation"),
    ("plugin", "PluginSkillBinding"),
    ("plugin", "PluginValidationPolicy"),
    ("plugin", "PortablePluginManifest"),
    ("package", "SkillIdentity"),
    ("packaging", "PackageManifestFile"),
    ("packaging", "PackageReceiptBlocker"),
    ("provider", "ProviderIdentityV2"),
    ("provider_call", "TextProviderAdapterDescriptor"),
    ("provider_execution", "ProviderExecutionBlocker"),
    ("provider_execution", "ProviderExecutionRequest"),
    ("safety", "PackageSafetyBlocker"),
    ("scorer_quality", "ScorerCalibrationAppliedPolicy"),
    ("scorer_quality", "ScorerJudgeParameters"),
    ("selected_case", "SelectedCaseJudgeEvidence"),
    ("validation", "SkillPackageFinding"),
    ("validation", "SkillPackageValidation"),
)
_NATIVE_MODEL_NAMES = (
    ("native_judge", "CodexNativeJudgeParameters"),
    ("native_matched", "NativeMatchedCalibrationReceipt"),
    ("native_matched", "NativeMatchedCalibrationTarget"),
    ("native_matched", "NativeMatchedComparisonPlan"),
    ("native_matched", "NativeMatchedLaneSpec"),
    ("native_matched", "NativeMatchedPairAssessment"),
    ("native_matched", "NativeMatchedVariantCalibrationBundle"),
    ("observed_calibration", "NativeCalibrationPlan"),
    ("observed_calibration", "NativeCalibrationReceipt"),
)


def _resolve_model_names(names: tuple[tuple[str, str], ...]) -> tuple[type[BaseModel], ...]:
    modules: dict[str, ModuleType] = {}
    models: list[type[BaseModel]] = []
    for module, name in names:
        if module not in modules:
            modules[module] = import_module(f"skills_sdk.models.{module}")
        models.append(getattr(modules[module], name))
    return tuple(models)


@lru_cache(maxsize=2)
def _input_metadata(native: bool) -> tuple[Mapping[int, type[BaseModel]], frozenset[str]]:
    """Share only SDK class metadata, keeping native and standard rules separate."""
    names = _MATCHED_MODEL_NAMES + (_NATIVE_MODEL_NAMES if native else ())
    models = _resolve_model_names(names)
    # Identity keys avoid invoking caller-controlled class hashing or equality.
    allowed = MappingProxyType({id(model): model for model in models})
    return allowed, _matched_boolean_fields(models)


def _canonical_matched_input(value: object, *, work_limit: int = 4096, native: bool = False) -> object:
    """Copy only bounded canonical members without invoking a caller serializer."""
    allowed, boolean_fields = _input_metadata(bool(native))
    return _MatchedInputCopy(allowed, boolean_fields, work_limit).visit(value, 0)


def _matched_boolean_fields(models: tuple[type[BaseModel], ...]) -> frozenset[str]:
    return frozenset(
        name
        for model in models
        for name, field_info in model.model_fields.items()
        if _boolean_annotation(field_info.annotation)
    )


def _boolean_annotation(annotation: object) -> bool:
    if annotation is bool:
        return True
    return get_origin(annotation) is Literal and all(type(item) is bool for item in get_args(annotation))


@dataclass(slots=True)
class _MatchedInputCopy:
    allowed: Mapping[int, type[BaseModel]]
    boolean_fields: frozenset[str]
    remaining: int
    active: set[int] = field(default_factory=set)

    def visit(self, item: object, depth: int) -> object:
        self.charge(depth)
        kind = type(item)
        if item is None or _primitive_kind(kind):
            return item
        if kind is datetime:
            return _timestamp_text(cast(datetime, item))
        if _portable_enum_kind(kind):
            return cast(PackageFileRole | ValidationSeverity, item).value
        return self.visit_container(item, kind, depth)

    def charge(self, depth: int) -> None:
        self.remaining -= 1
        if self.remaining < 0 or depth > 32:
            raise ValueError("matched input exceeds its nesting or work boundary")

    def visit_container(self, item: object, kind: type[object], depth: int) -> object:
        sdk_model = _known_model_kind(kind, self.allowed)
        if not sdk_model and not _canonical_container(kind):
            raise ValueError("matched input requires canonical dictionary mappings, SDK models, containers and scalars")
        identity = id(item)
        if identity in self.active:
            raise ValueError("matched input contains a cycle")
        self.active.add(identity)
        try:
            return self.copy_members(item, kind, depth + 1, sdk_model)
        finally:
            self.active.remove(identity)

    def copy_members(self, item: object, kind: type[object], depth: int, sdk_model: bool) -> object:
        if sdk_model:
            return self.visit(_raw_model_fields(cast(BaseModel, item), self.remaining), depth)
        container = cast(dict[object, object] | list[object] | tuple[object, ...], item)
        if len(container) > self.remaining:
            raise ValueError("matched input exceeds its work boundary")
        if kind is dict:
            return self.copy_mapping(cast(dict[object, object], container), depth)
        return [self.visit(member, depth) for member in container]

    def copy_mapping(self, item: dict[object, object], depth: int) -> dict[object, object]:
        _require_mapping_keys(item)
        _require_exact_booleans(item, self.boolean_fields)
        _require_unpadded_identity(item)
        return {key: self.visit(member, depth) for key, member in item.items()}


def _primitive_kind(kind: type[object]) -> bool:
    return kind is str or kind is bool or kind is int or kind is float


def _timestamp_text(item: datetime) -> str:
    if type(item.tzinfo) not in (type(None), timezone, TzInfo):
        raise ValueError("matched timestamp requires a canonical fixed timezone")
    return datetime.isoformat(item)


def _portable_enum_kind(kind: type[object]) -> bool:
    return kind is PackageFileRole or kind is ValidationSeverity


def _canonical_container(kind: type[object]) -> bool:
    return kind is dict or kind is list or kind is tuple


def _known_model_kind(kind: type[object], allowed: Mapping[int, type[BaseModel]]) -> bool:
    return allowed.get(id(kind)) is kind


def _raw_model_fields(item: BaseModel, remaining: int) -> dict[str, object]:
    fields, extras = item.__dict__, item.__pydantic_extra__
    if not _valid_storage_types(fields, extras):
        raise ValueError("matched model storage requires canonical dictionaries")
    if len(fields) > remaining or not _has_string_keys(fields):
        raise ValueError("matched model storage requires bounded string dictionary keys")
    if not _known_model_fields(item, fields, extras):
        raise ValueError("copied matched models contain unknown fields")
    return fields


def _valid_storage_types(fields: object, extras: object) -> bool:
    return type(fields) is dict and (extras is None or type(extras) is dict)


def _has_string_keys(fields: Iterable[object]) -> bool:
    return all(type(key) is str for key in fields)


def _known_model_fields(item: BaseModel, fields: dict[str, object], extras: object) -> bool:
    return all(key in type(item).model_fields for key in fields) and not extras


def _require_mapping_keys(item: dict[object, object]) -> None:
    if not _has_string_keys(item):
        raise ValueError("matched input requires string dictionary keys")


def _require_exact_booleans(item: dict[object, object], boolean_fields: frozenset[str]) -> None:
    if any(key in boolean_fields and type(member) is not bool for key, member in item.items()):
        raise ValueError("matched Boolean fields require exact Boolean values")


def _require_unpadded_identity(item: dict[object, object]) -> None:
    for key in ("package_id", "source_revision", "content_sha256", "code"):
        if key in item and not _exact_unpadded_string(item[key]):
            raise ValueError("matched identity and finding codes require canonical unpadded strings")


def _exact_unpadded_string(value: object) -> bool:
    return type(value) is str and value == value.strip()


class _MatchedContractModel(_ContractModel):
    """Revalidate matched inputs without changing observed-calibration contracts."""

    model_config = ConfigDict(revalidate_instances="always")
    _ingress_work_limit: ClassVar[int] = 4096
    _native_ingress: ClassVar[bool] = False

    @model_validator(mode="wrap")
    @classmethod
    def canonical_members(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        """Retain raw scalar types and reject custom models before Pydantic."""
        return handler(_canonical_matched_input(value, work_limit=cls._ingress_work_limit, native=cls._native_ingress))
