"""Whole-plugin supplied safety assessment bound to a complete captured candidate."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from operator import attrgetter, is_
from typing import ClassVar, Literal, Self, cast

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    field_validator,
    model_validator,
)
from pydantic_core import TzInfo

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.inventory import _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageFileRole
from skills_sdk.models.plugin import _PLUGIN_MODELS, PluginCapturedFile, PluginPackageValidation
from skills_sdk.models.pre_execution_safety import (
    SAFETY_CHECK_IDS,
    CapabilitySafetyReview,
    _checklist_payload,
    _screening_checks,
    _screening_completed,
)
from skills_sdk.models.risk import SecurityFinding, SecurityScreeningResult
from skills_sdk.models.safety import PackageSafetyEvidenceReference, PackageSafetyReviewer
from skills_sdk.models.validation import ValidationSeverity

_PLUGIN_SAFETY_MODELS: frozenset[type[BaseModel]] = frozenset(
    {
        *_PLUGIN_MODELS,
        PluginPackageValidation,
        CapabilitySafetyReview,
        SecurityFinding,
        SecurityScreeningResult,
        PackageSafetyEvidenceReference,
        PackageSafetyReviewer,
    }
)


def _canonical_input(value: object, root_model: type[BaseModel], *, work_limit: int) -> object:
    """Copy bounded canonical SDK models without invoking caller serializers."""
    visitor = _SafetyInput((*_PLUGIN_SAFETY_MODELS, root_model), work_limit)
    return visitor._visit(value, 0)


def _has_exact_type(kind: type, allowed: tuple[type, ...]) -> bool:
    return any(map(partial(is_, kind), allowed))


def _format_timestamp(item: datetime) -> str:
    if not _has_exact_type(type(item.tzinfo), (type(None), timezone, TzInfo)):
        raise ValueError("plugin safety timestamp requires a canonical fixed timezone")
    return datetime.isoformat(item)


_SafetyContainer = BaseModel | dict[str, object] | list[object] | tuple[object, ...]


@dataclass
class _SafetyInput:
    allowed: tuple[type[BaseModel], ...]
    remaining: int
    active: set[int] = field(default_factory=set)

    def _visit(self, item: object, depth: int) -> object:
        self.remaining -= 1
        if self.remaining < 0 or depth > 32:
            raise ValueError("plugin safety evidence exceeds its work or nesting bound")
        if _has_exact_type(type(item), (*self.allowed, dict, list, tuple)):
            return self._visit_container(cast(_SafetyContainer, item), depth)
        return _normalize_safety_scalar(item)

    def _visit_container(self, item: _SafetyContainer, depth: int) -> object:
        identity = id(item)
        if identity in self.active:
            raise ValueError("plugin safety evidence must not contain cycles")
        self.active.add(identity)
        try:
            return self._copy_members(item, depth + 1)
        finally:
            self.active.remove(identity)

    def _copy_members(self, item: _SafetyContainer, depth: int) -> object:
        if isinstance(item, BaseModel):
            return self._visit(_model_storage(item, self.remaining), depth)
        if len(item) > self.remaining:
            raise ValueError("plugin safety evidence exceeds its work boundary")
        if type(item) is dict:
            return self._copy_mapping(item, depth)
        return [self._visit(member, depth) for member in item]

    def _copy_mapping(self, item: dict[str, object], depth: int) -> dict[str, object]:
        if not _exact_string_keys(item):
            raise ValueError("plugin safety evidence requires exact string keys")
        _validate_authority_flags(item)
        return {key: self._visit(member, depth) for key, member in item.items()}


def _normalize_safety_scalar(item: object) -> object:
    kind = type(item)
    if _has_exact_type(kind, (type(None), str, bool, int, float)):
        return item
    if kind is datetime:
        return _format_timestamp(cast(datetime, item))
    if _has_exact_type(kind, (PackageFileRole, ValidationSeverity)):
        return cast(PackageFileRole | ValidationSeverity, item).value
    raise ValueError("plugin safety evidence requires canonical models, containers and JSON scalars")


def _exact_string_keys(values: Iterable[object]) -> bool:
    return all(type(key) is str for key in values)


def _validate_authority_flags(item: dict[str, object]) -> None:
    for key in ("mutation_performed", "review_authenticity_verified", "promotion_authorized"):
        if key in item and item[key] is not False:
            raise ValueError("plugin safety evidence cannot coerce false-only authority fields")


def _model_storage(item: BaseModel, remaining: int) -> dict[str, object]:
    fields = object.__getattribute__(item, "__dict__")
    extras = object.__getattribute__(item, "__pydantic_extra__")
    _validate_model_storage(fields, extras)
    if len(fields) > remaining or not _exact_string_keys(fields):
        raise ValueError("plugin safety model storage exceeds its bounded exact keys")
    if extras or not type(item).model_fields.keys() >= fields.keys():
        raise ValueError("copied plugin safety evidence contains unknown members")
    return fields


def _validate_model_storage(fields: object, extras: object) -> None:
    if type(fields) is not dict or (extras is not None and type(extras) is not dict):
        raise ValueError("plugin safety model storage requires canonical dictionaries")


def _required_checks(value: PluginPreExecutionSafetyEvidence) -> set[str]:
    """Derive applicable review categories from complete plugin findings and files."""
    return _screening_checks(value.screening.findings) | _resource_checks(value.validation.files)


def _resource_checks(files: tuple[PluginCapturedFile, ...]) -> set[str]:
    required: set[str] = set()
    if any(map(_is_mcp_file, files)):
        required.add("tools_and_privileges")
    if any(map(_is_script, files)):
        required.update(("filesystem_and_subprocess", "dependencies_and_binaries"))
    return required


def _is_mcp_file(item: PluginCapturedFile) -> bool:
    return item.path == "mcp.json" or item.path.endswith("/mcp.json")


def _is_script(item: PluginCapturedFile) -> bool:
    return bool(item.permission_mode & 0o111) or "scripts" in item.path.split("/")[:-1]


def _valid_timestamp(value: object) -> bool:
    if isinstance(value, datetime):
        return value.tzinfo is not None and value.utcoffset() is not None
    return type(value) is str and "T" in value.upper()


def _require_capture_identity(validation: PluginPackageValidation) -> PackageCandidateIdentity:
    candidate = validation.candidate
    if validation.status != "pass" or candidate is None or validation.mode_manifest_sha256 is None:
        raise ValueError("plugin safety evidence requires passing complete plugin validation")
    return candidate


def _screening_paths_match(screening: SecurityScreeningResult, paths: tuple[str, ...]) -> bool:
    finding_paths = {path for finding in screening.findings for path in finding.evidence_refs}
    return screening.scanned_paths == paths and finding_paths <= set(paths)


def _check_evidence_keys(evidence: tuple[PackageSafetyEvidenceReference, ...]) -> None:
    ids = set(map(attrgetter("evidence_id"), evidence))
    refs = set(map(attrgetter("ref"), evidence))
    if len(ids) != len(evidence) or len(refs) != len(evidence):
        raise ValueError("plugin safety evidence identifiers and references must be unique")


class PluginPreExecutionSafetyEvidence(_ContractModel):
    """Supplied no-issue assessment; it is neither executed nor authenticated review."""

    schema_version: Literal["plugin-pre-execution-safety-evidence/v1"] = "plugin-pre-execution-safety-evidence/v1"
    status: Literal["assessed_no_issue"] = "assessed_no_issue"
    validation: PluginPackageValidation
    screening: SecurityScreeningResult
    checklist_version: Literal["sdk-capability-checklist/v1"] = "sdk-capability-checklist/v1"
    checklist: tuple[CapabilitySafetyReview, ...]
    reviewer: PackageSafetyReviewer
    observed_at: AwareDatetime
    evidence: tuple[PackageSafetyEvidenceReference, ...] = Field(min_length=3, max_length=128)
    mutation_performed: Literal[False] = False
    review_authenticity_verified: Literal[False] = False
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 524288
    model_config = ConfigDict(revalidate_instances="always")

    @model_validator(mode="wrap")
    @classmethod
    def canonical_nested_input(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        """Reject copied, constructed, cyclic and coercible nested evidence."""
        return handler(_canonical_input(value, cls, work_limit=cls._ingress_work_limit))

    @field_validator("mutation_performed", "review_authenticity_verified", "promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        """Reject integer and truthy substitutes for non-authority flags."""
        if value is not False:
            raise ValueError("plugin safety evidence cannot claim mutation, authenticity or promotion")
        return value

    @field_validator("observed_at", mode="before")
    @classmethod
    def aware_timestamp_string(cls, value: object) -> object:
        """Accept only caller-supplied RFC3339-shaped strings at raw ingress."""
        if not _valid_timestamp(value):
            raise ValueError("plugin safety observed_at requires an aware RFC3339 string")
        return value

    @model_validator(mode="after")
    def complete_capture_is_assessed(self) -> Self:
        """Bind screening, review evidence and applicable checks to the complete plugin."""
        candidate = _require_capture_identity(self.validation)
        self._bind_screening(candidate)
        if self.reviewer.method == "metadata":
            raise ValueError("plugin safety requires a substantive supplied review method")
        self._check_evidence()
        self._check_checklist()
        return self

    def _bind_screening(self, candidate: PackageCandidateIdentity) -> None:
        paths = tuple(map(attrgetter("path"), self.validation.files))
        if (
            self.screening.candidate != candidate
            or not _screening_completed(self.screening)
            or not _screening_paths_match(self.screening, paths)
        ):
            raise ValueError("plugin safety screening must bind every captured path and finding")

    def _check_evidence(self) -> None:
        """Require unique references and the three canonical binding digests."""
        _check_evidence_keys(self.evidence)
        by_id = {item.evidence_id: item.sha256 for item in self.evidence}
        expected = self._expected_digests()
        if any(by_id.get(evidence_id) != digest for evidence_id, digest in expected.items()):
            raise ValueError("plugin safety evidence digests must bind capture, screening and checklist")

    def _expected_digests(self) -> dict[str, str]:
        checklist = {"version": self.checklist_version, "checks": _checklist_payload(self.checklist)}
        return {
            "plugin-capture": canonical_json_sha256(self.validation.model_dump(mode="json")),
            "static-screening": canonical_json_sha256(self.screening.model_dump(mode="json")),
            "capability-checklist": canonical_json_sha256(checklist),
        }

    def _check_checklist(self) -> None:
        """Require canonical ordered checks and no-issue decisions where applicable."""
        if tuple(map(attrgetter("check_id"), self.checklist)) != SAFETY_CHECK_IDS:
            raise ValueError("plugin safety checklist requires every canonical check in order")
        evidence = {item.evidence_id: item for item in self.evidence}
        required = _required_checks(self)
        for item in self.checklist:
            self._check_decision(item, evidence, required)

    def _check_decision(
        self, item: CapabilitySafetyReview, evidence: dict[str, PackageSafetyEvidenceReference], required: set[str]
    ) -> None:
        if not set(item.evidence_ids) <= evidence.keys():
            raise ValueError("plugin safety checklist must reference supplied evidence")
        if item.check_id in required and not self._has_matching_evidence(item, evidence):
            raise ValueError("applicable checks require substantive matching review evidence")

    def _has_matching_evidence(
        self, item: CapabilitySafetyReview, evidence: dict[str, PackageSafetyEvidenceReference]
    ) -> bool:
        return item.status == "reviewed_no_issue" and any(
            evidence[evidence_id].kind == self.reviewer.method for evidence_id in item.evidence_ids
        )


__all__ = ["PluginPreExecutionSafetyEvidence"]
