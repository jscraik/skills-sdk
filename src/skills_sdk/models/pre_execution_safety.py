"""Portable actual-artifact input for the pre-execution safety binding check."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from operator import attrgetter
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.inventory import NonEmptyText, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import (
    PackageManifest,
    PackageManifestFile,
    PackageManifestProvenance,
    PackageReceiptBlocker,
    PackageReceiptV2,
    _require_integer_file_size,
)
from skills_sdk.models.risk import SecurityFinding, SecurityScreeningResult
from skills_sdk.models.safety import (
    PackageSafetyBlocker,
    PackageSafetyEvidenceReceipt,
    PackageSafetyEvidenceReference,
    PackageSafetyFinding,
    PackageSafetyReviewer,
    SafetyEvidenceId,
    _public_text_is_redaction_safe,
)

SafetyCheckId = Literal[
    "content_and_injection",
    "secrets_and_privacy",
    "filesystem_and_subprocess",
    "network_and_external_writes",
    "dependencies_and_binaries",
    "tools_and_privileges",
]
SAFETY_CHECK_IDS: tuple[SafetyCheckId, ...] = (
    "content_and_injection",
    "secrets_and_privacy",
    "filesystem_and_subprocess",
    "network_and_external_writes",
    "dependencies_and_binaries",
    "tools_and_privileges",
)


class CapabilitySafetyReview(_ContractModel):
    """One explicit review outcome or explained non-applicability decision."""

    model_config = ConfigDict(revalidate_instances="always")

    check_id: SafetyCheckId
    status: Literal["reviewed_no_issue", "not_applicable"]
    rationale: NonEmptyText
    evidence_ids: tuple[SafetyEvidenceId, ...] = Field(min_length=1)

    @model_validator(mode="wrap")
    @classmethod
    def copied_models_must_be_revalidated(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        return handler(_canonical_nested_input(value))

    @field_validator("rationale")
    @classmethod
    def rationale_must_be_public(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("checklist rationale must not be blank")
        if not _public_text_is_redaction_safe(value):
            raise ValueError("checklist rationale must not contain private values")
        return value

    @field_validator("evidence_ids")
    @classmethod
    def evidence_ids_must_be_unique(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("checklist evidence ids must be unique")
        return values


class PreExecutionSafetyEvidence(_ContractModel):
    """Actual upstream and review artifacts, never an ID-only admission flag."""

    model_config = ConfigDict(revalidate_instances="always")

    schema_version: Literal["pre-execution-safety-evidence/v1"] = "pre-execution-safety-evidence/v1"
    package_receipt: PackageReceiptV2
    safety_receipt: PackageSafetyEvidenceReceipt
    screening: SecurityScreeningResult
    checklist_version: Literal["sdk-capability-checklist/v1"] = "sdk-capability-checklist/v1"
    checklist: tuple[CapabilitySafetyReview, ...]

    @model_validator(mode="wrap")
    @classmethod
    def actual_artifacts_must_be_revalidated(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        return handler(_canonical_nested_input(value))

    @model_validator(mode="after")
    def upstream_and_review_must_bind(self) -> "PreExecutionSafetyEvidence":
        self.safety_receipt.validate_against_package_receipt(self.package_receipt)
        self._check_screening()
        self._check_review_bindings()
        return self

    def _check_screening(self) -> None:
        manifest = self.package_receipt.manifest
        if manifest is None or self.screening.candidate != self.package_receipt.candidate:
            raise ValueError("screening must bind the built package")
        if self.screening.scanned_paths != tuple(map(attrgetter("path"), manifest.files)):
            raise ValueError("screening must capture every manifested file in order")
        if not _screening_completed(self.screening):
            raise ValueError("execution requires the supported completed static screening")

    def _check_review_bindings(self) -> None:
        if tuple(map(attrgetter("check_id"), self.checklist)) != SAFETY_CHECK_IDS:
            raise ValueError("checklist must contain each canonical check exactly once in order")
        evidence = {item.evidence_id: item.sha256 for item in self.safety_receipt.evidence}
        self._check_evidence_digests(evidence)
        required = _required_checks(self)
        for item in self.checklist:
            _check_decision(item, evidence, required)

    def _check_evidence_digests(self, evidence: dict[str, str]) -> None:
        checklist = {"version": self.checklist_version, "checks": _checklist_payload(self.checklist)}
        bindings = {
            "static-screening": canonical_json_sha256(self.screening.model_dump(mode="json")),
            "capability-checklist": canonical_json_sha256(checklist),
        }
        if any(evidence.get(key) != digest for key, digest in bindings.items()):
            raise ValueError("safety review must retain the actual screening and checklist digests")


def _screening_completed(screening: SecurityScreeningResult) -> bool:
    return screening.sensor_ids == ("sdk-static-signature-v1",) and screening.status != "blocked"


def _check_decision(item: CapabilitySafetyReview, evidence: dict[str, str], required: set[str]) -> None:
    if not set(item.evidence_ids) <= evidence.keys():
        raise ValueError("each checklist outcome must retain supplied review evidence")
    if item.check_id in required and item.status != "reviewed_no_issue":
        raise ValueError("applicable checks cannot be marked not applicable")


def _required_checks(value: PreExecutionSafetyEvidence) -> set[str]:
    required = _screening_checks(value.screening.findings)
    manifest = value.package_receipt.manifest
    assert manifest is not None
    if any(item.role == "script" for item in manifest.files):
        required.update({"filesystem_and_subprocess", "dependencies_and_binaries"})
    return required


def _screening_checks(findings: tuple[SecurityFinding, ...]) -> set[str]:
    required = {"content_and_injection", "secrets_and_privacy"}
    categories = set(map(attrgetter("category"), findings))
    codes = set(map(attrgetter("code"), findings))
    required.update(_category_checks(categories))
    if codes & {"executable_source_capability", "pipe_to_shell_download"}:
        required.add("filesystem_and_subprocess")
    if "system_service_modification" in codes:
        required.add("tools_and_privileges")
    return required


def _category_checks(categories: set[str]) -> set[str]:
    checks = {
        "external_service": "network_and_external_writes",
        "dependency": "dependencies_and_binaries",
        "unsafe_path": "filesystem_and_subprocess",
        "mcp_auth": "tools_and_privileges",
    }
    return {check for category, check in checks.items() if category in categories}


def _checklist_payload(checklist: tuple[CapabilitySafetyReview, ...]) -> list[dict[str, object]]:
    return [item.model_dump(mode="json") for item in checklist]


_CANONICAL_EVIDENCE_MODELS = frozenset(
    {
        CapabilitySafetyReview,
        PreExecutionSafetyEvidence,
        PackageCandidateIdentity,
        PackageManifest,
        PackageManifestFile,
        PackageManifestProvenance,
        PackageReceiptBlocker,
        PackageReceiptV2,
        PackageSafetyBlocker,
        PackageSafetyEvidenceReceipt,
        PackageSafetyEvidenceReference,
        PackageSafetyFinding,
        PackageSafetyReviewer,
        SecurityFinding,
        SecurityScreeningResult,
    }
)


def _canonical_nested_input(value: object) -> object:
    """Bound mixed nested inputs without dropping copied fields or validators."""
    return _EvidenceInput()._visit(value, 0)


@dataclass
class _EvidenceInput:
    remaining: int = 131072
    active: set[int] = field(default_factory=set)

    def _visit(self, item: object, depth: int) -> object:
        self.remaining -= 1
        if self.remaining < 0 or depth > 32:
            raise ValueError("pre-execution evidence exceeds its work or nesting bound")
        if isinstance(item, (bytes, bytearray, memoryview)):
            raise ValueError("pre-execution evidence must not coerce byte strings")
        if not isinstance(item, (BaseModel, Mapping, list, tuple)):
            return item
        return self._visit_container(item, depth + 1)

    def _visit_container(self, item: BaseModel | Mapping | list | tuple, depth: int) -> object:
        identity = id(item)
        if identity in self.active:
            raise ValueError("pre-execution evidence must not contain cycles")
        self.active.add(identity)
        try:
            return self._copy_members(item, depth)
        finally:
            self.active.remove(identity)

    def _copy_members(self, item: BaseModel | Mapping | list | tuple, depth: int) -> object:
        if isinstance(item, BaseModel):
            return self._copy_model(item, depth)
        if isinstance(item, Mapping):
            return self._copy_mapping(item, depth)
        return [self._visit(member, depth) for member in item]

    def _copy_model(self, item: BaseModel, depth: int) -> object:
        if type(item) not in _CANONICAL_EVIDENCE_MODELS:
            raise ValueError("pre-execution evidence requires canonical SDK model classes")
        if set(item.__dict__) - set(type(item).model_fields) or item.__pydantic_extra__:
            raise ValueError("copied pre-execution evidence contains unknown members")
        # Audit raw members before serialization to retain the validation of
        # copied fields and then keep the contract's JSON scalar forms.
        self._visit(item.__dict__, depth)
        return self._visit(item.model_dump(mode="json"), depth)

    def _copy_mapping(self, item: Mapping, depth: int) -> dict[str, object]:
        _validate_mapping(item)
        return {key: self._visit(member, depth) for key, member in item.items()}


def _validate_mapping(item: Mapping) -> None:
    _require_integer_file_size(item)
    if any(type(key) is not str for key in item):
        raise ValueError("pre-execution evidence requires string dictionary keys")
    if "mutation_performed" in item and item["mutation_performed"] is not False:
        raise ValueError("pre-execution evidence cannot coerce mutation constants")
