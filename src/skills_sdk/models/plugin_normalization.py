"""Candidate-bound proof for explicit standalone-skill plugin normalization."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Annotated, Literal, cast

from pydantic import ConfigDict, Field, StrictStr, StringConstraints, field_validator, model_validator

from skills_sdk.models.intake import SkillPackageIntakeContext, SkillPackageIntakeReceipt, _intake_evidence_data
from skills_sdk.models.inventory import PackageType, _ContractModel
from skills_sdk.models.package import IntakeDecisionStatus, NormalizedPackage, PackageLifecycleState, PackageSource
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.plugin import (
    PLUGIN_MANIFEST_MAX_BYTES,
    PLUGIN_SCHEMA_URI,
    PluginPackageValidation,
    PortablePluginManifest,
)

_NormalizationPluginName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$", max_length=64)]


def _canonical_normalization_manifest(name: str, version: str, description: str) -> bytes:
    """Render the only root metadata this operation creates within the shared parser budget."""
    values = {"$schema": PLUGIN_SCHEMA_URI, "name": name, "version": version, "description": description}
    payload = (json.dumps(values, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(payload) > PLUGIN_MANIFEST_MAX_BYTES:
        raise ValueError("canonical normalization manifest exceeds one MiB")
    return payload


def _retained_validation_matches_source(
    source: SkillPackageIntakeReceipt, validation: PluginPackageValidation | None
) -> bool:
    """Allow blocked diagnostics but bind every retained passing proof to its sole source child."""
    return (
        validation is None
        or validation.status != "pass"
        or (
            source.candidate is not None
            and len(validation.skills) == 1
            and validation.skills[0].validation.candidate == source.candidate
        )
    )


class PluginNormalizationMetadata(_ContractModel):
    """Caller-owned canonical root-manifest metadata for a new plugin candidate."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False, revalidate_instances="always")

    schema_version: Literal["plugin-normalization-metadata/v1"] = "plugin-normalization-metadata/v1"
    name: _NormalizationPluginName
    version: StrictStr = Field(min_length=1, max_length=PLUGIN_MANIFEST_MAX_BYTES)
    description: StrictStr = Field(min_length=1, max_length=PLUGIN_MANIFEST_MAX_BYTES)

    @field_validator("version", "description")
    @classmethod
    def canonical_required_text(cls, value: str) -> str:
        """Reject empty or padded caller metadata rather than silently rewriting it."""
        if not value or value != value.strip():
            raise ValueError("plugin version and description must be canonical non-empty text")
        return value

    @model_validator(mode="after")
    def bounded_manifest(self) -> PluginNormalizationMetadata:
        """Enforce aggregate encoded bytes, which structural JSON Schema cannot express."""
        _canonical_normalization_manifest(self.name, self.version, self.description)
        return self


def _prepared_output_matches_source(source: SkillPackageIntakeReceipt, validation: PluginPackageValidation) -> bool:
    """Bind prepared evidence to canonical root bytes and the exact admitted child file set."""
    manifest, identity = validation.manifest, source.validation.identity
    assert manifest is not None
    assert identity is not None
    payload = _manifest_payload(manifest)
    digest = hashlib.sha256(payload).hexdigest()
    expected = [("plugin.json", digest, len(payload)), *_admitted_child_files(source, identity.name)]
    observed = [(item.path, item.sha256, item.size_bytes) for item in validation.files]
    return observed == sorted(expected) and _canonical_root_matches(validation, manifest, digest)


def _manifest_payload(manifest: PortablePluginManifest) -> bytes:
    assert manifest.version is not None and manifest.description is not None
    metadata = PluginNormalizationMetadata(
        name=manifest.name, version=manifest.version, description=manifest.description
    )
    return _canonical_normalization_manifest(metadata.name, metadata.version, metadata.description)


def _admitted_child_files(source: SkillPackageIntakeReceipt, name: str) -> list[tuple[str, str, int]]:
    return [(f"skills/{name}/{item.path}", item.sha256, item.size_bytes) for item in source.validation.files]


def _canonical_root_matches(validation: PluginPackageValidation, manifest: PortablePluginManifest, digest: str) -> bool:
    return (
        manifest.source_sha256 == digest
        and manifest.openai_settings_source == "none"
        and manifest.openai_settings_sha256 is None
        and _root_permissions(validation) == 0o644
    )


def _root_permissions(validation: PluginPackageValidation) -> int:
    return next(item.permission_mode for item in validation.files if item.path == "plugin.json")


class PluginNormalizationReceipt(_ContractModel):
    """Retain source admission and fresh whole-plugin proof without release authority."""

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    schema_version: Literal["plugin-normalization/v1"] = "plugin-normalization/v1"
    status: Literal["prepared", "blocked"]
    source_intake: SkillPackageIntakeReceipt
    plugin_validation: PluginPackageValidation | None = None
    normalized_package: NormalizedPackage | None = Field(
        default=None, json_schema_extra={"properties": {"dependencies": {"maxItems": 0}}}
    )
    blocker: PackageReceiptBlocker | None = None
    candidate_created: bool = False
    source_mutated: Literal[False] = False
    network_used: Literal[False] = False
    execution_performed: Literal[False] = False
    release_ready: Literal[False] = False

    @field_validator(
        "candidate_created", "source_mutated", "network_used", "execution_performed", "release_ready", mode="before"
    )
    @classmethod
    def strict_evidence_flags(cls, value: object) -> object:
        """Reject non-boolean evidence before Pydantic can coerce it."""
        if type(value) is not bool:
            raise ValueError("normalization evidence flags must be booleans")
        return value

    @field_validator("source_intake", mode="before")
    @classmethod
    def strict_source_intake_flags(cls, value: object) -> object:
        """Check retained intake flags before the frozen model can coerce them."""
        value = _intake_evidence_data(value)
        if isinstance(value, Mapping):
            _require_intake_flags(value)
            _require_validation_flag(value.get("validation"))
        return value

    @model_validator(mode="after")
    def bind_source_and_plugin(self) -> PluginNormalizationReceipt:
        """Require a fresh single-child plugin proof tied to admitted source evidence."""
        source = self.source_intake
        if not _retained_validation_matches_source(source, self.plugin_validation):
            raise ValueError("retained passing plugin validation must bind the exact standalone source candidate")
        if self.status == "blocked":
            self._require_blocked_state()
        else:
            self._require_prepared_state()
        return self

    def _require_blocked_state(self) -> None:
        if self.blocker is None or self.normalized_package is not None:
            raise ValueError("blocked normalization requires a blocker and no normalized package")
        if self.plugin_validation is not None and not self.candidate_created:
            raise ValueError("plugin validation requires a created normalization candidate")

    def _require_prepared_state(self) -> None:
        validation = self.plugin_validation
        if not self.candidate_created or self.blocker is not None or validation is None:
            raise ValueError("prepared normalization requires a created candidate and fresh plugin validation")
        _require_admitted_source(self.source_intake)
        _require_passing_validation(validation)
        normalized = _require_normalized_plugin(self.normalized_package)
        _require_manifest_policy(validation)
        _require_output_bindings(self.source_intake, validation, normalized)


def _require_intake_flags(value: Mapping[object, object]) -> None:
    for field in ("mutation_performed", "network_used", "execution_performed"):
        if field in value and type(value[field]) is not bool:
            raise ValueError("retained intake evidence flags must be booleans")


def _require_validation_flag(value: object) -> None:
    if isinstance(value, Mapping) and "mutation_performed" in value and type(value["mutation_performed"]) is not bool:
        raise ValueError("retained validation mutation flag must be a boolean")


def _require_admitted_source(source: SkillPackageIntakeReceipt) -> None:
    if source.status != "normalized" or source.decision is None:
        raise ValueError("prepared normalization requires resolved standalone intake")
    if source.decision.decision is not IntakeDecisionStatus.ADMIT:
        raise ValueError("prepared normalization requires admitted provenance, rights, and ownership")
    if not _has_retained_identity(source):
        raise ValueError("prepared normalization requires the full standalone intake receipt")


def _has_retained_identity(source: SkillPackageIntakeReceipt) -> bool:
    return source.normalized_package is not None and source.candidate is not None


def _require_passing_validation(validation: PluginPackageValidation) -> None:
    if validation.status != "pass" or validation.candidate is None or validation.manifest is None:
        raise ValueError("prepared normalization requires passing complete-plugin validation")


def _require_normalized_plugin(package: NormalizedPackage | None) -> NormalizedPackage:
    if package is None or package.package_type is not PackageType.PLUGIN:
        raise ValueError("prepared normalization requires a normalized plugin identity")
    if package.lifecycle is not PackageLifecycleState.NORMALIZED:
        raise ValueError("prepared normalization must retain the normalized lifecycle")
    if package.dependencies:
        raise ValueError("standalone normalization cannot introduce unverified plugin dependencies")
    return package


def _require_manifest_policy(validation: PluginPackageValidation) -> None:
    if not validation.policy.require_version or not validation.policy.require_description:
        raise ValueError("prepared normalization requires version and description validation policy")
    manifest = validation.manifest
    assert manifest is not None
    if not _has_manifest_metadata(manifest):
        raise ValueError("prepared normalization requires nonempty manifest version and description")


def _has_manifest_metadata(manifest: PortablePluginManifest) -> bool:
    return bool((manifest.version or "").strip() and (manifest.description or "").strip())


def _require_output_bindings(
    source: SkillPackageIntakeReceipt, validation: PluginPackageValidation, normalized: NormalizedPackage
) -> None:
    assert validation.candidate is not None
    assert source.normalized_package is not None
    if not _prepared_output_matches_source(source, validation):
        raise ValueError("prepared normalization must bind its canonical manifest and exact admitted source files")
    if normalized.identity.package_id != validation.candidate.package_id:
        raise ValueError("normalized plugin and whole-plugin candidate identities must match")
    if normalized.owner != source.normalized_package.owner:
        raise ValueError("normalization must preserve source ownership and rights evidence")
    _require_source_provenance(source, validation, normalized)
    _require_captured_metadata(validation, normalized)


def _require_source_provenance(
    source: SkillPackageIntakeReceipt, validation: PluginPackageValidation, normalized: NormalizedPackage
) -> None:
    if not _source_provenance_matches(source, validation, normalized):
        raise ValueError("normalized plugin provenance must bind source and complete-plugin content")


def _source_provenance_matches(
    source: SkillPackageIntakeReceipt, validation: PluginPackageValidation, normalized: NormalizedPackage
) -> bool:
    assert validation.candidate is not None
    provenance = cast(PackageSource, normalized.source).provenance
    context = cast(SkillPackageIntakeContext, source.context)
    digest = validation.candidate.content_sha256
    expected = (context.source_repository, context.source_revision, context.source_path, digest)
    observed = (provenance.repository, provenance.revision, provenance.path, provenance.content_sha256)
    return (
        normalized.source.package_id == validation.candidate.package_id
        and observed == expected
        and normalized.source.source_kind == context.source_kind
    )


def _require_captured_metadata(validation: PluginPackageValidation, normalized: NormalizedPackage) -> None:
    assert validation.manifest is not None
    if (
        normalized.identity.name != validation.manifest.name
        or normalized.identity.version != validation.manifest.version
    ):
        raise ValueError("normalized plugin metadata must match the captured root manifest")


__all__ = ["PluginNormalizationMetadata", "PluginNormalizationReceipt"]
