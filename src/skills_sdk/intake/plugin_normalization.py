"""Explicitly prepare a separate one-skill plugin candidate from standalone input."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.intake.normalization import intake_skill_package
from skills_sdk.intake.plugin_candidate_write import (
    _CandidateWriteError,
    _DestinationExistsError,
    _directory_paths,
    _same_created_directory,
    _WrappedSkill,
    _write_candidate,
)
from skills_sdk.models.intake import SkillPackageIntakeContext, SkillPackageIntakeReceipt
from skills_sdk.models.inventory import PackageType, SourceProvenance
from skills_sdk.models.package import (
    IntakeDecisionStatus,
    NormalizedPackage,
    PackageCandidateIdentity,
    PackageLifecycleState,
    PackageSource,
    PluginIdentity,
)
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.plugin import (
    PluginCapturedFile,
    PluginPackageValidation,
    PluginValidationPolicy,
    PortablePluginManifest,
)
from skills_sdk.models.plugin_normalization import (
    PluginNormalizationMetadata,
    PluginNormalizationReceipt,
    _canonical_normalization_manifest,
    _retained_validation_matches_source,
)
from skills_sdk.validation import plugin_capture
from skills_sdk.validation.plugin_capture import _capture_plugin_descriptor, capture_plugin_source
from skills_sdk.validation.plugin_manifest import parse_plugin_manifest
from skills_sdk.validation.plugin_package import plugin_candidate_id, validate_plugin_package

_PLUGIN_POLICY = PluginValidationPolicy(require_version=True, require_description=True)


def _block(
    intake: SkillPackageIntakeReceipt,
    code: str,
    message: str,
    *,
    candidate_created: bool = False,
    validation: PluginPackageValidation | None = None,
    refs: tuple[str, ...] = (),
) -> PluginNormalizationReceipt:
    retained = validation if _retained_validation_matches_source(intake, validation) else None
    blocker = PackageReceiptBlocker(code=code, message=message, evidence_refs=refs)
    return _blocked_receipt(intake, blocker, candidate_created, retained)


def _blocked_receipt(
    intake: SkillPackageIntakeReceipt,
    blocker: PackageReceiptBlocker,
    created: bool,
    validation: PluginPackageValidation | None,
) -> PluginNormalizationReceipt:
    return PluginNormalizationReceipt(
        status="blocked",
        source_intake=intake,
        plugin_validation=validation,
        blocker=blocker,
        candidate_created=created,
    )


def _manifest_payload(metadata: PluginNormalizationMetadata) -> bytes:
    """Build only the canonical portable metadata requested by the caller."""
    payload = _canonical_normalization_manifest(metadata.name, metadata.version, metadata.description)
    parse_plugin_manifest({"plugin.json": payload})
    PluginIdentity(package_id=plugin_candidate_id(metadata.name), name=metadata.name, version=metadata.version)
    return payload


def _same_skill_capture(intake: SkillPackageIntakeReceipt, files: tuple[PluginCapturedFile, ...]) -> bool:
    """Require copied standalone bytes to equal the already-admitted skill files."""
    expected = tuple((item.path, item.sha256, item.size_bytes) for item in intake.validation.files)
    observed = tuple((item.path, item.sha256, item.size_bytes) for item in files)
    return expected == observed


def _normalized_package(intake: SkillPackageIntakeReceipt, validation: PluginPackageValidation) -> NormalizedPackage:
    """Bind whole-plugin identity to the admitted source owner and provenance."""
    assert intake.context is not None and intake.normalized_package is not None
    assert validation.candidate is not None and validation.manifest is not None
    context = cast(SkillPackageIntakeContext, intake.context)
    candidate, manifest = validation.candidate, validation.manifest
    identity = PluginIdentity(package_id=candidate.package_id, name=manifest.name, version=manifest.version or "")
    source = _normalized_source(context, candidate)
    return NormalizedPackage(
        package_type=PackageType.PLUGIN,
        identity=identity,
        source=source,
        owner=intake.normalized_package.owner,
        lifecycle=PackageLifecycleState.NORMALIZED,
    )


def _normalized_source(context: SkillPackageIntakeContext, candidate: PackageCandidateIdentity) -> PackageSource:
    return PackageSource(
        package_id=candidate.package_id,
        provenance=SourceProvenance(
            repository=context.source_repository,
            revision=context.source_revision,
            path=context.source_path,
            content_sha256=candidate.content_sha256,
        ),
        source_kind=context.source_kind,
    )


_SourceCapture = tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]


def _expected_capture(wrapped: _WrappedSkill) -> _SourceCapture:
    files = _expected_plugin_files(wrapped)
    payloads = {"plugin.json": wrapped.manifest}
    payloads.update((f"skills/{wrapped.name}/{path}", payload) for path, payload in wrapped.payloads.items())
    directories = _directory_paths(wrapped.name, wrapped.directories, wrapped.files)
    return files, payloads, tuple(sorted(directories))


def _expected_plugin_files(wrapped: _WrappedSkill) -> tuple[PluginCapturedFile, ...]:
    manifest = PluginCapturedFile(
        path="plugin.json",
        sha256=hashlib.sha256(wrapped.manifest).hexdigest(),
        size_bytes=len(wrapped.manifest),
        permission_mode=0o644,
    )
    expected = [manifest, *(_wrapped_file(wrapped.name, item) for item in wrapped.files)]
    return tuple(sorted(expected, key=lambda item: item.path))


def _wrapped_file(skill_name: str, item: PluginCapturedFile) -> PluginCapturedFile:
    return PluginCapturedFile(
        path=f"skills/{skill_name}/{item.path}",
        sha256=item.sha256,
        size_bytes=item.size_bytes,
        permission_mode=item.permission_mode,
    )


def _fits_wrapped_capture(wrapped: _WrappedSkill) -> bool:
    """Reserve the canonical manifest and wrapper's complete capture capacity before writing."""
    directories = _directory_paths(wrapped.name, wrapped.directories, wrapped.files)
    return _fits_byte_budget(wrapped) and _fits_resource_budget(wrapped.files, directories)


def _fits_byte_budget(wrapped: _WrappedSkill) -> bool:
    total = sum(item.size_bytes for item in wrapped.files) + len(wrapped.manifest)
    return len(wrapped.manifest) <= plugin_capture.MAX_FILE_BYTES and total <= plugin_capture.MAX_TOTAL_BYTES


def _fits_resource_budget(files: tuple[PluginCapturedFile, ...], directories: tuple[str, ...]) -> bool:
    return (
        len(files) + 1 <= plugin_capture.MAX_FILES
        and len(files) + 1 + len(directories) <= plugin_capture.MAX_RESOURCES
        and max(path.count("/") + 1 for path in directories) <= plugin_capture.MAX_DEPTH
    )


@dataclass(frozen=True, slots=True)
class _NormalizationRun:
    source: Path
    destination: Path
    revision: str
    intake: SkillPackageIntakeReceipt
    metadata: PluginNormalizationMetadata
    wrapped: _WrappedSkill


def normalize_standalone_skill_package(
    skill_root: Path,
    destination_root: Path,
    context: SkillPackageIntakeContext,
    metadata: PluginNormalizationMetadata,
) -> PluginNormalizationReceipt:
    """Create and freshly validate a separate complete-plugin candidate from admitted standalone input."""
    intake = intake_skill_package(skill_root, context)
    blocker = _intake_blocker(intake)
    if blocker is not None:
        return blocker
    run = _prepare_normalization(skill_root, destination_root, context.source_revision, intake, metadata)
    if isinstance(run, PluginNormalizationReceipt):
        return run
    return _create_and_validate(run)


def _intake_blocker(intake: SkillPackageIntakeReceipt) -> PluginNormalizationReceipt | None:
    if intake.status != "normalized" or intake.decision is None:
        return _unsafe_intake(intake)
    if intake.decision.decision is not IntakeDecisionStatus.ADMIT:
        code = intake.decision.blocker_codes[0]
        return _block(intake, code, "provenance, rights, or ownership evidence requires correction")
    return None


def _unsafe_intake(intake: SkillPackageIntakeReceipt) -> PluginNormalizationReceipt:
    blocker = intake.blocker
    code = blocker.code if blocker is not None else "standalone_skill_blocked"
    refs = blocker.evidence_refs if blocker is not None else ()
    return _block(intake, code, "standalone skill intake did not pass", refs=refs)


def _prepare_normalization(
    source: Path,
    destination: Path,
    revision: str,
    intake: SkillPackageIntakeReceipt,
    metadata: PluginNormalizationMetadata,
) -> _NormalizationRun | PluginNormalizationReceipt:
    try:
        metadata, manifest = _confirmed_manifest(metadata)
    except (TypeError, ValueError):
        return _block(intake, "plugin_metadata_invalid", "plugin metadata is invalid; correct it before normalization")
    wrapped = _capture_wrapped_source(source, intake, manifest)
    if isinstance(wrapped, PluginNormalizationReceipt):
        return wrapped
    return _NormalizationRun(source, destination, revision, intake, metadata, wrapped)


def _confirmed_manifest(metadata: PluginNormalizationMetadata) -> tuple[PluginNormalizationMetadata, bytes]:
    validated = PluginNormalizationMetadata.model_validate(metadata)
    return validated, _manifest_payload(validated)


def _capture_wrapped_source(
    root: Path, intake: SkillPackageIntakeReceipt, manifest: bytes
) -> _WrappedSkill | PluginNormalizationReceipt:
    try:
        captured = capture_plugin_source(root)
    except (TypeError, ValueError):
        message = (
            "standalone source cannot be captured within safe plugin bounds; inspect and correct it before retrying"
        )
        return _block(intake, "standalone_source_capture_blocked", message)
    except OSError:
        return _block(intake, "standalone_source_unavailable", "standalone source cannot be safely captured")
    return _bind_wrapped_source(captured, intake, manifest)


def _bind_wrapped_source(
    captured: _SourceCapture, intake: SkillPackageIntakeReceipt, manifest: bytes
) -> _WrappedSkill | PluginNormalizationReceipt:
    files, payloads, directories = captured
    if not _same_skill_capture(intake, files):
        return _block(intake, "source_changed", "standalone source differs from its admitted capture")
    assert intake.validation.identity is not None
    wrapped = _WrappedSkill(manifest, intake.validation.identity.name, files, payloads, directories)
    if not _fits_wrapped_capture(wrapped):
        message = (
            "source plus plugin manifest and wrapper exceeds capture bounds; reduce source resources before retrying"
        )
        return _block(intake, "standalone_source_capacity_exceeded", message)
    return wrapped


def _create_and_validate(run: _NormalizationRun) -> PluginNormalizationReceipt:
    descriptor = _create_candidate(run)
    if isinstance(descriptor, PluginNormalizationReceipt):
        return descriptor
    try:
        return _validate_and_receipt(run, descriptor)
    finally:
        os.close(descriptor)


def _create_candidate(run: _NormalizationRun) -> int | PluginNormalizationReceipt:
    try:
        return _write_candidate(run.source, run.destination, run.wrapped)
    except _DestinationExistsError:
        message = "candidate destination already exists; no files were replaced"
        return _block(run.intake, "candidate_destination_exists", message)
    except _CandidateWriteError as exc:
        message = "safe candidate normalization could not complete; inspect the requested destination"
        return _block(run.intake, "candidate_normalization_failed", message, candidate_created=exc.candidate_created)
    except (OSError, TypeError, ValueError):
        return _block(run.intake, "candidate_normalization_failed", "safe candidate normalization could not complete")


@dataclass(frozen=True, slots=True)
class _CreatedCandidate:
    run: _NormalizationRun
    validation: PluginPackageValidation

    def block(self, code: str, message: str, refs: tuple[str, ...] = ()) -> PluginNormalizationReceipt:
        return _block(self.run.intake, code, message, candidate_created=True, validation=self.validation, refs=refs)


def _validate_and_receipt(run: _NormalizationRun, descriptor: int) -> PluginNormalizationReceipt:
    """Recheck source, destination content and retained directory identity before binding plugin proof."""
    validation = validate_plugin_package(run.destination, source_revision=run.revision, policy=_PLUGIN_POLICY)
    candidate = _CreatedCandidate(run, validation)
    blocked = _source_recheck_blocker(candidate)
    if blocked is not None:
        return blocked
    blocked = _destination_validation_blocker(candidate)
    if blocked is not None:
        return blocked
    blocked = _destination_capture_blocker(candidate, descriptor)
    return blocked if blocked is not None else _prepared_receipt(candidate)


def _source_recheck_blocker(candidate: _CreatedCandidate) -> PluginNormalizationReceipt | None:
    try:
        current = capture_plugin_source(candidate.run.source)
    except (OSError, TypeError, ValueError):
        message = "candidate was created but standalone source stability could not be confirmed"
        return candidate.block("source_recheck_failed", message)
    wrapped = candidate.run.wrapped
    if (wrapped.files, wrapped.payloads, wrapped.directories) != current:
        return candidate.block(
            "source_changed", "candidate was created but standalone source changed during normalization"
        )
    return None


def _destination_validation_blocker(candidate: _CreatedCandidate) -> PluginNormalizationReceipt | None:
    validation = candidate.validation
    if validation.status != "pass" or validation.candidate is None:
        return _fresh_validation_failure(candidate)
    if not _retains_standalone_child(candidate):
        message = "whole-plugin validation did not retain the admitted standalone skill identity"
        return candidate.block("standalone_candidate_binding_mismatch", message)
    return None


def _fresh_validation_failure(candidate: _CreatedCandidate) -> PluginNormalizationReceipt:
    first = next(item for item in candidate.validation.findings if item.severity.value == "blocker")
    message = "fresh whole-plugin validation blocked the normalized candidate"
    return candidate.block(first.code, message, first.evidence_refs)


def _retains_standalone_child(candidate: _CreatedCandidate) -> bool:
    children = candidate.validation.skills
    return len(children) == 1 and children[0].validation.candidate == candidate.run.intake.candidate


def _destination_capture_blocker(candidate: _CreatedCandidate, descriptor: int) -> PluginNormalizationReceipt | None:
    expected = _expected_capture(candidate.run.wrapped)
    try:
        observed = _capture_plugin_descriptor(descriptor)
        same_directory = _same_created_directory(candidate.run.destination, descriptor)
    except (OSError, TypeError, ValueError):
        message = "candidate was created but destination stability could not be confirmed; inspect it before retrying"
        return candidate.block("normalized_candidate_recheck_failed", message)
    if same_directory and observed == expected and _matches_destination(candidate, expected[0]):
        return None
    message = (
        "destination no longer matches the manifest and source captured for this normalization; "
        "inspect it before retrying"
    )
    return candidate.block("normalized_candidate_changed", message)


def _matches_destination(candidate: _CreatedCandidate, expected_files: tuple[PluginCapturedFile, ...]) -> bool:
    validation = candidate.validation
    if validation.files != expected_files:
        return False
    assert validation.manifest is not None and validation.candidate is not None
    if not _matches_generated_manifest(validation.manifest, candidate.run):
        return False
    return _matches_generated_identity(validation.candidate, candidate.run.revision, expected_files)


def _matches_generated_manifest(manifest: PortablePluginManifest, run: _NormalizationRun) -> bool:
    metadata = run.metadata
    return (
        manifest.name == metadata.name
        and manifest.version == metadata.version
        and manifest.description == metadata.description
        and manifest.source_sha256 == hashlib.sha256(run.wrapped.manifest).hexdigest()
    )


def _matches_generated_identity(
    identity: PackageCandidateIdentity, revision: str, files: tuple[PluginCapturedFile, ...]
) -> bool:
    return identity.source_revision == revision and identity.content_sha256 == candidate_content_sha256(files)


def _prepared_receipt(candidate: _CreatedCandidate) -> PluginNormalizationReceipt:
    return PluginNormalizationReceipt(
        status="prepared",
        source_intake=candidate.run.intake,
        plugin_validation=candidate.validation,
        normalized_package=_normalized_package(candidate.run.intake, candidate.validation),
        candidate_created=True,
    )


__all__ = ["normalize_standalone_skill_package"]
