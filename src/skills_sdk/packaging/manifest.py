"""Build and harden immutable skill and plugin receipts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.package_safety import unsafe_package_path_reason
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import (
    PackageArchiveVerificationPolicy,
    PackageArchiveVerificationReceipt,
    PackageHardeningCheck,
    PackageHardeningPolicy,
    PackageHardeningReceipt,
    PackageManifest,
    PackageManifestFile,
    PackageManifestProvenance,
    PackageReceipt,
    PackageReceiptBlocker,
    PackageReceiptV2,
    _checks_by_status,
)
from skills_sdk.models.plugin import PluginValidationPolicy
from skills_sdk.models.plugin_build import (
    PluginBuildReceipt,
    PluginHardeningPolicy,
    PluginHardeningReceipt,
    plugin_hardening_blockers,
)

if TYPE_CHECKING:
    from skills_sdk.models.plugin import PluginPackageValidation
    from skills_sdk.models.plugin_presentation import PluginPresentationCheck, PluginPresentationRequest
    from skills_sdk.models.validation import SkillPackageValidation
    from skills_sdk.validation.skill_package import SkillValidationPolicy


Clock = Callable[[], datetime]


def _receipt_id(package_id: str, content_sha256: str) -> str:
    return f"{package_id}-{content_sha256[:16]}"


def _blocked_receipt_id(validation: object) -> str:
    return f"blocked-{canonical_json_sha256(validation)[:16]}"


def build_skill_package(
    package_root: Path,
    *,
    source_revision: str,
    policy: SkillValidationPolicy | None = None,
    clock: Clock | None = None,
) -> PackageReceiptV2:
    """Validate and build a candidate-bound, non-mutating package receipt."""
    active_clock = clock or partial(datetime.now, UTC)
    started_at = active_clock()
    validation = _validate_skill(package_root, source_revision, policy)
    return _build_validated(validation, started_at, active_clock)


def _build_validated(validation: SkillPackageValidation, started_at: datetime, active_clock: Clock) -> PackageReceiptV2:
    paths = _validation_paths(validation)
    if validation.status == "blocked":
        return _blocked_build_receipt(validation, paths, started_at, active_clock)
    return _built_receipt(validation, paths, started_at, active_clock)


def _validate_skill(root: Path, revision: str, policy: SkillValidationPolicy | None) -> SkillPackageValidation:
    from skills_sdk.validation.skill_package import validate_skill_package

    return validate_skill_package(root, source_revision=revision, policy=policy)


class _ReceiptFields(TypedDict):
    schema_version: Literal["package-receipt/v2"]
    receipt_id: str
    candidate: PackageCandidateIdentity | None
    lane: Literal["validation"]
    started_at: datetime
    finished_at: datetime
    evidence: tuple[str, ...]
    mutation_performed: Literal[False]


def _receipt_fields(
    validation: SkillPackageValidation, paths: tuple[str, ...], started_at: datetime, clock: Clock
) -> _ReceiptFields:
    return {
        "schema_version": "package-receipt/v2",
        "receipt_id": _validation_receipt_id(validation),
        "candidate": validation.candidate,
        "lane": "validation",
        "started_at": started_at,
        "finished_at": clock(),
        "evidence": paths,
        "mutation_performed": False,
    }


def _validation_paths(validation: SkillPackageValidation) -> tuple[str, ...]:
    return tuple(item.path for item in validation.files) or ("SKILL.md",)


def _validation_receipt_id(validation: SkillPackageValidation) -> str:
    candidate = validation.candidate
    if candidate is None:
        return _blocked_receipt_id(validation.model_dump(mode="json"))
    return _receipt_id(candidate.package_id, candidate.content_sha256)


def _blocked_build_receipt(
    validation: SkillPackageValidation, paths: tuple[str, ...], started_at: datetime, clock: Clock
) -> PackageReceiptV2:
    first = validation.findings[0]
    fields = _receipt_fields(validation, paths, started_at, clock)
    return PackageReceiptV2(
        **fields,
        status="blocked",
        blocker=PackageReceiptBlocker(code=first.code, message=first.message, evidence_refs=first.evidence_refs),
    )


def _built_receipt(
    validation: SkillPackageValidation, paths: tuple[str, ...], started_at: datetime, clock: Clock
) -> PackageReceiptV2:
    manifest = _package_manifest(validation)
    package_digest = manifest._bound_digest()
    fields = _receipt_fields(validation, paths, started_at, clock)
    return PackageReceiptV2(
        **fields, status="built", package_digest=package_digest, manifest=manifest, included_files=fields["evidence"]
    )


def _package_manifest(validation: SkillPackageValidation) -> PackageManifest:
    assert validation.candidate is not None
    assert validation.identity is not None
    return PackageManifest(
        schema_version="package-manifest/v1",
        candidate=validation.candidate,
        version=validation.identity.version,
        files=validation.files,
        provenance=PackageManifestProvenance(source=("SKILL.md",), builder="skills-sdk.packaging.manifest/v1"),
    )


type _Files = tuple[PackageManifestFile, ...]
type _Checks = tuple[PackageHardeningCheck, ...]


_ACCEPTANCE_TRACE = ("portable-package", "immutable-candidate", "non-mutating-hardening")


def _check(
    check_id: str,
    *,
    status: Literal["pass", "warning", "blocker"],
    message: str,
    evidence: tuple[str, ...] = (),
) -> PackageHardeningCheck:
    return PackageHardeningCheck(
        id=check_id,
        status=status,
        message=message,
        evidence=evidence,
    )


def _package_receipt_check(receipt: PackageReceipt) -> PackageHardeningCheck:
    return _check(
        "package_receipt_built",
        status="pass" if receipt.status == "built" else "blocker",
        message="Package hardening requires a successful immutable package receipt.",
        evidence=(f"package_receipt_status:{receipt.status}",),
    )


def _forbidden_paths_check(receipt: PackageReceipt) -> PackageHardeningCheck:
    forbidden = tuple(
        f"{path}:{reason}"
        for path in receipt.included_files
        if (reason := unsafe_package_path_reason(path)) is not None
    )
    return _check(
        "forbidden_package_paths",
        status="blocker" if forbidden else "pass",
        message="Package contents must exclude runtime, generated, dependency, and secret-bearing paths.",
        evidence=forbidden,
    )


def _size_budget_check(files: _Files, policy: PackageHardeningPolicy) -> PackageHardeningCheck:
    total_size = sum(item.size_bytes for item in files)
    within_budget = len(files) <= policy.max_file_count and total_size <= policy.max_total_bytes
    return _check(
        "package_size_budget",
        status="pass" if within_budget else "warning",
        message="Package contents should remain within the explicit hardening budget.",
        evidence=(
            f"files:{len(files)}/{policy.max_file_count}",
            f"total_size_bytes:{total_size}/{policy.max_total_bytes}",
        ),
    )


def _provenance_check(receipt: PackageReceipt) -> PackageHardeningCheck:
    provenance = receipt.manifest.provenance if receipt.manifest is not None else None
    valid = _skills_manifest_provenance(provenance)
    evidence = () if provenance is None else (f"builder:{provenance.builder}", *provenance.source)
    return _check(
        "provenance_trace",
        status="pass" if valid else "blocker",
        message="Package hardening requires the Skills SDK manifest builder and SKILL.md source provenance.",
        evidence=evidence,
    )


def _required_role_check(files: _Files, policy: PackageHardeningPolicy) -> PackageHardeningCheck:
    paths = tuple(sorted(item.path for item in files))
    has_skill = "SKILL.md" in paths
    has_readme = "README.md" in paths
    valid = has_skill and (has_readme or not policy.require_readme)
    return _check(
        "required_package_roles",
        status="pass" if valid else "blocker",
        message="Package manifest must include literal SKILL.md and, when required, root README.md paths.",
        evidence=paths,
    )


def _skills_manifest_provenance(provenance: PackageManifestProvenance | None) -> bool:
    return (
        provenance is not None
        and provenance.builder == "skills-sdk.packaging.manifest/v1"
        and "SKILL.md" in provenance.source
    )


def harden_skill_package(
    package_receipt: PackageReceipt | PackageReceiptV2, *, policy: PackageHardeningPolicy | None = None
) -> PackageHardeningReceipt:
    """Return a typed, read-only hardening decision for one build receipt."""
    package_receipt = type(package_receipt)._from_typed(package_receipt)
    active_policy = policy or PackageHardeningPolicy()
    files = _included_files(package_receipt)
    checks = _hardening_checks(package_receipt, active_policy, files)
    return _hardening_receipt(package_receipt, active_policy, files, checks)


def _included_files(receipt: PackageReceipt) -> _Files:
    path_set = set(receipt.included_files)
    if receipt.manifest is None:
        return ()
    return tuple(item for item in receipt.manifest.files if item.path in path_set)


def _hardening_checks(receipt: PackageReceipt, policy: PackageHardeningPolicy, files: _Files) -> _Checks:
    return (
        _package_receipt_check(receipt),
        _forbidden_paths_check(receipt),
        _size_budget_check(files, policy),
        _provenance_check(receipt),
        _required_role_check(files, policy),
    )


class _HardeningEvidence(TypedDict):
    status: Literal["blocked", "pass"]
    hardening_checks: _Checks
    blockers: _Checks
    warnings: _Checks


def _hardening_evidence(checks: _Checks) -> _HardeningEvidence:
    blockers = _checks_by_status(checks, "blocker")
    warnings = _checks_by_status(checks, "warning")
    return {
        "status": "blocked" if blockers else "pass",
        "hardening_checks": checks,
        "blockers": blockers,
        "warnings": warnings,
    }


def _hardening_receipt(
    receipt: PackageReceipt, policy: PackageHardeningPolicy, files: _Files, checks: _Checks
) -> PackageHardeningReceipt:
    return PackageHardeningReceipt(
        candidate=receipt.candidate,
        build_status=receipt.status,
        package_digest=receipt.package_digest,
        effective_policy=policy,
        included_files=receipt.included_files,
        file_count=len(files),
        total_size_bytes=sum(item.size_bytes for item in files),
        acceptance_trace=_ACCEPTANCE_TRACE,
        **_hardening_evidence(checks),
    )


def build_plugin_package(plugin_root: Path, *, source_revision: str) -> PluginBuildReceipt:
    """Bind all captured plugin files, children, and modes in a local receipt."""
    capture = _validate_plugin(plugin_root, source_revision, PluginValidationPolicy(require_version=True))
    valid = capture.status == "pass"
    return PluginBuildReceipt(
        status="built" if valid else "blocked",
        validation=capture,
        build_digest=canonical_json_sha256(capture.model_dump(mode="json")) if valid else None,
    )


def harden_plugin_package(
    plugin_root: Path,
    build_receipt: PluginBuildReceipt,
    *,
    presentation_request: PluginPresentationRequest | None = None,
    policy: PluginHardeningPolicy | None = None,
) -> PluginHardeningReceipt:
    """Recapture source and bind any supplied presentation approvals."""
    build = PluginBuildReceipt.model_validate(build_receipt)
    active = PluginHardeningPolicy.model_validate(policy if policy is not None else {})
    return _bind_plugin_capture(plugin_root, build, active, presentation_request)


def _bind_plugin_capture(
    root: Path,
    build: PluginBuildReceipt,
    policy: PluginHardeningPolicy,
    request: PluginPresentationRequest | None,
) -> PluginHardeningReceipt:
    candidate = build.validation.candidate
    revision = candidate.source_revision if candidate is not None else "0" * 40
    fresh = _validate_plugin(root, revision, build.validation.policy)
    presentation = _check_presentation(root, revision, request)
    final = _validate_plugin(root, revision, build.validation.policy)
    proof = _PluginCaptureProof(final, presentation, final == fresh)
    return _plugin_hardening_receipt(build, proof, policy)


def _validate_plugin(root: Path, revision: str, policy: PluginValidationPolicy) -> PluginPackageValidation:
    from skills_sdk.validation.plugin_package import validate_plugin_package

    return validate_plugin_package(root, source_revision=revision, policy=policy)


def _check_presentation(
    root: Path, revision: str, request: PluginPresentationRequest | None
) -> PluginPresentationCheck | None:
    if request is None:
        return None
    from skills_sdk.validation.plugin_presentation import check_plugin_presentation

    return check_plugin_presentation(root, source_revision=revision, request=request)


@dataclass(frozen=True)
class _PluginCaptureProof:
    final: PluginPackageValidation
    presentation: PluginPresentationCheck | None
    stable: bool


def _plugin_hardening_receipt(
    build: PluginBuildReceipt, proof: _PluginCaptureProof, policy: PluginHardeningPolicy
) -> PluginHardeningReceipt:
    blockers = plugin_hardening_blockers(build, proof.final, proof.presentation, policy, proof.stable)
    return PluginHardeningReceipt(
        status="blocked" if blockers else "pass",
        build=build,
        fresh_validation=proof.final,
        presentation=proof.presentation,
        policy=policy,
        source_stable=proof.stable,
        blockers=blockers,
    )


def verify_package_archive(
    archive_path: Path,
    *,
    expected_archive_sha256: str | None = None,
    expected_package_receipt: PackageReceiptV2 | None = None,
    policy: PackageArchiveVerificationPolicy | None = None,
) -> PackageArchiveVerificationReceipt:
    from skills_sdk.packaging.archive_verification import verify_package_archive as verify

    return verify(
        archive_path,
        expected_archive_sha256=expected_archive_sha256,
        expected_package_receipt=expected_package_receipt,
        policy=policy,
    )


def emit_plugin_archive(plugin_root: Path, hardening_receipt: PluginHardeningReceipt) -> bytes:
    """Emit an in-memory ZIP of a fresh, locally hardened plugin capture."""
    from skills_sdk.packaging.archive_input import emit_plugin_archive as emit

    return emit(plugin_root, hardening_receipt)


__all__ = [
    "build_plugin_package",
    "build_skill_package",
    "emit_plugin_archive",
    "harden_plugin_package",
    "harden_skill_package",
    "verify_package_archive",
]
