"""Portable runtime-lock and non-mutating installation-plan contracts."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, field_validator, model_validator

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.paths import (
    _require_inventory_paths,
    require_portable_relative_path,
    require_portable_restore_path,
)
from skills_sdk.models.inventory import NonEmptyText, PortablePath, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity, _BoundCandidate
from skills_sdk.models.packaging import ReceiptId, _BoundDigest
from skills_sdk.models.registry import RegistryIdentity, RegistryPreparationBlocker
from skills_sdk.models.safety import _public_text_is_redaction_safe

RuntimeIdentifier = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")]
_RuntimePackageName = Annotated[RuntimeIdentifier, StringConstraints(strip_whitespace=False, strict=True)]
# JSON Schema's end anchor can match before a final LF. Exclude whitespace explicitly.
_PlanReference = Annotated[
    ReceiptId,
    StringConstraints(strip_whitespace=False, strict=True),
    Field(json_schema_extra={"not": {"pattern": r"\s"}}),
]


def lifecycle_text_is_public_safe(value: str) -> bool:
    """Return whether lifecycle public text avoids secret and host-path shapes."""

    return _public_text_is_redaction_safe(value)


def _require_public_text(value: str, field: str) -> str:
    if not lifecycle_text_is_public_safe(value):
        raise ValueError(f"{field} must not contain credential-shaped or machine-path values")
    return value


def _require_public_portable_text(value: str, field: str) -> str:
    require_portable_relative_path(value)
    return _require_public_text(value, field)


def _plan_id(payload: object) -> str:
    return f"install-plan-{canonical_json_sha256(payload)[:24]}"


class RuntimeTarget(_ContractModel):
    """Logical destination resolved only by a future host adapter."""

    scope: Literal["user", "project"]
    target_id: RuntimeIdentifier

    @field_validator("target_id")
    @classmethod
    def target_id_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "runtime target identity")


class RuntimeFile(_ContractModel):
    """Expected package-relative file identity in an intended projection."""

    model_config = ConfigDict(revalidate_instances="always")
    path: PortablePath
    sha256: _BoundDigest

    @field_validator("path")
    @classmethod
    def path_must_be_portable(cls, value: str) -> str:
        require_portable_restore_path(value)
        return _require_public_text(value, "runtime file path")


class RuntimeLockEntry(_ContractModel):
    """One candidate-bound intended runtime package entry."""

    model_config = ConfigDict(revalidate_instances="always")
    package_name: _RuntimePackageName
    version: NonEmptyText
    candidate: _BoundCandidate
    package_digest: _BoundDigest
    registry: RegistryIdentity
    package_receipt_id: _PlanReference
    registry_preparation_receipt_id: _PlanReference
    target: RuntimeTarget
    files: tuple[RuntimeFile, ...] = Field(min_length=1)

    @field_validator("package_name", "version")
    @classmethod
    def package_identity_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "runtime package identity")

    @field_validator("package_receipt_id", "registry_preparation_receipt_id")
    @classmethod
    def receipt_identity_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "runtime receipt identity")

    @model_validator(mode="after")
    def identity_and_files_are_consistent(self) -> RuntimeLockEntry:
        if self.package_name != self.candidate.package_id:
            raise ValueError("runtime lock package name must match candidate package_id")
        _require_inventory_paths(tuple(item.path for item in self.files), "runtime lock file paths")
        if candidate_content_sha256(self.files) != self.candidate.content_sha256:
            raise ValueError("runtime lock candidate digest must match runtime files")
        return self


class RuntimeLock(_ContractModel):
    """Portable intended runtime state; a future host adapter owns persistence."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: Literal["runtime-lock/v1"] = "runtime-lock/v1"
    entries: tuple[RuntimeLockEntry, ...] = ()

    @model_validator(mode="after")
    def entries_are_unique(self) -> RuntimeLock:
        keys = tuple((entry.target.scope, entry.target.target_id, entry.package_name) for entry in self.entries)
        if len(keys) != len(set(keys)):
            raise ValueError("runtime lock entries must be unique by target and package")
        return self


class InstallPlan(_ContractModel):
    """Deterministic proposed runtime-lock transition that performs no mutation."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: Literal["install-plan/v1"] = "install-plan/v1"
    plan_id: _PlanReference
    candidate: _BoundCandidate | None = None
    package_name: _RuntimePackageName
    version: NonEmptyText
    package_digest: _BoundDigest | None = None
    package_receipt_id: _PlanReference
    status: Literal["planned", "blocked"]
    operation: Literal["install", "update", "no_change"] | None = None
    target: RuntimeTarget
    registry: RegistryIdentity
    registry_preparation_receipt_id: _PlanReference
    registry_input_receipt_id: _PlanReference
    current_lock_sha256: _BoundDigest
    rollback_lock_sha256: _BoundDigest
    proposed_lock_sha256: _BoundDigest | None = None
    proposed_entry: RuntimeLockEntry | None = None
    evidence: tuple[PortablePath, ...] = Field(min_length=1)
    blocker: RegistryPreparationBlocker | None = None
    mutation_performed: Literal[False] = False

    @field_validator("package_name", "version")
    @classmethod
    def package_identity_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "install plan package identity")

    @field_validator(
        "package_receipt_id",
        "registry_preparation_receipt_id",
        "registry_input_receipt_id",
    )
    @classmethod
    def receipt_identity_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "install plan receipt identity")

    @field_validator("evidence")
    @classmethod
    def evidence_must_be_unique_and_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("install plan evidence paths must be unique")
        return tuple(_require_public_portable_text(value, "install plan evidence") for value in values)

    @model_validator(mode="after")
    def status_matches_transition(self) -> InstallPlan:
        if self.rollback_lock_sha256 != self.current_lock_sha256:
            raise ValueError("install plan rollback identity must match the current lock")
        if self.status == "planned":
            if self.registry_input_receipt_id != self.package_receipt_id:
                raise ValueError("planned install registry input must match the package receipt")
            self._validate_planned_state()
        else:
            self._validate_blocked_state()
        if self.plan_id != _plan_id(self._identity_payload()):
            raise ValueError("install plan id must bind the complete emitted plan identity")
        return self

    def _validate_blocked_state(self) -> None:
        if self._has_transition():
            raise ValueError("blocked install plan cannot claim a proposed transition")
        if self.blocker is None:
            raise ValueError("blocked install plan requires a blocker")
        if self.candidate is not None and self.package_name != self.candidate.package_id:
            raise ValueError("blocked install plan package name must match candidate package_id")
        _require_portable_blocker(self.blocker)

    def _has_transition(self) -> bool:
        return self.operation is not None or self.proposed_lock_sha256 is not None or self.proposed_entry is not None

    def _identity_payload(self) -> dict[str, object]:
        payload = self._common_identity()
        payload["evidence"] = self.evidence
        if self.status == "planned":
            payload.update(
                operation=self.operation,
                proposed_lock_sha256=self.proposed_lock_sha256,
                proposed_entry=self.proposed_entry.model_dump(mode="json") if self.proposed_entry else None,
            )
        else:
            payload["blocker"] = self.blocker.model_dump(mode="json") if self.blocker else None
        return payload

    def _common_identity(self) -> dict[str, object]:
        return {
            "candidate": self.candidate.model_dump(mode="json") if self.candidate else None,
            "package_name": self.package_name,
            "version": self.version,
            "package_digest": self.package_digest,
            "package_receipt_id": self.package_receipt_id,
            "registry": self.registry.model_dump(mode="json"),
            "registry_preparation_receipt_id": self.registry_preparation_receipt_id,
            "registry_input_receipt_id": self.registry_input_receipt_id,
            "current_lock_sha256": self.current_lock_sha256,
            "rollback_lock_sha256": self.rollback_lock_sha256,
            "target": self.target.model_dump(mode="json"),
            "status": self.status,
        }

    def _validate_planned_state(self) -> None:
        if self.candidate is None or self.package_digest is None:
            raise ValueError("planned install requires candidate and package digest")
        if not self._has_complete_transition():
            raise ValueError("planned install requires operation, proposed lock, and entry")
        assert self.proposed_entry is not None
        self._validate_entry_identity(self.proposed_entry, self.candidate)
        self._validate_entry_provenance(self.proposed_entry)
        if self.blocker is not None:
            raise ValueError("planned install cannot contain a blocker")
        self._validate_transition_digests()

    def _has_complete_transition(self) -> bool:
        return self.operation is not None and self.proposed_lock_sha256 is not None and self.proposed_entry is not None

    def _validate_entry_identity(self, entry: RuntimeLockEntry, candidate: PackageCandidateIdentity) -> None:
        if entry.candidate != candidate or entry.target != self.target:
            raise ValueError("install plan and runtime entry must bind the same candidate and target")
        if entry.package_digest != self.package_digest:
            raise ValueError("install plan and runtime entry must bind the same package digest")
        if not self.package_name == entry.package_name == candidate.package_id:
            raise ValueError("install plan and runtime entry must bind the same package name")

    def _validate_entry_provenance(self, entry: RuntimeLockEntry) -> None:
        if entry.version != self.version:
            raise ValueError("install plan and runtime entry must bind the same version")
        if entry.package_receipt_id != self.package_receipt_id:
            raise ValueError("install plan and runtime entry must bind the same package receipt")
        if entry.registry_preparation_receipt_id != self.registry_preparation_receipt_id:
            raise ValueError("install plan and runtime entry must bind the same registry preparation receipt")
        if entry.registry != self.registry:
            raise ValueError("install plan and runtime entry must bind the same registry")

    def _validate_transition_digests(self) -> None:
        unchanged = self.current_lock_sha256 == self.proposed_lock_sha256
        if self.operation == "no_change" and not unchanged:
            raise ValueError("no-change install plan requires identical current and proposed lock identities")
        if self.operation in {"install", "update"} and unchanged:
            raise ValueError("install or update plan requires distinct current and proposed lock identities")


def _require_portable_blocker(blocker: RegistryPreparationBlocker) -> None:
    if not all(
        lifecycle_text_is_public_safe(value) for value in (blocker.code, blocker.message, *blocker.evidence_refs)
    ):
        raise ValueError("install plan blocker must not contain credential-shaped or machine-path values")


__all__ = [
    "InstallPlan",
    "RuntimeFile",
    "RuntimeLock",
    "RuntimeLockEntry",
    "RuntimeTarget",
    "lifecycle_text_is_public_safe",
]
