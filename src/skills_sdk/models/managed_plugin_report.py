"""Versioned results of the read-only managed plugin checklist."""

import json
from itertools import chain
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, ConfigDict, Field, RootModel, model_validator

from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity


def _portable_location(value: str) -> str:
    require_portable_relative_path(value)
    return value


_ReportPath = Annotated[PortablePath, AfterValidator(_portable_location)]


class _ChecklistFinding(_ContractModel):
    row: Literal[1, 2, 8, 9, 10, 11]
    code: str
    path: _ReportPath


class _MetadataFinding(_ContractModel):
    file: _ReportPath
    field: str
    code: str


class _Structure(_ContractModel):
    status: Literal["pass", "blocked"]
    findings: list[SkillPackageFinding]
    children: dict[PortablePath, list[SkillPackageFinding]]


class _StructureWithErrors(_ContractModel):
    validation: _Structure
    errors: list[_ChecklistFinding]


class _MechanicalRows(_ContractModel):
    structure: _Structure | _StructureWithErrors = Field(alias="1")
    layout: list[_ChecklistFinding] | None = Field(None, alias="2")
    developer: list[_MetadataFinding] | None = Field(None, alias="3")
    skills: dict[PortablePath, list[_MetadataFinding]] | None = Field(None, alias="4")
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

    @model_validator(mode="after")
    def _no_blocked_findings(self) -> Self:
        findings = chain(self.findings, chain.from_iterable(self.children.values()))
        if any(item.severity is ValidationSeverity.BLOCKER for item in findings):
            raise ValueError("passed structure contains a blocker")
        return self


class _PassedRows(_MechanicalRows):
    structure: _PassedStructure = Field(alias="1")
    layout: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="2")
    developer: Annotated[list[_MetadataFinding], Field(max_length=0)] = Field(alias="3")
    skills: Annotated[
        dict[PortablePath, Annotated[list[_MetadataFinding], Field(max_length=0)]], Field(min_length=1)
    ] = Field(alias="4")
    archive: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="8")
    license: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="9")
    checks: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="10")
    references: Annotated[list[_ChecklistFinding], Field(max_length=0)] = Field(alias="11")


class _DeliveryMatch(_ContractModel):
    matches: Literal[True]
    missing: Annotated[list[PortablePath], Field(max_length=0)]
    unexpected: Annotated[list[PortablePath], Field(max_length=0)]
    changed: Annotated[list[PortablePath], Field(max_length=0)]


class _DeliveryMismatch(_ContractModel):
    model_config = ConfigDict(
        json_schema_extra={
            "anyOf": [{"properties": {field: {"minItems": 1}}} for field in ("missing", "unexpected", "changed")]
        }
    )
    matches: Literal[False]
    missing: list[PortablePath]
    unexpected: list[PortablePath]
    changed: list[PortablePath]

    @model_validator(mode="after")
    def _has_differences(self) -> Self:
        if not (self.missing or self.unexpected or self.changed):
            raise ValueError("delivery mismatch requires at least one difference")
        return self


class _DeliveryError(_ContractModel):
    matches: Literal[False]
    error: Literal["delivered_copy_unreadable"]


class _Outstanding(_ContractModel):
    presentation: str = Field(alias="5")
    quality: str = Field(alias="6")
    disclosure: str = Field(alias="7")
    archive: str = Field(alias="8")
    license: str = Field(alias="9")
    reading: str = Field(alias="11")


class _ReportEnvelope(_ContractModel):
    format_version: Literal[1]
    staging_ready: Literal[False]
    outstanding: _Outstanding


class _Inspection(_ReportEnvelope):
    candidate: PackageCandidateIdentity | None
    mode_manifest_sha256: Sha256 | None
    reference_words: dict[PortablePath, Annotated[int, Field(ge=0)] | None]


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


def encode_managed_plugin_report(report: dict[str, object]) -> str:
    """Validate the exact JSON payload while preserving its established representation."""
    output = json.dumps(report, sort_keys=True)
    ManagedPluginReport.model_validate_json(output)
    return output
