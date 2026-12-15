"""Bind supplied evidence and runtime observations to freshly validated source."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.core.errors import ContractError
from skills_sdk.models.content_review import ContentReviewAssessment, ContentReviewResult
from skills_sdk.models.maintenance import RuntimeCopyComparison
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.skill_package import _finding as _plugin_finding
from skills_sdk.validation.skill_package import validate_skill_package


def _finding(code: str, message: str) -> SkillPackageFinding:
    return SkillPackageFinding(code=code, severity=ValidationSeverity.BLOCKER, message=message)


def assess_content_review(package_root: Path, *, source_revision: str, assessment: object) -> ContentReviewResult:
    """Verify supplied evidence coverage without invoking a reviewer or an external lookup."""
    validation = validate_skill_package(package_root, source_revision=source_revision)
    findings = list(validation.findings)
    review = _supplied_review(assessment)
    if review is None:
        findings.append(_finding("invalid_content_review", "supplied review must match the closed assessment contract"))
    elif validation.status == "pass":
        findings.extend(_review_findings(validation, review))
    status: Literal["blocked", "pass"] = "blocked" if findings else "pass"
    return ContentReviewResult(
        candidate=validation.candidate, status=status, assessment=review, findings=tuple(findings)
    )


def _supplied_review(assessment: object) -> ContentReviewAssessment | None:
    try:
        return ContentReviewAssessment.model_validate(_review_payload(assessment))
    except (ValidationError, ValueError, TypeError, RuntimeError, LookupError, PydanticSerializationError):
        return None


def _review_payload(assessment: object) -> object:
    if not isinstance(assessment, ContentReviewAssessment):
        return assessment
    if type(assessment) is not ContentReviewAssessment:
        raise ValueError("supplied typed review must use the canonical assessment model")
    return assessment.model_dump(mode="python", warnings="error")


def _review_findings(package: SkillPackageValidation, review: ContentReviewAssessment) -> Iterator[SkillPackageFinding]:
    if review.candidate != package.candidate:
        yield _finding("content_review_candidate_mismatch", "review must bind the current candidate")
    files = _file_digests(package)
    if not _covers_all_references(files, review):
        yield _finding("content_review_coverage_gap", "review every actual reference exactly once")
    if not _matches_captured_files(files, review):
        yield _finding("content_review_evidence_mismatch", "review evidence must match captured package files")
    if not _is_resolved(review):
        yield _finding("content_review_unresolved", "review findings and owned gaps require correction")


def _file_digests(validation: SkillPackageValidation) -> dict[str, str]:
    return {item.path: item.sha256 for item in validation.files}


def _covers_all_references(files: dict[str, str], review: ContentReviewAssessment) -> bool:
    expected = {path for path in files if path.startswith("references/")}
    reviewed = {item.path for item in review.items if item.dimension == "reference"}
    return reviewed == expected


def _matches_captured_files(files: dict[str, str], review: ContentReviewAssessment) -> bool:
    return all(files.get(item.ref) == item.sha256 for item in review.evidence)


def _is_resolved(review: ContentReviewAssessment) -> bool:
    return all(item.status == "clear" for item in review.items)


def _validate_copy(root: Path, source_revision: str) -> SkillPackageValidation:
    """Convert recursive metadata failure into the public validation boundary."""
    try:
        return validate_skill_package(root, source_revision=source_revision)
    except RecursionError:
        finding = _finding("recursive_metadata", "package metadata exceeds the supported nesting depth")
        return SkillPackageValidation(status="blocked", findings=(finding,))


def compare_runtime_copy(source_root: Path, runtime_root: Path, source_revision: str) -> RuntimeCopyComparison:
    """Compare validated trees without executing package code or changing either tree."""
    source = _validate_copy(source_root, source_revision)
    runtime = _validate_copy(runtime_root, source_revision)
    if source.status != "pass" or runtime.status != "pass":
        return RuntimeCopyComparison(status="blocked", source=source, runtime=runtime, different_paths=())
    differences = _different_files(source, runtime)
    return RuntimeCopyComparison(
        status="drift" if differences else "pass", source=source, runtime=runtime, different_paths=differences
    )


def _different_files(source: SkillPackageValidation, runtime: SkillPackageValidation) -> tuple[str, ...]:
    expected = _file_fingerprints(source)
    observed = _file_fingerprints(runtime)
    return tuple(sorted(path for path in expected.keys() | observed.keys() if expected.get(path) != observed.get(path)))


def _file_fingerprints(validation: SkillPackageValidation) -> dict[str, tuple[str, int]]:
    return {item.path: (item.sha256, item.size_bytes) for item in validation.files}


def verify_plugin_package_validation(
    plugin_root: Path,
    validation: object,
    *,
    source_revision: str,
    policy: PluginValidationPolicy | None = None,
) -> PluginPackageValidation:
    """Recompute observations before accepting supplied plugin evidence."""
    active = PluginValidationPolicy()
    try:
        active = PluginValidationPolicy.model_validate(policy if policy is not None else {})
    except (ContractError, ValueError, TypeError, RecursionError):
        message = "plugin policy must contain only supported boolean requirements"
        return _blocked_plugin(active, "plugin_input_invalid", message)
    return _verify_plugin_observations(plugin_root, source_revision, active, validation)


def _verify_plugin_observations(
    root: Path, source_revision: str, policy: PluginValidationPolicy, validation: object
) -> PluginPackageValidation:
    try:
        supplied = PluginPackageValidation.model_validate(validation)
    except (ContractError, ValueError, TypeError, RecursionError):
        return _blocked_plugin(
            policy, "plugin_evidence_invalid", "supplied plugin evidence must satisfy its bounded contract"
        )
    fresh = validate_plugin_package(root, source_revision=source_revision, policy=policy)
    if fresh.status == "blocked" or fresh == supplied:
        return fresh
    return _blocked_plugin(
        policy, "plugin_evidence_mismatch", "supplied plugin evidence differs from fresh source validation"
    )


def _blocked_plugin(policy: PluginValidationPolicy, code: str, message: str) -> PluginPackageValidation:
    return PluginPackageValidation(status="blocked", policy=policy, findings=(_plugin_finding(code, message),))


__all__ = [
    "assess_content_review",
    "compare_runtime_copy",
    "verify_plugin_package_validation",
]
