"""Portable, adapter-supplied runtime execution evidence contracts."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, ConfigDict, Field, StringConstraints, field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel
from skills_sdk.models.lifecycle import (
    InstallPlan,
    RuntimeIdentifier,
    RuntimeTarget,
    _PlanReference,
    lifecycle_text_is_public_safe,
)
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import BlockerCode, ReceiptId

RuntimeEvidenceIdentifier = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$"),
]
_RFC3339_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})$")


def _require_public_text(value: str, field: str) -> str:
    if not lifecycle_text_is_public_safe(value):
        raise ValueError(f"{field} must not contain credential-shaped or machine-path values")
    return value


def _require_public_path(value: str, field: str) -> str:
    require_portable_relative_path(value)
    return _require_public_text(value, field)


def _require_unique_paths(values: tuple[str, ...], field: str) -> tuple[str, ...]:
    if len(values) != len(set(values)):
        raise ValueError(f"{field} must be unique")
    return tuple(_require_public_path(value, field) for value in values)


def _require_rfc3339(value: object, field: str) -> object:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or _RFC3339_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field} must be an RFC3339 string")
    return value


def _model_sha256(value: _ContractModel) -> str:
    return canonical_json_sha256(value.model_dump(mode="json"))


class _RuntimeEvidenceContractModel(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always")


class RuntimeAdapterIdentity(_RuntimeEvidenceContractModel):
    """Secret-free identity for an external host-runtime adapter."""

    adapter_id: RuntimeEvidenceIdentifier
    adapter_version: NonEmptyText

    @field_validator("adapter_id", "adapter_version")
    @classmethod
    def identity_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "runtime adapter identity")


class RuntimeEvidenceBlocker(_RuntimeEvidenceContractModel):
    """Typed public blocker without raw logs, credentials, or host paths."""

    code: BlockerCode
    category: Literal["authorization", "policy", "adapter", "filesystem", "race", "runtime", "unknown"]
    message: NonEmptyText
    evidence_refs: tuple[PortablePath, ...] = ()

    @field_validator("code", "message")
    @classmethod
    def public_text_must_be_safe(cls, value: str) -> str:
        return _require_public_text(value, "runtime evidence blocker")

    @field_validator("evidence_refs")
    @classmethod
    def evidence_must_be_unique_and_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _require_unique_paths(values, "runtime blocker evidence refs")


class MutationRaceEvidence(_RuntimeEvidenceContractModel):
    """Digest-only observation that expected and observed host state diverged."""

    expected_lock_sha256: Sha256
    observed_lock_sha256: Sha256
    detected_at: AwareDatetime
    evidence_refs: tuple[PortablePath, ...] = Field(min_length=1)

    @field_validator("detected_at", mode="before")
    @classmethod
    def detected_at_must_be_rfc3339(cls, value: object) -> object:
        return _require_rfc3339(value, "mutation race detected_at")

    @field_validator("evidence_refs")
    @classmethod
    def evidence_must_be_unique_and_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _require_unique_paths(values, "mutation race evidence refs")

    @model_validator(mode="after")
    def digests_must_record_a_race(self) -> MutationRaceEvidence:
        if self.expected_lock_sha256 == self.observed_lock_sha256:
            raise ValueError("mutation race must record distinct expected and observed lock digests")
        return self


class _CandidateBoundRuntimeEvidence(_RuntimeEvidenceContractModel):
    candidate: PackageCandidateIdentity
    package_name: RuntimeIdentifier
    version: NonEmptyText
    package_digest: Sha256
    plan_id: _PlanReference
    plan_sha256: Sha256
    target: RuntimeTarget
    adapter: RuntimeAdapterIdentity
    observed_at: AwareDatetime
    evidence: tuple[PortablePath, ...] = Field(min_length=1)

    @field_validator("candidate", "target", mode="before")
    @classmethod
    def nested_identity_must_be_revalidated(cls, value: object) -> object:
        if isinstance(value, _ContractModel):
            return value.model_dump(mode="python")
        return value

    @field_validator("package_name", "version", "plan_id")
    @classmethod
    def identity_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "runtime evidence identity")

    @field_validator("observed_at", mode="before")
    @classmethod
    def observed_at_must_be_rfc3339(cls, value: object) -> object:
        return _require_rfc3339(value, "runtime evidence observed_at")

    @field_validator("evidence")
    @classmethod
    def evidence_must_be_unique_and_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _require_unique_paths(values, "runtime evidence paths")

    @model_validator(mode="after")
    def package_identity_must_match_candidate(self) -> _CandidateBoundRuntimeEvidence:
        if self.package_name != self.candidate.package_id:
            raise ValueError("runtime evidence package name must match candidate package_id")
        return self

    def _validate_plan_binding(self, plan: InstallPlan) -> None:
        plan = InstallPlan.model_validate(plan.model_dump(mode="json"))
        _require_planned_install(plan)
        if not _receipt_ref_matches(self.plan_id, self.plan_sha256, plan.plan_id, plan):
            raise ValueError("runtime execution evidence must bind the complete install plan")
        if self.candidate != plan.candidate or self.package_digest != plan.package_digest:
            raise ValueError("runtime execution evidence must bind the install plan candidate and digest")
        if not self._matches_plan_target(plan):
            raise ValueError("runtime execution evidence must bind the install plan package, version, and target")

    def _matches_plan_target(self, plan: InstallPlan) -> bool:
        return self.package_name == plan.package_name and self.version == plan.version and self.target == plan.target

    def _matches_candidate(self, prior: _CandidateBoundRuntimeEvidence) -> bool:
        return (
            self.candidate == prior.candidate
            and self.version == prior.version
            and self.package_digest == prior.package_digest
        )

    def _matches_plan(self, prior: _CandidateBoundRuntimeEvidence) -> bool:
        return self.plan_id == prior.plan_id and self.plan_sha256 == prior.plan_sha256 and self.target == prior.target


def _require_planned_install(plan: InstallPlan) -> None:
    if plan.status != "planned" or plan.candidate is None or plan.package_digest is None:
        raise ValueError("runtime execution evidence requires a planned install plan")


def _clear_observation(blocker: RuntimeEvidenceBlocker | None, race: MutationRaceEvidence | None) -> bool:
    return blocker is None and race is None


def _blocked_without_mutation(mutated: bool, lock: str | None, blocker: RuntimeEvidenceBlocker | None) -> bool:
    return not mutated and lock is None and blocker is not None


def _race_binds_lock(race: MutationRaceEvidence | None, expected_lock: str) -> bool:
    return race is None or race.expected_lock_sha256 == expected_lock


def _receipt_ref_matches(actual_id: str, actual_sha256: str, expected_id: str, model: _ContractModel) -> bool:
    return actual_id == expected_id and actual_sha256 == _model_sha256(model)


class InstallationResult(_CandidateBoundRuntimeEvidence):
    """Adapter-supplied apply observation; the SDK performs no installation."""

    schema_version: Literal["installation-result/v1"] = "installation-result/v1"
    receipt_id: ReceiptId
    lane: Literal["runtime_installation"]
    operation: Literal["install", "update", "no_change"]
    current_lock_sha256: Sha256
    proposed_lock_sha256: Sha256
    resulting_lock_sha256: Sha256 | None = None
    status: Literal["completed", "failed", "blocked", "indeterminate"]
    mutation_performed: bool
    blocker: RuntimeEvidenceBlocker | None = None
    race: MutationRaceEvidence | None = None

    @field_validator("receipt_id")
    @classmethod
    def receipt_id_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "installation result receipt id")

    @model_validator(mode="after")
    def status_must_match_observation(self) -> InstallationResult:
        self._validate_operation_locks()
        self._validate_status_fields()
        if self.race is not None and self.status not in {"failed", "indeterminate"}:
            raise ValueError("mutation race evidence requires failed or indeterminate installation")
        return self

    def _validate_operation_locks(self) -> None:
        identical = self.current_lock_sha256 == self.proposed_lock_sha256
        if self.operation == "no_change":
            if not identical:
                raise ValueError("no-change installation requires identical current and proposed locks")
            if self.mutation_performed:
                raise ValueError("no-change installation cannot claim mutation")
        elif identical:
            raise ValueError("install or update observation requires distinct current and proposed locks")

    def _validate_status_fields(self) -> None:
        if self.status == "completed":
            self._require_completed_installation()
        elif self.status == "blocked":
            if not _blocked_without_mutation(self.mutation_performed, self.resulting_lock_sha256, self.blocker):
                raise ValueError("blocked installation requires a blocker and cannot claim mutation")
        elif self.blocker is None:
            raise ValueError("failed or indeterminate installation requires a blocker")

    def _require_completed_installation(self) -> None:
        if self.resulting_lock_sha256 != self.proposed_lock_sha256:
            raise ValueError("completed installation must report the proposed lock as applied")
        if not _clear_observation(self.blocker, self.race):
            raise ValueError("completed installation cannot contain a blocker or race")
        if self.operation != "no_change" and not self.mutation_performed:
            raise ValueError("completed installation mutation flag must match the operation")

    def validate_against_install_plan(self, plan: InstallPlan) -> None:
        """Validate this observation against the exact non-mutating plan."""

        self._validate_plan_binding(plan)
        if self.current_lock_sha256 != plan.current_lock_sha256:
            raise ValueError("installation result must bind the plan current lock")
        if self.proposed_lock_sha256 != plan.proposed_lock_sha256:
            raise ValueError("installation result must bind the plan proposed lock")
        if self.operation != plan.operation:
            raise ValueError("installation result must bind the plan operation")
        if not _race_binds_lock(self.race, plan.current_lock_sha256):
            raise ValueError("installation race must bind the plan current lock")


class RollbackJournalEntry(_RuntimeEvidenceContractModel):
    """One portable, ordered adapter observation in a rollback journal."""

    sequence: int = Field(ge=0)
    path: PortablePath
    action: Literal["restore", "remove"]
    status: Literal["planned", "applied", "failed", "skipped"]
    before_sha256: Sha256 | None = None
    after_sha256: Sha256 | None = None
    evidence_refs: tuple[PortablePath, ...] = Field(min_length=1)

    @field_validator("path")
    @classmethod
    def path_must_be_portable(cls, value: str) -> str:
        return _require_public_path(value, "rollback journal path")

    @field_validator("evidence_refs")
    @classmethod
    def evidence_must_be_unique_and_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _require_unique_paths(values, "rollback journal evidence refs")


class RollbackJournal(_CandidateBoundRuntimeEvidence):
    """Adapter-supplied immutable rollback journal; the SDK executes no step."""

    schema_version: Literal["rollback-journal/v1"] = "rollback-journal/v1"
    journal_id: ReceiptId
    installation_result_id: ReceiptId
    installation_result_sha256: Sha256
    rollback_lock_sha256: Sha256
    entries: tuple[RollbackJournalEntry, ...] = Field(min_length=1)
    mutation_performed: bool

    @field_validator("journal_id", "installation_result_id")
    @classmethod
    def ids_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "rollback journal identity")

    @model_validator(mode="after")
    def entries_must_be_ordered_and_unique(self) -> RollbackJournal:
        self._validate_entry_order()
        applied = any(entry.status == "applied" for entry in self.entries)
        if self.mutation_performed != applied:
            raise ValueError("rollback journal mutation flag must match applied entries")
        return self

    def _validate_entry_order(self) -> None:
        sequences = tuple(entry.sequence for entry in self.entries)
        if sequences != tuple(range(len(self.entries))):
            raise ValueError("rollback journal entries must use contiguous sequence numbers")
        paths = tuple(entry.path for entry in self.entries)
        if len(paths) != len(set(paths)):
            raise ValueError("rollback journal paths must be unique")

    def validate_against_installation_result(self, result: InstallationResult) -> None:
        result = InstallationResult.model_validate(result.model_dump(mode="json"))
        if not result.mutation_performed:
            raise ValueError("rollback journal requires an installation result that performed a mutation")
        if not _receipt_ref_matches(
            self.installation_result_id, self.installation_result_sha256, result.receipt_id, result
        ):
            raise ValueError("rollback journal must bind the complete installation result")
        if not self._matches_candidate(result):
            raise ValueError("rollback journal must bind the installation candidate, version, and digest")
        self._require_installation_lineage(result)

    def _require_installation_lineage(self, result: InstallationResult) -> None:
        if not self._matches_plan(result):
            raise ValueError("rollback journal must bind the installation plan and target")
        if self.rollback_lock_sha256 != result.current_lock_sha256:
            raise ValueError("rollback journal must restore the installation current lock")


class RollbackOutcome(_CandidateBoundRuntimeEvidence):
    """Adapter-supplied rollback outcome; the SDK performs no rollback."""

    schema_version: Literal["rollback-outcome/v1"] = "rollback-outcome/v1"
    receipt_id: ReceiptId
    lane: Literal["runtime_rollback"]
    journal_id: ReceiptId
    journal_sha256: Sha256
    rollback_lock_sha256: Sha256
    resulting_lock_sha256: Sha256 | None = None
    status: Literal["rolled_back", "rollback_failed", "blocked", "indeterminate"]
    mutation_performed: bool
    blocker: RuntimeEvidenceBlocker | None = None
    race: MutationRaceEvidence | None = None

    @field_validator("receipt_id", "journal_id")
    @classmethod
    def ids_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "rollback outcome identity")

    @model_validator(mode="after")
    def status_must_match_observation(self) -> RollbackOutcome:
        if self.status == "rolled_back":
            self._require_completed_rollback()
        elif self.status == "blocked":
            if not _blocked_without_mutation(self.mutation_performed, self.resulting_lock_sha256, self.blocker):
                raise ValueError("blocked rollback requires a blocker and cannot claim mutation")
        elif self.blocker is None:
            raise ValueError("failed or indeterminate rollback requires a blocker")
        return self

    def _require_completed_rollback(self) -> None:
        if not self.mutation_performed or self.resulting_lock_sha256 != self.rollback_lock_sha256:
            raise ValueError("rolled-back outcome must bind the rollback lock")
        if not _clear_observation(self.blocker, self.race):
            raise ValueError("rolled-back outcome cannot contain blocker or race evidence")

    def validate_against_journal(self, journal: RollbackJournal) -> None:
        journal = RollbackJournal.model_validate(journal.model_dump(mode="json"))
        if self.status == "rolled_back":
            _require_applied_entries(journal)
        self._bind_journal_identity(journal)
        self._bind_rollback_lock(journal)

    def _bind_journal_identity(self, journal: RollbackJournal) -> None:
        if self.mutation_performed != journal.mutation_performed:
            raise ValueError("rollback outcome mutation state must match the journal")
        if not _receipt_ref_matches(self.journal_id, self.journal_sha256, journal.journal_id, journal):
            raise ValueError("rollback outcome must bind the complete rollback journal")
        if not self._matches_candidate(journal):
            raise ValueError("rollback outcome must bind the rollback candidate, version, and digest")
        if not self._matches_plan(journal):
            raise ValueError("rollback outcome must bind the rollback plan and target")

    def _bind_rollback_lock(self, journal: RollbackJournal) -> None:
        if self.rollback_lock_sha256 != journal.rollback_lock_sha256:
            raise ValueError("rollback outcome must bind the journal rollback lock")
        if not _race_binds_lock(self.race, journal.rollback_lock_sha256):
            raise ValueError("rollback race must bind the journal rollback lock")


def _require_applied_entries(journal: RollbackJournal) -> None:
    if not journal.mutation_performed:
        raise ValueError("rolled-back outcome requires a journal with an applied mutation")
    if any(entry.status != "applied" for entry in journal.entries):
        raise ValueError("rolled-back outcome requires every journal entry to be applied")
