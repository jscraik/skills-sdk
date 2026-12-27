"""Portable preflight contracts for source validation, risk, and screening."""

from __future__ import annotations

from collections.abc import Set
from enum import StrEnum
from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.paths import _require_inventory_paths, require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath, _ContractModel
from skills_sdk.models.package import (
    PackageCandidateIdentity,
    SkillIdentity,
    _BoundCandidate,
    _require_exact_identifiers,
)
from skills_sdk.models.packaging import BlockerCode, _BoundFiles, _require_entrypoint


class RiskSensor(_ContractModel):
    """One selected or available sensor in a candidate risk plan."""

    id: NonEmptyText
    placement: Literal["source", "schema", "static", "runtime_adapter", "external_adapter", "preview"]
    required: bool
    cost: Literal["low", "medium", "high"]
    blocking_behavior: Literal["block", "warn", "advisory", "skip_optional"]
    status: Literal["selected", "available_not_run", "skipped_optional", "blocked"]
    receipt_required: bool

    @field_validator("id", mode="before")
    @classmethod
    def id_must_be_normalized(cls, value: object) -> object:
        if isinstance(value, str) and value != value.strip():
            raise ValueError("sensor ids must already be normalized")
        return value


class RiskClassification(_ContractModel):
    """Candidate-bound risk posture with explicit sensor coverage."""

    schema_version: Literal["risk-classification/v1"] = "risk-classification/v1"
    candidate: PackageCandidateIdentity
    source_kind: Literal["docs_only", "referenced", "scripted", "external", "placeholder"]
    risk_tier: Literal["low", "medium", "high", "privileged", "published"]
    probability: Literal["low", "medium", "high", "unknown"]
    impact: Literal["low", "medium", "high", "unknown"]
    detectability: Literal["low", "medium", "high", "unknown"]
    cost: Literal["low", "medium", "high"]
    blocking_behavior: Literal["block", "warn", "advisory", "skip_optional"]
    receipt_required: bool
    sensor_ids: tuple[NonEmptyText, ...] = Field(min_length=1)
    sensors: tuple[RiskSensor, ...] = Field(min_length=1)
    acceptance_trace: tuple[NonEmptyText, ...] = Field(min_length=1)

    @field_validator("sensor_ids", mode="before")
    @classmethod
    def sensor_ids_must_be_normalized(cls, values: object) -> object:
        if isinstance(values, (list, tuple)) and any(
            isinstance(value, str) and value != value.strip() for value in values
        ):
            raise ValueError("sensor ids must already be normalized")
        return values

    @model_validator(mode="after")
    def sensors_cover_classification(self) -> RiskClassification:
        ids = tuple(sensor.id for sensor in self.sensors)
        if len(ids) != len(set(ids)):
            raise ValueError("risk sensor ids must be unique")
        if len(self.sensor_ids) != len(set(self.sensor_ids)):
            raise ValueError("sensor_ids must be unique")
        if set(self.sensor_ids) != set(ids):
            raise ValueError("sensor_ids must match the declared sensors")
        self._validate_sensor_requirements()
        return self

    def _validate_sensor_requirements(self) -> None:
        if _has_skipped_required_sensor(self.sensors):
            raise ValueError("required sensors cannot be skipped or left unrun")
        if not self.receipt_required and _has_receipt_bound_sensor(self.sensors):
            raise ValueError("selected sensors requiring receipts need a classification receipt")
        if self._elevated_without_receipt():
            raise ValueError("elevated risk tiers require a receipt")

    def _elevated_without_receipt(self) -> bool:
        return self.risk_tier in {"high", "privileged", "published"} and not self.receipt_required


def _has_skipped_required_sensor(sensors: tuple[RiskSensor, ...]) -> bool:
    return any(
        sensor.required
        and (sensor.status in {"available_not_run", "skipped_optional"} or sensor.blocking_behavior == "skip_optional")
        for sensor in sensors
    )


def _has_receipt_bound_sensor(sensors: tuple[RiskSensor, ...]) -> bool:
    return any(sensor.status == "selected" and sensor.receipt_required for sensor in sensors)


class SecurityFinding(_ContractModel):
    """Redacted finding metadata; raw secret values never enter the contract."""

    code: NonEmptyText
    category: Literal["secret", "unsafe_path", "external_service", "license", "mcp_auth", "dependency"]
    severity: Literal["info", "warning", "blocker"]
    message: NonEmptyText
    evidence_refs: tuple[PortablePath, ...] = Field(min_length=1)

    @field_validator("evidence_refs")
    @classmethod
    def evidence_refs_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            require_portable_relative_path(value)
        return values


class SecurityScreeningResult(_ContractModel):
    """Candidate-bound secret and unsafe-package screening result."""

    schema_version: Literal["security-screening/v1"] = "security-screening/v1"
    candidate: PackageCandidateIdentity
    sensor_ids: tuple[NonEmptyText, ...] = Field(min_length=1)
    status: Literal["pass", "needs_review", "blocked"]
    scanned_paths: tuple[PortablePath, ...] = Field(min_length=1)
    findings: tuple[SecurityFinding, ...] = ()
    mutation_performed: Literal[False] = False

    @field_validator("sensor_ids", mode="before")
    @classmethod
    def sensor_ids_must_be_normalized(cls, values: object) -> object:
        if isinstance(values, (list, tuple)) and any(
            isinstance(value, str) and value != value.strip() for value in values
        ):
            raise ValueError("sensor ids must already be normalized")
        return values

    @field_validator("scanned_paths")
    @classmethod
    def scanned_paths_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            require_portable_relative_path(value)
        return values

    @model_validator(mode="after")
    def status_matches_findings(self) -> SecurityScreeningResult:
        if len(self.sensor_ids) != len(set(self.sensor_ids)):
            raise ValueError("screening sensor ids must be unique")
        self._validate_screening_status()
        codes = [finding.code for finding in self.findings]
        if len(codes) != len(set(codes)):
            raise ValueError("security finding codes must be unique")
        return self

    def _validate_screening_status(self) -> None:
        severities = {finding.severity for finding in self.findings}
        match self.status:
            case "pass":
                _require_passing_screen(severities)
            case "needs_review":
                _require_reviewable_screen(severities)
            case "blocked":
                _require_blocking_screen(severities)


def _require_passing_screen(severities: Set[str]) -> None:
    if severities - {"info"}:
        raise ValueError("pass screening cannot contain warning or blocker findings")


def _require_reviewable_screen(severities: Set[str]) -> None:
    if "blocker" in severities:
        raise ValueError("needs_review screening cannot contain a blocker finding")
    if "warning" not in severities:
        raise ValueError("needs_review screening requires a warning finding")


def _require_blocking_screen(severities: Set[str]) -> None:
    if "blocker" not in severities:
        raise ValueError("blocked screening requires a blocker finding")


class ValidationSeverity(StrEnum):
    """Whether a finding blocks immutable candidate construction."""

    WARNING = "warning"
    BLOCKER = "blocker"


class SkillPackageFinding(_ContractModel):
    """One stable, evidence-bound standalone-skill finding."""

    model_config = ConfigDict(revalidate_instances="always")
    code: BlockerCode
    severity: ValidationSeverity
    message: NonEmptyText
    evidence_refs: tuple[PortablePath, ...] = ()

    @field_validator("evidence_refs")
    @classmethod
    def evidence_refs_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            require_portable_relative_path(value)
        return values


class SkillPackageValidation(_ContractModel):
    """Read-only structural result for one standalone skill candidate."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: Literal["skill-package-validation/v1"] = "skill-package-validation/v1"
    candidate: _BoundCandidate | None = None
    status: Literal["pass", "blocked"]
    identity: SkillIdentity | None = None
    files: _BoundFiles = ()
    findings: tuple[SkillPackageFinding, ...] = ()
    mutation_performed: Literal[False] = False

    @field_validator("identity", mode="before")
    @classmethod
    def exact_skill_identity(cls, value: object) -> object:
        if value is not None:
            fields = vars(value) if isinstance(value, SkillIdentity) else value
            _require_exact_identifiers(fields, ("name", "package_id"))
        return value

    @model_validator(mode="after")
    def status_matches_findings(self) -> SkillPackageValidation:
        paths = tuple(item.path for item in self.files)
        passed = self.status == "pass"
        _require_inventory_paths(paths, "intake validation files", restorable=passed)
        has_blocker = _has_validation_blocker(self.findings)
        if passed:
            self._require_passing_validation(paths, has_blocker)
        elif not has_blocker:
            raise ValueError("blocked skill validation requires at least one blocker")
        self._require_content_binding()
        return self

    def _require_content_binding(self) -> None:
        if self.candidate is None:
            return
        if self.candidate.content_sha256 != candidate_content_sha256(self.files):
            raise ValueError("intake candidate digest must match validation files")
        if self.identity is not None and self.identity.package_id != self.candidate.package_id:
            raise ValueError("skill validation identity must match the capture identity in candidate.package_id")

    def _require_passing_validation(self, paths: tuple[str, ...], has_blocker: bool) -> None:
        if has_blocker:
            raise ValueError("passing skill validation cannot contain blockers")
        if self.candidate is None or self.identity is None or not self.files:
            raise ValueError("passing skill validation requires candidate, identity, and files")
        _require_entrypoint(paths)


def _has_validation_blocker(findings: tuple[SkillPackageFinding, ...]) -> bool:
    return any(item.severity is ValidationSeverity.BLOCKER for item in findings)


__all__ = [
    "RiskClassification",
    "RiskSensor",
    "SecurityFinding",
    "SecurityScreeningResult",
    "SkillPackageFinding",
    "SkillPackageValidation",
    "ValidationSeverity",
]
