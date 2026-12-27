"""Versioned results of the read-only managed plugin checklist."""

from itertools import chain
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BeforeValidator, ConfigDict, Field, JsonValue, RootModel, model_validator

from skills_sdk.core.contract_values import _require_json_value
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginSkillBinding
from skills_sdk.models.plugin_quality_envelope import _safe_text_members
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity


def _portable_location(value: str) -> str:
    require_portable_relative_path(value)
    return value


_ReportPath = Annotated[PortablePath, AfterValidator(_portable_location)]
_SkillPath = Annotated[PortablePath, AfterValidator(PluginSkillBinding.direct_skill)]


def _boolean(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("expected a JSON boolean")
    return value


def _integer(value: object) -> int:
    if type(value) is not int:
        raise ValueError("expected a JSON integer")
    return value


# Literal alone treats 0 and 1 as equal to JSON false and true.
_False = Annotated[Literal[False], BeforeValidator(_boolean)]
_True = Annotated[Literal[True], BeforeValidator(_boolean)]


class _ChecklistFinding[Row: int](_ContractModel):
    row: Annotated[Row, BeforeValidator(_integer)]
    code: str
    path: _ReportPath


class _MetadataFinding(_ContractModel):
    file: _ReportPath
    field: str
    code: str


_WARNING_ITEMS: dict[str, JsonValue] = {"items": {"properties": {"severity": {"const": "warning"}}}}
_NO_BLOCKERS: dict[str, JsonValue] = {
    "properties": {
        "findings": _WARNING_ITEMS,
        "children": {"additionalProperties": _WARNING_ITEMS},
    }
}


class _Structure(_ContractModel):
    model_config = ConfigDict(
        json_schema_extra={
            "if": {"properties": {"status": {"const": "pass"}}},
            "then": _NO_BLOCKERS,
            "else": {"not": _NO_BLOCKERS},
        }
    )
    status: Literal["pass", "blocked"]
    findings: list[SkillPackageFinding]
    children: dict[_SkillPath, list[SkillPackageFinding]]

    @model_validator(mode="after")
    def _status_matches_findings(self) -> Self:
        findings = chain(self.findings, chain.from_iterable(self.children.values()))
        blocked = any(item.severity is ValidationSeverity.BLOCKER for item in findings)
        if (self.status == "blocked") != blocked:
            raise ValueError("structure status must agree with blocker findings")
        return self


class _StructureWithErrors(_ContractModel):
    validation: _Structure
    errors: list[_ChecklistFinding[Literal[1]]]


class _MechanicalRows(_ContractModel):
    structure: _Structure | _StructureWithErrors = Field(alias="1")
    layout: list[_ChecklistFinding[Literal[2]]] | None = Field(None, alias="2")
    developer: list[_MetadataFinding] | None = Field(None, alias="3")
    skills: dict[_SkillPath, list[_MetadataFinding]] | None = Field(None, alias="4")
    archive: list[_ChecklistFinding[Literal[8]]] | None = Field(None, alias="8")
    license: list[_ChecklistFinding[Literal[9]]] | None = Field(None, alias="9")
    checks: list[_ChecklistFinding[Literal[10]]] | None = Field(None, alias="10")
    references: list[_ChecklistFinding[Literal[11]]] | None = Field(None, alias="11")


class _PassedStructure(_Structure):
    status: Literal["pass"]


class _PassedRows(_MechanicalRows):
    structure: _PassedStructure = Field(alias="1")
    layout: Annotated[list[_ChecklistFinding[Literal[2]]], Field(max_length=0)] = Field(alias="2")
    developer: Annotated[list[_MetadataFinding], Field(max_length=0)] = Field(alias="3")
    skills: Annotated[dict[_SkillPath, Annotated[list[_MetadataFinding], Field(max_length=0)]], Field(min_length=1)] = (
        Field(alias="4")
    )
    archive: Annotated[list[_ChecklistFinding[Literal[8]]], Field(max_length=0)] = Field(alias="8")
    license: Annotated[list[_ChecklistFinding[Literal[9]]], Field(max_length=0)] = Field(alias="9")
    checks: Annotated[list[_ChecklistFinding[Literal[10]]], Field(max_length=0)] = Field(alias="10")
    references: Annotated[list[_ChecklistFinding[Literal[11]]], Field(max_length=0)] = Field(alias="11")

    @model_validator(mode="after")
    def _complete_child_coverage(self) -> Self:
        if self.skills.keys() != self.structure.children.keys():
            raise ValueError("metadata must cover exactly the validated children")
        return self


class _DeliveryMatch(_ContractModel):
    matches: _True
    missing: Annotated[list[_ReportPath], Field(max_length=0)]
    unexpected: Annotated[list[_ReportPath], Field(max_length=0)]
    changed: Annotated[list[_ReportPath], Field(max_length=0)]


class _DeliveryMismatch(_ContractModel):
    model_config = ConfigDict(
        json_schema_extra={
            "anyOf": [
                {"required": ["root_mode_changed"], "properties": {"root_mode_changed": {"const": True}}},
                {"properties": {"missing": {"minItems": 1}}},
                {"properties": {"unexpected": {"minItems": 1}}},
                {"properties": {"changed": {"minItems": 1}}},
            ]
        }
    )
    matches: _False
    missing: list[_ReportPath]
    unexpected: list[_ReportPath]
    changed: list[_ReportPath]
    root_mode_changed: _True | _False = False

    @model_validator(mode="after")
    def _has_differences(self) -> Self:
        if not (self.root_mode_changed or self.missing or self.unexpected or self.changed):
            raise ValueError("delivery mismatch requires at least one difference")
        return self


class _DeliveryError(_ContractModel):
    matches: _False
    error: Literal["delivered_copy_unreadable", "delivered_copy_is_source"]


class _Outstanding(_ContractModel):
    presentation: NonEmptyText = Field(alias="5")
    quality: NonEmptyText = Field(alias="6")
    disclosure: NonEmptyText = Field(alias="7")
    archive: NonEmptyText = Field(alias="8")
    license: NonEmptyText = Field(alias="9")
    reading: NonEmptyText = Field(alias="11")


class _ReportEnvelope(_ContractModel):
    format_version: Annotated[Literal[1], BeforeValidator(_integer)]
    staging_ready: _False
    outstanding: _Outstanding


class _Inspection(_ReportEnvelope):
    candidate: PackageCandidateIdentity | None
    mode_manifest_sha256: Sha256 | None
    reference_words: dict[_ReportPath, Annotated[int, Field(ge=0, strict=True)] | None]


class _Passed(_Inspection):
    status: Literal["pass"]
    candidate: PackageCandidateIdentity
    mode_manifest_sha256: Sha256
    mechanical: _PassedRows
    delivery: _DeliveryMatch | None = None


class _Blocked(_Inspection):
    status: Literal["blocked"]
    mechanical: _MechanicalRows
    delivery: _DeliveryMatch | _DeliveryMismatch | _DeliveryError | None = None


class _EmptyRows(_ContractModel):
    pass


class _CaptureError(_ReportEnvelope):
    status: Literal["blocked"]
    error: Literal["source_changed", "invalid_profile_or_unsafe_capture"]
    mechanical: _EmptyRows


class ManagedPluginReport(RootModel[_Passed | _Blocked | _CaptureError]):
    """Mechanical report for the managed plugin CLI, including blocked outcomes."""

    model_config = ConfigDict(frozen=True, revalidate_instances="always", hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def _wire_input(cls, value: object) -> object:
        """Recheck the whole report, including mutable child maps inside frozen models."""
        if isinstance(value, cls):
            value = value.root
        if isinstance(value, _ReportEnvelope):
            value = value.model_dump(mode="json", by_alias=True, exclude_unset=True, warnings="error")
        payload = _require_json_value(value)
        if not _safe_text_members(payload):
            raise ValueError("report keys and values must be safe to disclose")
        return payload

    def payload(self) -> dict[str, object]:
        """Preserve the v1 row keys and distinguish unassessed fields from explicit nulls."""
        verified = type(self).model_validate(self)
        return verified.model_dump(mode="json", by_alias=True, exclude_unset=True)
