"""Read-only portable plugin validation and complete captured candidate binding."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import (
    PluginCapturedFile,
    PluginPackageValidation,
    PluginSkillBinding,
    PluginValidationPolicy,
    PortablePluginManifest,
    _capture_mode_digest,
    _child_inventories,
    _is_skill_entrypoint,
    plugin_candidate_id,
)
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation.plugin_capture import capture_plugin_source
from skills_sdk.validation.plugin_manifest import parse_plugin_manifest
from skills_sdk.validation.skill_package import SkillValidationPolicy, _finding, _validate_skill_files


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
    policy = SkillValidationPolicy()
    children = []
    for path, files in _child_inventories(capture.files).items():
        payloads = {item.path: capture.payloads[f"{path}/{item.path}"] for item in files}
        validation = _validate_skill_files(Path(path), revision, policy, (files, [], payloads))
        children.append(PluginSkillBinding(path=path, validation=validation))
    return tuple(children)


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
    mode_digest = _capture_mode_digest(proof.files)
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
