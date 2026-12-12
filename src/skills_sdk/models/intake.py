"""Executable package intake and normalization contracts."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Annotated, Generic, Literal, cast

from pydantic import ConfigDict, Field, JsonValue, field_validator, model_validator
from typing_extensions import TypeVar

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.core.schema_registry import MAX_JSON_NESTING_DEPTH
from skills_sdk.models.inventory import (
    GitRevision,
    NonEmptyText,
    PortablePath,
    _ContractModel,
    _literal_field,
    _model_field,
)
from skills_sdk.models.package import (
    ArchivePackageSource,
    ArchiveSourceProvenance,
    IntakeChecks,
    IntakeDecision,
    IntakeDecisionStatus,
    NormalizedPackage,
    NormalizedPackageV2,
    NormalizedPackageV3,
    PackageCandidateIdentity,
    PackageLifecycleState,
    PackageOwner,
    PackageSource,
    PackageSourceKind,
    SavedReleasePackageSource,
    SavedReleaseProvenance,
)
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity

_SkillPackageIntakeReceiptVersions = Literal[
    "skill-package-intake/v1", "skill-package-intake/v2", "skill-package-intake/v3"
]
_SkillPackageIntakeContextV2Versions = Literal["skill-package-intake-context/v2", "skill-package-intake-context/v3"]

_CHECK_BLOCKERS = {
    "identity": "identity_unconfirmed",
    "provenance": "provenance_unconfirmed",
    "rights": "rights_unconfirmed",
    "owner_unchanged": "owner_decision_required",
}
_REPOSITORY_SLUG_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*"
_OWNER_PRIVATE_PATTERN = (
    r"(?:^|[^A-Za-z0-9])(?:[aA][iI][zZ][aA][A-Za-z0-9_-]{35}|[aA][kK][iI][aA][A-Za-z0-9]{16}|"
    r"[bB][eE][aA][rR][eE][rR]\s+\S+|"
    r"[gG][hH][pP]_|[gG][iI][tT][hH][uU][bB]_[pP][aA][tT]_|[hH][fF]_|[sS][kK]-|[xX][oO][xX][bBpP]-|"
    r"(?:[aA][pP][iI][_-]?[kK][eE][yY]|[tT][oO][kK][eE][nN]|[sS][eE][cC][rR][eE][tT]|"
    r"[pP][aA][sS][sS][wW][oO][rR][dD]|[cC][rR][eE][dD][eE][nN][tT][iI][aA][lL])[\"']?\s*[:=])|"
    r"-----BEGIN[ A-Z]* PRIVATE KEY-----|[A-Za-z][A-Za-z0-9+.-]*://[^/\s]*@|"
    r"[fF][iI][lL][eE]://|(?:^|[\s(=:\"'])(?:/(?!/)[^\s]|[A-Za-z]:[\\/])|\\\\|"
    r"~[\\/]|\$(?:\{)?(?:HOME|USER|USERPROFILE)(?:\})?[\\/]|%(?:HOME|USER|USERPROFILE)%[\\/]"
)
_OWNER_TEXT_SCHEMA: dict[str, JsonValue] = {"type": "string", "not": {"pattern": _OWNER_PRIVATE_PATTERN}}
_OWNER_PUBLIC_SCHEMA: dict[str, JsonValue] = {
    "properties": {
        "owner": _OWNER_TEXT_SCHEMA,
        "maintainer": _OWNER_TEXT_SCHEMA,
        "rights": {"properties": {"license": _OWNER_TEXT_SCHEMA}},
    }
}


def _intake_evidence_data(value: object, active: set[int] | None = None, depth: int = 0) -> object:
    """Expose nested typed evidence to the intake field validators again."""
    if depth > MAX_JSON_NESTING_DEPTH:
        raise ValueError("intake evidence exceeds the maximum JSON nesting depth")
    if isinstance(value, (_ContractModel, Mapping, list, tuple)):
        return _intake_collection_data(value, active if active is not None else set(), depth + 1)
    return _intake_scalar(value)


def _intake_scalar(value: object) -> object:
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        raise ValueError("intake evidence sequences must be lists or tuples")
    return value


def _intake_collection_data(
    value: _ContractModel | Mapping[object, object] | list[object] | tuple[object, ...], active: set[int], depth: int
) -> object:
    identity = id(value)
    if identity in active:
        raise ValueError("intake evidence cannot contain cyclic containers")
    active.add(identity)
    try:
        return _copy_intake_collection(value, active, depth)
    finally:
        active.remove(identity)


def _copy_intake_collection(
    value: _ContractModel | Mapping[object, object] | list[object] | tuple[object, ...], active: set[int], depth: int
) -> object:
    if isinstance(value, _ContractModel):
        value = dict(value)
    if isinstance(value, Mapping):
        return {key: _intake_evidence_data(item, active, depth) for key, item in value.items()}
    return tuple(_intake_evidence_data(item, active, depth) for item in value)


def build_intake_decision(
    candidate: PackageCandidateIdentity,
    checks: IntakeChecks,
    *,
    additional_blocker_codes: tuple[str, ...] = (),
) -> IntakeDecision:
    """Project an intake decision deterministically from its persisted evidence."""

    candidate = PackageCandidateIdentity.model_validate(_intake_evidence_data(candidate))
    checks = IntakeChecks.model_validate(_intake_evidence_data(checks), strict=True)
    check_blockers = tuple(code for field, code in _CHECK_BLOCKERS.items() if not getattr(checks, field))
    blocker_codes = tuple(dict.fromkeys((*additional_blocker_codes, *check_blockers)))
    status = _intake_status(checks, additional_blocker_codes)
    return IntakeDecision(candidate=candidate, decision=status, checks=checks, blocker_codes=blocker_codes)


def _intake_status(checks: IntakeChecks, codes: tuple[str, ...]) -> IntakeDecisionStatus:
    if codes or not _admission_checks_pass(checks):
        return IntakeDecisionStatus.BLOCK
    if not checks.owner_unchanged:
        return IntakeDecisionStatus.NEEDS_OWNER_DECISION
    return IntakeDecisionStatus.ADMIT


def _admission_checks_pass(checks: IntakeChecks) -> bool:
    return checks.identity and checks.provenance and checks.rights


def _public_owner_metadata(value: object) -> object:
    value = _intake_evidence_data(value)
    if isinstance(value, Mapping):
        for text in _owner_text_values(value):
            _require_public_owner_text(text)
    return value


def _owner_text_values(value: Mapping[object, object]) -> list[object]:
    fields = [value[key] for key in ("owner", "maintainer") if key in value]
    rights = value.get("rights")
    if isinstance(rights, Mapping) and "license" in rights:
        fields.append(rights["license"])
    return fields


def _require_public_owner_text(text: object) -> None:
    if not isinstance(text, str) or re.search(_OWNER_PRIVATE_PATTERN, text):
        raise ValueError("intake owner metadata must be public text without machine paths or credential shapes")


def _require_boolean_check_values(value: Mapping[object, object]) -> None:
    for field in _CHECK_BLOCKERS:
        if field in value and type(value[field]) is not bool:
            raise ValueError("intake checks must contain actual booleans")


class SkillPackageIntakeContext(_ContractModel):
    """Caller-supplied source and admission evidence for portable intake."""

    model_config = ConfigDict(revalidate_instances="always")

    schema_version: Literal["skill-package-intake-context/v1"] = "skill-package-intake-context/v1"
    source_repository: NonEmptyText = Field(
        json_schema_extra={"pattern": f"^{_REPOSITORY_SLUG_PATTERN}$", "not": {"pattern": r"[\r\n]"}}
    )
    source_revision: GitRevision
    source_path: PortablePath
    source_kind: Literal[PackageSourceKind.GIT, PackageSourceKind.EXTERNAL, PackageSourceKind.LOCAL]
    owner: PackageOwner = Field(json_schema_extra=_OWNER_PUBLIC_SCHEMA)
    checks: IntakeChecks

    @model_validator(mode="before")
    @classmethod
    def evidence_must_be_bounded(cls, value: object) -> object:
        return _intake_evidence_data(value)

    @field_validator("owner", mode="before")
    @classmethod
    def owner_must_be_public(cls, value: object) -> object:
        return _public_owner_metadata(value)

    @field_validator("source_repository", mode="before")
    @classmethod
    def repository_must_be_portable(cls, value: object) -> str:
        if not isinstance(value, str) or re.fullmatch(_REPOSITORY_SLUG_PATTERN, value) is None:
            raise ValueError("intake repository must be a credential-free owner/repository slug")
        return value

    @field_validator("checks", mode="before")
    @classmethod
    def checks_must_be_booleans(cls, value: object) -> object:
        if isinstance(value, IntakeChecks):
            value = value.model_dump(mode="python")
        if isinstance(value, Mapping):
            _require_boolean_check_values(cast(Mapping[object, object], value))
        return value

    @field_validator("source_path")
    @classmethod
    def source_path_must_be_portable(cls, value: str) -> str:
        require_portable_relative_path(value)
        return value


_IntakeProvenance = TypeVar(
    "_IntakeProvenance", SavedReleaseProvenance, ArchiveSourceProvenance, default=SavedReleaseProvenance
)


class SkillPackageIntakeContextV2(_ContractModel, Generic[_IntakeProvenance]):
    """Supplied saved-release provenance without a repository-shaped substitute."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: Annotated[
        _SkillPackageIntakeContextV2Versions, _literal_field("skill-package-intake-context/v2")
    ] = "skill-package-intake-context/v2"
    source: Annotated[_IntakeProvenance, _model_field(SavedReleaseProvenance)]
    owner: PackageOwner = Field(json_schema_extra=_OWNER_PUBLIC_SCHEMA)
    checks: IntakeChecks

    @model_validator(mode="before")
    @classmethod
    def evidence_must_be_bounded(cls, value: object) -> object:
        """Reuse bounded raw-input and forged-instance revalidation."""
        return _intake_evidence_data(value)

    @field_validator("owner", mode="before")
    @classmethod
    def owner_must_be_public(cls, value: object) -> object:
        """Keep legacy owner-text checks on the additive source route."""
        return _public_owner_metadata(value)

    @field_validator("checks", mode="before")
    @classmethod
    def checks_must_be_booleans(cls, value: object) -> object:
        """Keep raw admission decisions strict without asserting they are verified."""
        return SkillPackageIntakeContext.checks_must_be_booleans(value)

    @property
    def source_revision(self) -> str:
        """Expose the selected snapshot revision to existing quality binding checks."""
        return self.source.candidate.source_revision


class SkillPackageIntakeContextV3(SkillPackageIntakeContextV2[ArchiveSourceProvenance]):
    """Local recovery archive with no claimed upstream release metadata."""

    schema_version: Annotated[
        _SkillPackageIntakeContextV2Versions, _literal_field("skill-package-intake-context/v3")
    ] = "skill-package-intake-context/v3"
    source: ArchiveSourceProvenance


_ReceiptContext = SkillPackageIntakeContext | SkillPackageIntakeContextV2 | SkillPackageIntakeContextV3
_ReceiptSource = PackageSource | SavedReleasePackageSource | ArchivePackageSource | None


class SkillPackageIntakeReceipt(_ContractModel):
    """Read-only structural intake and normalization result for one skill."""

    model_config = ConfigDict(revalidate_instances="always")

    schema_version: Annotated[_SkillPackageIntakeReceiptVersions, _literal_field("skill-package-intake/v1")] = (
        "skill-package-intake/v1"
    )
    status: Literal["normalized", "blocked"]
    context: Annotated[_ReceiptContext, _model_field(SkillPackageIntakeContext)]
    candidate: PackageCandidateIdentity | None = None
    validation: SkillPackageValidation
    source: Annotated[_ReceiptSource, _model_field(PackageSource | None)] = None
    decision: IntakeDecision | None = None
    normalized_package: NormalizedPackage | None = Field(
        default=None, json_schema_extra={"properties": {"owner": _OWNER_PUBLIC_SCHEMA}}
    )
    blocker: PackageReceiptBlocker | None = None
    mutation_performed: Literal[False] = False
    network_used: Literal[False] = False
    execution_performed: Literal[False] = False

    @field_validator("normalized_package", mode="before")
    @classmethod
    def normalized_owner_must_be_public(cls, value: object) -> object:
        value = _intake_evidence_data(value, depth=1)
        if isinstance(value, Mapping) and "owner" in value:
            _public_owner_metadata(value["owner"])
        return value

    @field_validator(
        "context", "candidate", "validation", "source", "decision", "normalized_package", "blocker", mode="before"
    )
    @classmethod
    def evidence_must_be_revalidated(cls, value: object) -> object:
        return _intake_evidence_data(value, depth=1)

    @field_validator("decision", mode="before")
    @classmethod
    def decision_checks_must_be_booleans(cls, value: object) -> object:
        if isinstance(value, IntakeDecision):
            value = dict(value)
        if isinstance(value, Mapping) and "checks" in value:
            SkillPackageIntakeContext.checks_must_be_booleans(value["checks"])
        return value

    @model_validator(mode="after")
    def proof_is_candidate_bound(self) -> SkillPackageIntakeReceipt:
        candidate = self.candidate
        if candidate is None:
            raise ValueError("intake receipt must retain its resolved candidate")
        self._require_validated_candidate(candidate)
        if self.status == "normalized":
            self._require_normalized_intake(candidate)
        else:
            self._require_blocked_intake(candidate)
        return self

    def _require_validated_candidate(self, candidate: PackageCandidateIdentity) -> None:
        self._require_validation_identity(candidate)
        if self.decision is None:
            raise ValueError("resolved intake candidate requires a decision")
        if candidate.content_sha256 != candidate_content_sha256(self.validation.files):
            raise ValueError("intake candidate digest must match validation files")
        if self.context.source_revision != candidate.source_revision:
            raise ValueError("intake context revision must match the candidate")

    def _require_validation_identity(self, candidate: PackageCandidateIdentity) -> None:
        self._require_sorted_validation_paths()
        if candidate != self.validation.candidate:
            raise ValueError("intake receipt candidate must match validation")
        identity = self.validation.identity
        if identity is not None and identity.package_id != candidate.package_id:
            raise ValueError("intake validation identity must match the candidate")

    def _require_sorted_validation_paths(self) -> None:
        paths = tuple(item.path for item in self.validation.files)
        if paths != tuple(sorted(paths)):
            raise ValueError("intake validation files must be sorted by path")

    def _require_normalized_intake(self, candidate: PackageCandidateIdentity) -> None:
        if self.validation.status != "pass":
            raise ValueError("normalized intake requires passing validation")
        if None in (self.source, self.decision, self.normalized_package):
            raise ValueError("normalized intake requires complete source, decision, and package proof")
        if self.blocker is not None:
            raise ValueError("normalized intake cannot contain a blocker")
        self._require_normalized_source(candidate)
        self._require_normalized_decision(candidate)
        self._require_normalized_package()

    def _require_normalized_source(self, candidate: PackageCandidateIdentity) -> None:
        assert self.source is not None and self.normalized_package is not None
        if self.normalized_package.lifecycle is not PackageLifecycleState.NORMALIZED:
            raise ValueError("normalized intake requires the normalized package lifecycle")
        if self.normalized_package.dependencies:
            raise ValueError("normalized intake cannot assert dependency metadata")
        if self.source.package_id != candidate.package_id:
            raise ValueError("intake source must bind the candidate package")
        self._require_source_binding()

    def _require_normalized_decision(self, candidate: PackageCandidateIdentity) -> None:
        assert self.decision is not None
        if self.decision.candidate != candidate:
            raise ValueError("intake decision must bind the candidate")
        if self.decision.checks != self.context.checks:
            raise ValueError("intake decision checks must match the context")
        if self.decision != build_intake_decision(candidate, self.context.checks):
            raise ValueError("intake decision must match its persisted checks")

    def _require_normalized_package(self) -> None:
        package = self.normalized_package
        assert package is not None
        if package.source != self.source:
            raise ValueError("normalized package must retain the intake source")
        if package.identity != self.validation.identity:
            raise ValueError("normalized package identity must match validation")
        if package.owner != self.context.owner:
            raise ValueError("normalized package owner must match the context")

    def _require_blocked_intake(self, candidate: PackageCandidateIdentity) -> None:
        primary = self._primary_validation_blocker()
        expected = PackageReceiptBlocker(
            code=primary.code, message=primary.message, evidence_refs=primary.evidence_refs
        )
        if self.blocker != expected:
            raise ValueError("intake blocker must match the primary validation blocker")
        if self.normalized_package is not None or self.source is not None:
            raise ValueError("blocked intake cannot claim normalized package proof")
        self._require_blocked_decision(candidate, primary.code)

    def _primary_validation_blocker(self) -> SkillPackageFinding:
        primary = next(
            (finding for finding in self.validation.findings if finding.severity is ValidationSeverity.BLOCKER), None
        )
        if primary is None:
            raise ValueError("blocked intake requires a validation blocker")
        return primary

    def _require_blocked_decision(self, candidate: PackageCandidateIdentity, primary_code: str) -> None:
        decision = self.decision
        if decision is None:
            return
        if decision.decision is IntakeDecisionStatus.ADMIT:
            raise ValueError("blocked intake cannot contain an admit decision")
        if decision.candidate != candidate:
            raise ValueError("blocked intake decision must bind the candidate")
        self._require_blocked_decision_projection(decision, candidate, primary_code)

    def _require_blocked_decision_projection(
        self, decision: IntakeDecision, candidate: PackageCandidateIdentity, primary_code: str
    ) -> None:
        expected_checks = self.context.checks
        if decision.checks != expected_checks:
            raise ValueError("blocked intake decision must preserve context checks")
        expected = build_intake_decision(candidate, expected_checks, additional_blocker_codes=(primary_code,))
        if decision != expected:
            raise ValueError("blocked intake decision must match its persisted evidence")

    def _require_source_binding(self) -> None:
        """Preserve the frozen repository-backed intake source comparisons."""
        assert self.source is not None and self.candidate is not None
        provenance = cast(PackageSource, self.source).provenance
        if provenance.revision != self.candidate.source_revision:
            raise ValueError("intake source revision must bind the candidate")
        if provenance.content_sha256 != self.candidate.content_sha256:
            raise ValueError("intake source digest must bind the candidate")
        self._require_source_context()

    def _require_source_context(self) -> None:
        assert self.source is not None
        source = cast(PackageSource, self.source)
        context = cast(SkillPackageIntakeContext, self.context)
        if source.provenance.repository != context.source_repository:
            raise ValueError("intake source repository must match the context")
        if source.provenance.path != context.source_path:
            raise ValueError("intake source path must match the context")
        if source.source_kind != context.source_kind:
            raise ValueError("intake source kind must match the context")


class SkillPackageIntakeReceiptV2(SkillPackageIntakeReceipt):
    """Versioned saved-release intake with unchanged validation and admission semantics."""

    schema_version: Annotated[_SkillPackageIntakeReceiptVersions, _literal_field("skill-package-intake/v2")] = (
        "skill-package-intake/v2"
    )
    context: Annotated[_ReceiptContext, _model_field(SkillPackageIntakeContextV2)]
    source: Annotated[_ReceiptSource, _model_field(SavedReleasePackageSource | None)] = None
    normalized_package: NormalizedPackageV2 | None = Field(
        default=None, json_schema_extra={"properties": {"owner": _OWNER_PUBLIC_SCHEMA}}
    )

    def _require_source_binding(self) -> None:
        """Bind the retained source descriptor and child to the actual capture."""
        assert self.source is not None
        retained = cast(SkillPackageIntakeContextV2, self.context).source
        if self.source.provenance != retained or self.candidate != retained.candidate:
            raise ValueError("saved intake source must match the selected child and context")


class SkillPackageIntakeReceiptV3(SkillPackageIntakeReceiptV2):
    """Archive intake retains the same source binding and fail-closed admission."""

    schema_version: Annotated[_SkillPackageIntakeReceiptVersions, _literal_field("skill-package-intake/v3")] = (
        "skill-package-intake/v3"
    )
    context: Annotated[_ReceiptContext, _model_field(SkillPackageIntakeContextV3)]
    source: Annotated[_ReceiptSource, _model_field(ArchivePackageSource | None)] = None
    normalized_package: NormalizedPackageV3 | None = Field(
        default=None, json_schema_extra={"properties": {"owner": _OWNER_PUBLIC_SCHEMA}}
    )


__all__ = [
    "SkillPackageIntakeContext",
    "SkillPackageIntakeContextV2",
    "SkillPackageIntakeContextV3",
    "SkillPackageIntakeReceipt",
    "SkillPackageIntakeReceiptV2",
    "SkillPackageIntakeReceiptV3",
    "build_intake_decision",
]
