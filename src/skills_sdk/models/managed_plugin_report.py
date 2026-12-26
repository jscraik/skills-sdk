"""Versioned results of the read-only managed plugin checklist."""

from itertools import chain
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BeforeValidator, ConfigDict, Field, RootModel, model_validator

from skills_sdk.core.contract_values import _require_json_value
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginSkillBinding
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


class _ChecklistFinding(_ContractModel):
    row: Annotated[Literal[1, 2, 8, 9, 10, 11], BeforeValidator(_integer)]
    code: str
    path: _ReportPath


class _MetadataFinding(_ContractModel):
    file: _ReportPath
    field: str
    code: str


class _Structure(_ContractModel):
    status: Literal["pass", "blocked"]
    findings: list[SkillPackageFinding]
    children: dict[_SkillPath, list[SkillPackageFinding]]

    @model_validator(mode="after")
    def _no_blocked_findings(self) -> Self:
        findings = chain(self.findings, chain.from_iterable(self.children.values()))
        if self.status == "pass" and any(item.severity is ValidationSeverity.BLOCKER for item in findings):
            raise ValueError("passed structure contains a blocker")
        return self


class _StructureWithErrors(_ContractModel):
    validation: _Structure
    errors: list[_ChecklistFinding]


class _MechanicalRows(_ContractModel):
    structure: _Structure | _StructureWithErrors = Field(alias="1")
    layout: list[_ChecklistFinding] | None = Field(None, alias="2")
    developer: list[_MetadataFinding] | None = Field(None, alias="3")
    skills: dict[_SkillPath, list[_MetadataFinding]] | None = Field(None, alias="4")
    archive: list[_ChecklistFinding] | None = Field(None, alias="8")
    license: list[_ChecklistFinding] | None = Field(None, alias="9")
    checks: list[_ChecklistFinding] | None = Field(None, alias="10")
    references: list[_ChecklistFinding] | None = Field(None, alias="11")


class _PassedStructure(_Structure):
    model_config = ConfigDict(
        json_schema_extra={
            "allOf": [
                {
                    "properties": {
                        "findings": {"items": {"properties": {"severity": {"const": "warning"}}}},
                        "children": {
                            "additionalProperties": {"items": {"properties": {"severity": {"const": "warning"}}}}
                        },
                    }
                }
            ]
        }
    )
    status: Literal["pass"]


class _PassedRows(_MechanicalRows):
    structure: _PassedStructure = Field(alias="1")
    layout: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="2")
    developer: Annotated[list[_MetadataFinding], Field(max_length=0)] = Field(alias="3")
    skills: Annotated[dict[_SkillPath, Annotated[list[_MetadataFinding], Field(max_length=0)]], Field(min_length=1)] = (
        Field(alias="4")
    )
    archive: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="8")
    license: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="9")
    checks: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="10")
    references: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="11")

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
            "anyOf": [{"properties": {field: {"minItems": 1}}} for field in ("missing", "unexpected", "changed")]
        }
    )
    matches: _False
    missing: list[_ReportPath]
    unexpected: list[_ReportPath]
    changed: list[_ReportPath]

    @model_validator(mode="after")
    def _has_differences(self) -> Self:
        if not (self.missing or self.unexpected or self.changed):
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

    model_config = ConfigDict(frozen=True, revalidate_instances="always")

    @model_validator(mode="before")
    @classmethod
    def _wire_input(cls, value: object) -> object:
        """Recheck the whole report, including mutable child maps inside frozen models."""
        if isinstance(value, cls):
            value = value.root
        if isinstance(value, _ReportEnvelope):
            value = value.model_dump(mode="json", by_alias=True, exclude_unset=True, warnings="error")
        return _require_json_value(value)

    def payload(self) -> dict[str, object]:
        """Preserve the v1 row keys and distinguish unassessed fields from explicit nulls."""
        verified = type(self).model_validate(self)
        return verified.model_dump(mode="json", by_alias=True, exclude_unset=True)
