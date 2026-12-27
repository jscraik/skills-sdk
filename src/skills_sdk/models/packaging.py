"""Portable package manifest and candidate-bound build receipt contracts."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from operator import attrgetter
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import (
    _require_inventory_paths,
    require_portable_relative_path,
    require_portable_restore_path,
)
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel, _literal_field
from skills_sdk.models.package import (
    PackageCandidateIdentity,
    _BoundCandidate,
    _exact_candidate,
    _require_exact_identifiers,
)

ReceiptId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")]
BlockerCode = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]+$")]
_PackageReceiptVersion = Literal["package-receipt/v1", "package-receipt/v2"]
_PackageReceiptVersionV1 = Annotated[_PackageReceiptVersion, _literal_field("package-receipt/v1")]
_PackageReceiptVersionV2 = Annotated[_PackageReceiptVersion, _literal_field("package-receipt/v2")]


class PackageFileRole(StrEnum):
    """The portable role of a file included in a package manifest."""

    SKILL_MD = "skill_md"
    README = "readme"
    REFERENCE = "reference"
    SCRIPT = "script"
    ASSET = "asset"
    EVAL = "eval"


def _file_role(relative: str) -> PackageFileRole:
    """Classify a canonical skill-relative path consistently across captures."""
    if relative == "SKILL.md":
        return PackageFileRole.SKILL_MD
    if relative == "README.md":
        return PackageFileRole.README
    return {
        "references": PackageFileRole.REFERENCE,
        "scripts": PackageFileRole.SCRIPT,
        "assets": PackageFileRole.ASSET,
        "evals": PackageFileRole.EVAL,
    }.get(relative.split("/", 1)[0], PackageFileRole.ASSET)


class PackageManifestFile(_ContractModel):
    """One immutable file entry in a package manifest."""

    model_config = ConfigDict(revalidate_instances="always")
    path: PortablePath
    sha256: Sha256
    size_bytes: int = Field(ge=0)
    role: PackageFileRole

    @classmethod
    def _from_capture(cls, path: str, sha256: str, size_bytes: int) -> PackageManifestFile:
        """Derive the role from the skill-relative path only for newly observed files."""
        return cls(path=path, sha256=sha256, size_bytes=size_bytes, role=_file_role(path))

    @field_validator("path")
    @classmethod
    def path_must_be_portable(cls, value: str) -> str:
        require_portable_restore_path(value)
        return value

    @model_validator(mode="after")
    def role_matches_path(self) -> PackageManifestFile:
        if self.role != _file_role(self.path):
            raise ValueError("package manifest file role must match its path")
        return self


class PackageManifestProvenance(_ContractModel):
    """Portable provenance references used to build a package manifest."""

    model_config = ConfigDict(revalidate_instances="always")
    source: tuple[PortablePath, ...] = Field(min_length=1)
    builder: NonEmptyText

    @field_validator("source")
    @classmethod
    def sources_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            require_portable_relative_path(value)
        return values


def _require_entrypoint(paths: tuple[str, ...]) -> None:
    if "SKILL.md" not in paths:
        raise ContractError("missing_skill_md", "skill manifest must include SKILL.md")


class PackageManifest(_ContractModel):
    """Candidate-bound package contents before distribution or installation."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: Literal["package-manifest/v1"]
    candidate: PackageCandidateIdentity
    version: NonEmptyText
    files: tuple[PackageManifestFile, ...] = Field(min_length=1)
    provenance: PackageManifestProvenance

    @model_validator(mode="after")
    def canonical_inventory(self) -> PackageManifest:
        _require_inventory_paths(tuple(item.path for item in self.files), "package manifest paths")
        return self

    def _bound_digest(self) -> str:
        """Check the skill inventory before issuing a v2 build or archive proof."""
        paths = tuple(item.path for item in self.files)
        _require_entrypoint(paths)
        if not set(self.provenance.source) <= set(paths):
            raise ContractError("missing_provenance_source", "package provenance sources must be manifested")
        if self.candidate.content_sha256 != candidate_content_sha256(self.files):
            raise ContractError("candidate_digest_mismatch", "package candidate digest must match manifest files")
        return canonical_json_sha256(self.model_dump(mode="json"))


def _require_integer_file_size(fields: object) -> None:
    """JSON Schema integers include whole numbers such as 1.0, but never booleans."""
    if not isinstance(fields, Mapping) or "size_bytes" not in fields:
        return
    size = fields["size_bytes"]
    if type(size) not in (int, float) or not size.is_integer():
        raise ValueError("package evidence requires integer file sizes without coercion")


def _exact_files(value: object) -> object:
    """Reject coercion before the historical file parser can change a binding."""
    if not isinstance(value, list | tuple):
        raise ValueError("a bound file inventory requires a list or tuple")
    for item in value:
        fields = vars(item) if isinstance(item, PackageManifestFile) else item
        _require_exact_identifiers(fields, ("sha256",))
        _require_integer_file_size(fields)
    return value


def _exact_manifest(value: object) -> object:
    """Apply the same input rules to expected receipts and ZIP manifests."""
    fields = vars(value) if isinstance(value, PackageManifest) else value
    if not isinstance(fields, dict):
        raise ValueError("a bound manifest requires an object")
    _exact_candidate(fields.get("candidate"))
    _exact_files(fields.get("files"))
    return value


_BoundManifest = Annotated[PackageManifest, BeforeValidator(_exact_manifest)]
_BoundFiles = Annotated[tuple[PackageManifestFile, ...], BeforeValidator(_exact_files)]
_BoundDigest = Annotated[Sha256, StringConstraints(strip_whitespace=False, strict=True)]


class PackageReceiptBlocker(_ContractModel):
    """Stable typed blocker details for a package proof receipt."""

    model_config = ConfigDict(revalidate_instances="always")
    code: BlockerCode
    message: NonEmptyText
    evidence_refs: tuple[PortablePath, ...] = ()

    @field_validator("evidence_refs")
    @classmethod
    def blocker_refs_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            require_portable_relative_path(value)
        return values


class PackageReceipt(_ContractModel):
    """Candidate-bound package result with stable proof-receipt fields."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: _PackageReceiptVersionV1
    receipt_id: ReceiptId
    candidate: PackageCandidateIdentity | None = None
    lane: Literal["validation"]
    status: Literal["built", "blocked"]
    started_at: AwareDatetime
    finished_at: AwareDatetime
    evidence: tuple[PortablePath, ...] = Field(min_length=1)
    blocker: PackageReceiptBlocker | None = None
    package_digest: Sha256 | None = None
    manifest: PackageManifest | None = None
    included_files: tuple[PortablePath, ...] = ()
    excluded_files: tuple[PortablePath, ...] = ()
    mutation_performed: Literal[False] = False

    @classmethod
    def _from_typed(cls, receipt: object) -> Self:
        """Revalidate before a JSON serializer can turn a copied boolean size into an integer."""
        if not isinstance(receipt, cls):
            raise ValueError("expected a typed package receipt of the required version")
        return cls.model_validate(receipt)

    @field_validator("evidence", "included_files", "excluded_files")
    @classmethod
    def receipt_paths_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("package receipt paths must be unique")
        for value in values:
            require_portable_relative_path(value)
        return values

    @model_validator(mode="after")
    def receipt_matches_manifest(self) -> PackageReceipt:
        self._validate_manifest_identity()
        manifest_paths = _manifest_paths(self.manifest)
        included_paths = set(self.included_files)
        if self.status == "built":
            self._validate_built_manifest(manifest_paths, included_paths)
        else:
            self._validate_blocked_manifest(manifest_paths, included_paths)
        if included_paths & set(self.excluded_files):
            raise ValueError("included and excluded package paths must be disjoint")
        return self

    def _validate_manifest_identity(self) -> None:
        if self.finished_at < self.started_at:
            raise ValueError("package receipt finished_at must not precede started_at")
        if self.manifest is not None and self.manifest.candidate != self.candidate:
            raise ValueError("package receipt and manifest must bind the same candidate")

    def _validate_built_manifest(self, manifest_paths: set[str], included_paths: set[str]) -> None:
        if _missing_built_metadata(self.candidate, self.package_digest, self.manifest):
            raise ValueError("built package receipt requires candidate, package_digest, and manifest")
        if not included_paths or included_paths != manifest_paths:
            raise ValueError("built package receipt must include every manifest path")
        if self.blocker is not None:
            raise ValueError("built package receipt cannot contain a blocker")

    def _validate_blocked_manifest(self, manifest_paths: set[str], included_paths: set[str]) -> None:
        self._validate_blocker()
        if not included_paths <= manifest_paths:
            raise ValueError("blocked package receipt included files must be manifested")
        if set(self.excluded_files) & manifest_paths:
            raise ValueError("blocked package receipt excluded files must not be manifested")

    def _validate_blocker(self) -> None:
        if self.blocker is None:
            raise ValueError("blocked package receipt requires a blocker")
        if self.package_digest is not None:
            raise ValueError("blocked package receipt cannot claim a package digest")
        if self.manifest is None and _has_package_paths(self.included_files, self.excluded_files):
            raise ValueError("blocked receipt paths require a manifest")


def _has_package_paths(included: tuple[str, ...], excluded: tuple[str, ...]) -> bool:
    return bool(included or excluded)


def _manifest_paths(manifest: PackageManifest | None) -> set[str]:
    if manifest is None:
        return set()
    return set(map(attrgetter("path"), manifest.files))


def _missing_built_metadata(
    candidate: PackageCandidateIdentity | None, digest: str | None, manifest: PackageManifest | None
) -> bool:
    return candidate is None or digest is None or manifest is None


class PackageReceiptV2(PackageReceipt):
    """Digest-bound package result that preserves the v1 receipt shape."""

    schema_version: _PackageReceiptVersionV2
    candidate: _BoundCandidate | None = None
    manifest: _BoundManifest | None = None
    package_digest: _BoundDigest | None = None

    @model_validator(mode="after")
    def package_digest_matches_manifest(self) -> PackageReceiptV2:
        if self.status == "built":
            assert self.manifest is not None
            if self.package_digest != self.manifest._bound_digest():
                raise ValueError("built package receipt digest must match the canonical manifest")
        return self


class PackageArchiveVerificationPolicy(_ContractModel):
    """Resource bounds for read-only portable archive verification."""

    max_archive_bytes: int = Field(default=25 * 1024 * 1024, ge=1)
    max_entry_count: int = Field(default=500, ge=1)
    max_total_uncompressed_bytes: int = Field(default=20 * 1024 * 1024, ge=1)


class PackageArchiveVerificationReceipt(_ContractModel):
    """Typed proof that an immutable package archive matches its manifest."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: Literal["package-archive-verification/v1"] = "package-archive-verification/v1"
    status: Literal["pass", "blocked"]
    archive_sha256: _BoundDigest | None = None
    candidate: _BoundCandidate | None = None
    package_digest: _BoundDigest | None = None
    manifest: _BoundManifest | None = None
    verified_files: tuple[PortablePath, ...] = ()
    blocker: PackageReceiptBlocker | None = None
    mutation_performed: Literal[False] = False
    network_used: Literal[False] = False
    archive_extracted: Literal[False] = False

    @field_validator("verified_files")
    @classmethod
    def verified_paths_must_be_unique_and_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("verified archive paths must be unique")
        for value in values:
            require_portable_relative_path(value)
        return values

    @model_validator(mode="after")
    def status_matches_proof(self) -> PackageArchiveVerificationReceipt:
        if self.status == "pass":
            self._validate_verified_proof()
        else:
            self._validate_verification_blocker()
        return self

    def _validate_verified_proof(self) -> None:
        if None in (self.archive_sha256, self.candidate, self.package_digest, self.manifest):
            raise ValueError("passing archive verification requires complete digest and manifest proof")
        if self.blocker is not None:
            raise ValueError("passing archive verification cannot contain a blocker")
        assert self.manifest is not None
        self._validate_verified_digests(self.manifest)
        if set(self.verified_files) != _manifest_paths(self.manifest):
            raise ValueError("passing archive verification must verify every manifest file")

    def _validate_verified_digests(self, manifest: PackageManifest) -> None:
        if self.candidate != manifest.candidate:
            raise ValueError("archive verification candidate must match the manifest")
        if self.package_digest != manifest._bound_digest():
            raise ValueError("archive verification package digest must match the canonical manifest")

    def _validate_verification_blocker(self) -> None:
        if self.blocker is None:
            raise ValueError("blocked archive verification requires a blocker")
        if any((self.archive_sha256, self.candidate, self.package_digest, self.manifest, self.verified_files)):
            raise ValueError("blocked archive verification cannot claim package proof")


class PackageHardeningPolicy(_ContractModel):
    """Portable, explicit package-hardening limits."""

    max_file_count: int = Field(default=250, ge=1)
    max_total_bytes: int = Field(default=5 * 1024 * 1024, ge=1)
    require_readme: bool = True


class PackageHardeningCheck(_ContractModel):
    """One deterministic hardening decision and its evidence."""

    id: BlockerCode
    status: Literal["pass", "warning", "blocker"]
    message: NonEmptyText
    evidence: tuple[NonEmptyText, ...] = ()


class PackageHardeningReceipt(_ContractModel):
    """Candidate-bound, non-mutating package hardening result."""

    schema_version: Literal["package-hardening/v1"] = "package-hardening/v1"
    candidate: PackageCandidateIdentity | None = None
    build_status: Literal["built", "blocked"]
    status: Literal["pass", "blocked"]
    package_digest: Sha256 | None = None
    effective_policy: PackageHardeningPolicy
    included_files: tuple[PortablePath, ...] = ()
    file_count: int = Field(ge=0)
    total_size_bytes: int = Field(ge=0)
    hardening_checks: tuple[PackageHardeningCheck, ...] = Field(min_length=1)
    blockers: tuple[PackageHardeningCheck, ...] = ()
    warnings: tuple[PackageHardeningCheck, ...] = ()
    mutation_performed: Literal[False] = False
    acceptance_trace: tuple[NonEmptyText, ...] = Field(min_length=1)

    @field_validator("included_files")
    @classmethod
    def included_paths_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("hardening receipt paths must be unique")
        for value in values:
            require_portable_relative_path(value)
        return values

    @model_validator(mode="after")
    def status_matches_checks(self) -> PackageHardeningReceipt:
        check_ids = tuple(map(attrgetter("id"), self.hardening_checks))
        if len(check_ids) != len(set(check_ids)):
            raise ValueError("hardening check ids must be unique")
        expected_blockers = self._validate_check_projections()
        if self.file_count != len(self.included_files):
            raise ValueError("hardening file_count must match included_files")
        if self.status == "pass":
            self._validate_passing_hardening(expected_blockers)
        else:
            self._validate_blocked_hardening(expected_blockers)
        return self

    def _validate_check_projections(self) -> tuple[PackageHardeningCheck, ...]:
        expected_blockers = _checks_by_status(self.hardening_checks, "blocker")
        expected_warnings = _checks_by_status(self.hardening_checks, "warning")
        if self.blockers != expected_blockers or self.warnings != expected_warnings:
            raise ValueError("hardening blocker and warning projections must match checks")
        return expected_blockers

    def _validate_passing_hardening(self, expected_blockers: tuple[PackageHardeningCheck, ...]) -> None:
        if expected_blockers:
            raise ValueError("passing hardening receipt cannot contain blockers")
        if self.build_status != "built" or not self._has_built_binding():
            raise ValueError("passing hardening receipt requires a built candidate and package_digest")

    def _validate_blocked_hardening(self, expected_blockers: tuple[PackageHardeningCheck, ...]) -> None:
        if not expected_blockers:
            raise ValueError("blocked hardening receipt requires a blocker")
        if self.build_status == "built":
            if not self._has_built_binding():
                raise ValueError("hardening-blocked built package must preserve candidate and package_digest")
        elif self.package_digest is not None:
            raise ValueError("build-blocked hardening receipt cannot claim a package digest")

    def _has_built_binding(self) -> bool:
        return self.candidate is not None and self.package_digest is not None


def _checks_by_status(
    checks: tuple[PackageHardeningCheck, ...], status: Literal["blocker", "warning"]
) -> tuple[PackageHardeningCheck, ...]:
    return tuple(item for item in checks if item.status == status)


__all__ = [
    "PackageArchiveVerificationPolicy",
    "PackageArchiveVerificationReceipt",
    "PackageFileRole",
    "PackageHardeningCheck",
    "PackageHardeningPolicy",
    "PackageHardeningReceipt",
    "PackageManifest",
    "PackageManifestFile",
    "PackageManifestProvenance",
    "PackageReceipt",
    "PackageReceiptBlocker",
    "PackageReceiptV2",
]
