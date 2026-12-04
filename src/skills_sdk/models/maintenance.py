"""Platform-neutral result contracts for host and repository maintenance."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    StringConstraints,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue

from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath
from skills_sdk.models.validation import SkillPackageValidation


def _reject_blocker_code_line_breaks(value: str) -> str:
    if "\r" in value or "\n" in value:
        raise ValueError("blocker code must not contain line breaks")
    return value


MaintenanceBlockerCode = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9_]+$"),
    AfterValidator(_reject_blocker_code_line_breaks),
    Field(json_schema_extra={"not": {"pattern": r"[\r\n]"}}),
]


def _validate_artifact_name(value: str) -> str:
    if not value or value in {".", ".."} or not {"/", "\\", "\x00"}.isdisjoint(value):
        raise ValueError("artifact name must be one non-empty path component")
    return value


ArtifactName = Annotated[
    str,
    AfterValidator(_validate_artifact_name),
    Field(
        min_length=1,
        json_schema_extra={
            "pattern": r"^[^/\\]+$",
            "not": {"anyOf": [{"enum": [".", ".."]}, {"pattern": r"\u0000"}]},
        },
    ),
]


class EntrypointMaintenanceBlocker(BaseModel):
    """Stable public reason that maintenance did not complete."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    code: MaintenanceBlockerCode
    message: NonEmptyText


_EVIDENCE_TYPES = {"blocker": "object", "backup_name": "string", "recovery_name": "string"}


@dataclass(frozen=True)
class _EvidenceRule:
    required: tuple[str, ...]
    optional: tuple[str, ...]
    diagnostic: str
    schema_omits: tuple[str, ...] = ()

    def _permits(self, fields: set[str]) -> bool:
        return set(self.required) <= fields <= {*self.required, *self.optional}

    def _schema(self) -> JsonSchemaValue:
        properties = {field: self._field_schema(field) for field in _EVIDENCE_TYPES if field not in self.schema_omits}
        outcome: JsonSchemaValue = {"properties": properties}
        if self.required:
            outcome["required"] = list(self.required)
        return outcome

    def _field_schema(self, field: str) -> JsonSchemaValue:
        return {"type": self._field_type(field, _EVIDENCE_TYPES[field])}

    def _field_type(self, field: str, kind: str) -> str | list[str]:
        if field in self.required:
            return kind
        if field in self.optional:
            return [kind, "null"]
        return "null"


_PREVIEW = _EvidenceRule((), (), "preview success must not carry failure or recovery evidence")
_MAINTENANCE_EVIDENCE = {
    "matching": _PREVIEW,
    "repairable": _PREVIEW,
    "repaired": _EvidenceRule(
        ("backup_name",),
        ("recovery_name",),
        "repaired maintenance requires a backup and no blocker",
        schema_omits=("recovery_name",),
    ),
    "blocked": _EvidenceRule(
        ("blocker",), ("backup_name",), "blocked maintenance requires blocker evidence and no recovery name"
    ),
    "indeterminate": _EvidenceRule(
        ("blocker", "backup_name", "recovery_name"),
        (),
        "indeterminate maintenance requires blocker, backup, and recovery evidence",
    ),
}


def _when_status(status: str, constraints: JsonSchemaValue) -> JsonSchemaValue:
    return {"if": {"properties": {"status": {"const": status}}}, "then": constraints}


class EntrypointMaintenanceResult(BaseModel):
    """Versioned result for preview and explicitly authorized maintenance."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal["entrypoint-maintenance-result/v1"] = "entrypoint-maintenance-result/v1"
    status: Literal["matching", "repairable", "repaired", "blocked", "indeterminate"]
    blocker: EntrypointMaintenanceBlocker | None = None
    backup_name: ArtifactName | None = None
    recovery_name: ArtifactName | None = None

    @model_validator(mode="after")
    def evidence_matches_status(self) -> Self:
        rule = _MAINTENANCE_EVIDENCE[self.status]
        present = {field for field in _EVIDENCE_TYPES if getattr(self, field) is not None}
        if not rule._permits(present):
            raise ValueError(rule.diagnostic)
        return self

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: Any, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        schema = handler(core_schema)
        schema["allOf"] = [_when_status(status, rule._schema()) for status, rule in _MAINTENANCE_EVIDENCE.items()]
        return schema


class RuntimeCopyComparison(BaseModel):
    """Local comparison, not installation, activation, or admission evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal["runtime-copy-comparison/v1"] = "runtime-copy-comparison/v1"
    status: Literal["pass", "drift", "blocked"]
    source: SkillPackageValidation
    runtime: SkillPackageValidation
    different_paths: tuple[PortablePath, ...]

    @model_validator(mode="after")
    def status_matches_evidence(self) -> Self:
        for path in self.different_paths:
            require_portable_relative_path(path)
        if tuple(sorted(set(self.different_paths))) != self.different_paths:
            raise ValueError("comparison paths must be sorted and unique")
        self._validate_comparison_state()
        return self

    def _validate_comparison_state(self) -> None:
        validations_pass = self.source.status == self.runtime.status == "pass"
        if self.status == "blocked":
            if validations_pass:
                raise ValueError("blocked comparison requires failed source or runtime validation")
        else:
            self._validate_compared_copies(validations_pass)

    def _validate_compared_copies(self, validations_pass: bool) -> None:
        has_differences = bool(self.different_paths)
        if validations_pass and has_differences == (self.status == "drift"):
            return
        message = (
            "passing comparison requires passing validation and no differences"
            if self.status == "pass"
            else "drift comparison requires passing validation and differences"
        )
        raise ValueError(message)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: Any, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        schema = handler(core_schema)
        schema["allOf"] = [
            _copy_status_rule("pass", {"maxItems": 0}),
            _copy_status_rule("drift", {"minItems": 1}),
            _when_status("blocked", {"anyOf": [_failed_copy("source"), _failed_copy("runtime")]}),
        ]
        return schema


def _copy_status_rule(status: str, differences: dict[str, int]) -> JsonSchemaValue:
    return _when_status(
        status,
        {
            "properties": {
                "different_paths": differences,
                "source": {"properties": {"status": {"const": "pass"}}},
                "runtime": {"properties": {"status": {"const": "pass"}}},
            }
        },
    )


def _failed_copy(field: str) -> JsonSchemaValue:
    return {"properties": {field: {"properties": {"status": {"not": {"const": "pass"}}}}}}


class PrSweepFinding(BaseModel):
    """One actionable validation failure."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    code: NonEmptyText
    message: NonEmptyText


class PrSweepDirtyState(BaseModel):
    """Repository-relative paths reported by Git."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    staged_paths: tuple[str, ...] = ()
    unstaged_paths: tuple[str, ...] = ()
    untracked_paths: tuple[str, ...] = ()
    dirty_paths: tuple[str, ...] = ()

    @model_validator(mode="after")
    def paths_match_categories(self) -> Self:
        paths = (*self.staged_paths, *self.unstaged_paths, *self.untracked_paths, *self.dirty_paths)
        _require_pr_sweep_paths(paths, "dirty state contains a non-portable path")
        categorized = set(self.staged_paths) | set(self.unstaged_paths) | set(self.untracked_paths)
        if set(self.dirty_paths) != categorized:
            raise ValueError("dirty paths must equal the union of staged, unstaged, and untracked paths")
        return self


class PrSweepValidationResult(BaseModel):
    """Versioned result for one non-mutating PR-sweep guardrail."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal["pr-sweep-validation/v1"] = "pr-sweep-validation/v1"
    kind: Literal["recurring_findings", "dirty_closeout"]
    status: Literal["pass", "fail", "blocked"]
    findings: tuple[PrSweepFinding, ...] = ()
    dirty_state: PrSweepDirtyState | None = None
    ledgered_paths: tuple[str, ...] = ()
    unledgered_paths: tuple[str, ...] = ()

    @model_validator(mode="after")
    def findings_match_status(self) -> Self:
        if (self.status == "pass") == bool(self.findings):
            raise ValueError("passing validation requires no findings; failure requires findings")
        if self.kind == "recurring_findings":
            self._require_findings_only()
        _require_pr_sweep_paths(
            (*self.ledgered_paths, *self.unledgered_paths), "validation result contains a non-portable path"
        )
        if self.kind == "dirty_closeout":
            self._require_dirty_closeout_evidence()
        return self

    def _require_findings_only(self) -> None:
        if self.dirty_state is not None:
            raise ValueError("recurring-findings validation cannot report Git dirty state")
        if self.ledgered_paths or self.unledgered_paths:
            raise ValueError("recurring-findings validation cannot report dirty-worktree paths")

    def _require_dirty_closeout_evidence(self) -> None:
        state = self.dirty_state
        if state is not None:
            self._require_matching_dirty_ledger(state)
        elif self.status != "blocked":
            raise ValueError("non-blocked dirty closeout requires inspected Git dirty state")

    def _require_matching_dirty_ledger(self, state: PrSweepDirtyState) -> None:
        unledgered = set(state.dirty_paths) - set(self.ledgered_paths)
        if set(self.unledgered_paths) != unledgered:
            raise ValueError("unledgered paths must equal dirty paths minus ledgered paths")
        if self.status == "pass" and unledgered:
            raise ValueError("passing dirty closeout requires all dirty paths to be ledgered")


def _require_pr_sweep_paths(paths: tuple[str, ...], message: str) -> None:
    for path in paths:
        try:
            require_portable_relative_path(path)
        except ContractError as error:
            raise ValueError(message) from error


__all__ = ["EntrypointMaintenanceBlocker", "EntrypointMaintenanceResult", "RuntimeCopyComparison"]
