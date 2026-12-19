"""Read-only portable plugin validation and complete captured candidate binding."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.package import PackageCandidateIdentity, SkillIdentity
from skills_sdk.models.packaging import PackageManifestFile, _file_role
from skills_sdk.models.plugin import (
    PluginCapturedFile,
    PluginPackageValidation,
    PluginSkillBinding,
    PluginValidationPolicy,
    PortablePluginManifest,
    _is_skill_entrypoint,
    plugin_candidate_id,
)
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity
from skills_sdk.validation.plugin_capture import capture_plugin_source
from skills_sdk.validation.plugin_manifest import parse_plugin_manifest
from skills_sdk.validation.skill_package import (
    SkillValidationPolicy,
    _candidate,
    _captured_skill_identity,
    _finding,
    _package_policy_findings,
)


def _child(
    path: str, files: tuple[PluginCapturedFile, ...], payloads: dict[str, bytes], revision: str
) -> PluginSkillBinding:
    """Validate one direct skill from captured bytes and bind its files to the supplied revision."""
    captured = _child_payloads(path + "/", payloads)
    records = _child_records(path + "/", files)
    root = Path(path)
    identity, findings = _child_findings(root, captured)
    return PluginSkillBinding(path=path, validation=_child_validation(root, revision, identity, records, findings))


def _child_validation(
    root: Path,
    revision: str,
    identity: SkillIdentity | None,
    records: tuple[PackageManifestFile, ...],
    findings: list[SkillPackageFinding],
) -> SkillPackageValidation:
    return SkillPackageValidation(
        candidate=_candidate(root, revision, list(records)),
        identity=identity,
        files=records,
        status="blocked" if findings else "pass",
        findings=tuple(findings),
    )


def _child_payloads(prefix: str, payloads: dict[str, bytes]) -> dict[str, bytes]:
    return {name[len(prefix) :]: data for name, data in payloads.items() if name.startswith(prefix)}


def _child_records(prefix: str, files: tuple[PluginCapturedFile, ...]) -> tuple[PackageManifestFile, ...]:
    return tuple(_child_record(item, item.path[len(prefix) :]) for item in files if item.path.startswith(prefix))


def _child_record(item: PluginCapturedFile, path: str) -> PackageManifestFile:
    return PackageManifestFile(path=path, sha256=item.sha256, size_bytes=item.size_bytes, role=_file_role(path))


def _child_findings(root: Path, captured: dict[str, bytes]) -> tuple[SkillIdentity | None, list[SkillPackageFinding]]:
    policy = SkillValidationPolicy()
    identity, findings = _captured_skill_identity(root, captured["SKILL.md"], policy)
    findings.extend(_package_policy_findings(captured, policy))
    if not re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", root.name):
        findings.append(_finding("invalid_package_root", "skill directory must use a portable package identifier"))
    return identity, findings


def _component_findings(payloads: dict[str, bytes], directories: tuple[str, ...]) -> list[SkillPackageFinding]:
    """Report invalid component kinds and warn that captured MCP bytes remain unassessed."""
    findings: list[SkillPackageFinding] = []
    if "skills" in payloads or "mcp.json" in directories:
        findings.append(_finding("plugin_component_kind_invalid", "portable component location has the wrong kind"))
    if _has_nonfile_entrypoint(directories):
        findings.append(_finding("plugin_component_kind_invalid", "skill entrypoint must be a regular file"))
    if "mcp.json" in payloads:
        findings.append(_mcp_warning())
    return findings


def _has_nonfile_entrypoint(directories: tuple[str, ...]) -> bool:
    return any(_is_skill_entrypoint(path) for path in directories)


def _mcp_warning() -> SkillPackageFinding:
    return SkillPackageFinding(
        code="plugin_mcp_not_assessed",
        severity=ValidationSeverity.WARNING,
        message="MCP bytes are bound; transport configuration and execution are not assessed",
        evidence_refs=("mcp.json",),
    )


@dataclass(slots=True)
class _PluginInspection:
    policy: PluginValidationPolicy = field(default_factory=PluginValidationPolicy)
    diagnostic: str = "plugin policy must contain only supported boolean requirements"


@dataclass(frozen=True, slots=True)
class _PluginCapture:
    files: tuple[PluginCapturedFile, ...]
    payloads: dict[str, bytes]
    directories: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _PluginProof:
    files: tuple[PluginCapturedFile, ...]
    manifest: PortablePluginManifest
    children: tuple[PluginSkillBinding, ...]
    findings: tuple[SkillPackageFinding, ...]
    revision: str


def validate_plugin_package(
    plugin_root: Path,
    *,
    source_revision: str,
    policy: PluginValidationPolicy | None = None,
) -> PluginPackageValidation:
    """Capture and validate a root-manifest plugin within the SDK inspection lane."""
    return _validate_plugin_with_payloads(plugin_root, source_revision, policy)[0]


def _validate_plugin_with_payloads(
    plugin_root: Path, source_revision: str, policy: PluginValidationPolicy | None
) -> tuple[PluginPackageValidation, dict[str, bytes]]:
    """Keep confirmed bytes private to the immediate consumer of a passing inspection."""
    inspection = _PluginInspection()
    try:
        return _inspect_plugin(inspection, plugin_root, source_revision, policy)
    except (ContractError, OSError, ValueError, TypeError, KeyError, RecursionError):
        finding = _finding("plugin_input_invalid", inspection.diagnostic)
        return PluginPackageValidation(status="blocked", policy=inspection.policy, findings=(finding,)), {}


def _inspect_plugin(
    inspection: _PluginInspection, root: Path, revision: str, policy: PluginValidationPolicy | None
) -> tuple[PluginPackageValidation, dict[str, bytes]]:
    inspection.policy = PluginValidationPolicy.model_validate(policy if policy is not None else {})
    capture = _initial_capture(inspection, root, revision)
    inspection.diagnostic = (
        "root plugin.json and selected settings require bounded valid JSON and supported field types"
    )
    manifest, warnings = parse_plugin_manifest(capture.payloads)
    proof = _bind_child_findings(inspection, capture, manifest, warnings, revision)
    inspection.diagnostic = "plugin source must remain safely readable for the confirming capture"
    if not _capture_is_unchanged(root, capture):
        return _changed_source_result(inspection.policy), {}
    result = _bound_plugin_result(proof, inspection.policy)
    return result, capture.payloads if result.status == "pass" else {}


def _bind_child_findings(
    inspection: _PluginInspection,
    capture: _PluginCapture,
    manifest: PortablePluginManifest,
    warnings: tuple[SkillPackageFinding, ...],
    revision: str,
) -> _PluginProof:
    inspection.diagnostic = "plugin child discovery and captured skill metadata must satisfy their input bounds"
    children = _validate_children(capture, revision)
    findings = [*warnings, *_component_findings(capture.payloads, capture.directories)]
    findings.extend(_plugin_policy_findings(manifest, children, inspection.policy))
    return _PluginProof(capture.files, manifest, children, tuple(findings), revision)


def _initial_capture(inspection: _PluginInspection, root: Path, revision: str) -> _PluginCapture:
    inspection.diagnostic = "source revision must be forty lowercase hexadecimal characters"
    if type(revision) is not str or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("invalid source revision")
    inspection.diagnostic = "plugin source requires bounded ordinary files and safe no-follow paths"
    if not isinstance(root, Path) or ".." in root.parts:
        raise ValueError("plugin root requires a safe path")
    return _PluginCapture(*capture_plugin_source(root))


def _validate_children(capture: _PluginCapture, revision: str) -> tuple[PluginSkillBinding, ...]:
    paths = sorted(path.rsplit("/", 1)[0] for path in capture.payloads if _is_skill_entrypoint(path))
    if len(paths) > 128:
        raise ValueError("plugin skill count exceeds bound")
    return tuple(_child(path, capture.files, capture.payloads, revision) for path in paths)


def _plugin_policy_findings(
    manifest: PortablePluginManifest, children: tuple[PluginSkillBinding, ...], policy: PluginValidationPolicy
) -> list[SkillPackageFinding]:
    findings: list[SkillPackageFinding] = []
    if any(item.validation.status == "blocked" for item in children):
        findings.append(_finding("plugin_child_blocked", "SDK standalone validation blocked a discovered skill"))
    findings.extend(_manifest_policy_findings(manifest, policy))
    return findings


def _manifest_policy_findings(
    manifest: PortablePluginManifest, policy: PluginValidationPolicy
) -> list[SkillPackageFinding]:
    findings: list[SkillPackageFinding] = []
    if policy.require_version and _missing_metadata(manifest.version):
        findings.append(
            _finding("sdk_plugin_version_required", "SDK policy requires nonempty version metadata", "plugin.json")
        )
    if policy.require_description and _missing_metadata(manifest.description):
        findings.append(
            _finding(
                "sdk_plugin_description_required", "SDK policy requires nonempty description metadata", "plugin.json"
            )
        )
    return findings


def _missing_metadata(value: str | None) -> bool:
    return not (value or "").strip()


def _capture_is_unchanged(root: Path, original: _PluginCapture) -> bool:
    files, _payloads, directories = capture_plugin_source(root)
    return original.files == files and original.directories == directories


def _changed_source_result(policy: PluginValidationPolicy) -> PluginPackageValidation:
    finding = _finding("plugin_source_changed", "plugin source changed during validation")
    return PluginPackageValidation(status="blocked", policy=policy, findings=(finding,))


def _bound_plugin_result(proof: _PluginProof, policy: PluginValidationPolicy) -> PluginPackageValidation:
    status: Literal["blocked", "pass"] = "blocked" if _has_blocker(proof.findings) else "pass"
    candidate = _plugin_candidate(proof.manifest.name, proof.revision, proof.files)
    mode_digest = canonical_json_sha256([item.model_dump(mode="json") for item in proof.files])
    return PluginPackageValidation(
        status=status,
        candidate=candidate,
        manifest=proof.manifest,
        policy=policy,
        files=proof.files,
        mode_manifest_sha256=mode_digest,
        skills=proof.children,
        findings=proof.findings,
    )


def _has_blocker(findings: tuple[SkillPackageFinding, ...]) -> bool:
    return any(item.severity == ValidationSeverity.BLOCKER for item in findings)


def _plugin_candidate(name: str, revision: str, files: tuple[PluginCapturedFile, ...]) -> PackageCandidateIdentity:
    return PackageCandidateIdentity(
        package_id=plugin_candidate_id(name),
        source_revision=revision,
        content_sha256=candidate_content_sha256(files),
    )


__all__ = ["validate_plugin_package"]
