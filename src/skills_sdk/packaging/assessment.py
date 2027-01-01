"""Issue one independent assessment per standalone skill operation."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.assessment import (
    Operation,
    SkillPackageAssessment,
    _AssessmentEvidence,
    _coverage,
    _PolicyIdentity,
)
from skills_sdk.models.package import PackageCandidateIdentity, _exact_candidate
from skills_sdk.models.packaging import PackageReceiptV2
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.packaging.manifest import _build_validated
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package
from skills_sdk.validation._skill_policy import _policy_findings


def _policy_identity(policy: SkillValidationPolicy) -> _PolicyIdentity:
    if type(policy) is not SkillValidationPolicy or _policy_findings(policy):
        raise ValueError("assessment requires a valid validation policy")
    _check_limits(policy)
    fields = asdict(policy)
    fields["allowed_frontmatter"] = sorted(policy.allowed_frontmatter)
    return _PolicyIdentity(policy_id="skill-validation", version="1", sha256=canonical_json_sha256(fields))


def _check_limits(policy: SkillValidationPolicy) -> None:
    allowed = policy.allowed_frontmatter
    if not isinstance(allowed, frozenset) or not all(isinstance(key, str) for key in allowed):
        raise ValueError("frontmatter keys must be a frozen set of strings")
    for limit in (policy.max_entrypoint_lines, policy.max_reference_depth):
        _check_limit(limit)


def _check_limit(limit: int | None) -> None:
    if limit is not None and type(limit) is not int:
        raise ValueError("policy limits must be integers")


def _now() -> datetime:
    return datetime.now(UTC)


def assess_skill_package(
    package_root: Path, *, source_revision: str, operation: Operation, policy: SkillValidationPolicy | None = None
) -> SkillPackageAssessment:
    """Run one operation on one capture. Retain the legacy receipt for builds."""
    if operation not in ("validate", "build"):
        raise ValueError("unknown assessment operation")
    active = policy if policy is not None else SkillValidationPolicy()
    identity = _policy_identity(active)
    started = _now()
    validation = validate_skill_package(package_root, source_revision=source_revision, policy=active)
    receipt = _build_validated(validation, started, _now) if operation == "build" else None
    evidence = _evidence(operation, identity, validation, receipt)
    return SkillPackageAssessment.model_validate({**evidence.model_dump(), "assessment_id": evidence._digest()})


class _CheckFields(TypedDict):
    required_checks: tuple[Operation, ...]
    completed_checks: tuple[Operation, ...]
    outstanding: tuple[Operation, ...]


def _checks(operation: Operation, validation: SkillPackageValidation) -> _CheckFields:
    required, completed, outstanding = _coverage(operation, validation.status)
    return _CheckFields(required_checks=required, completed_checks=completed, outstanding=outstanding)


def _evidence(
    operation: Operation, policy: _PolicyIdentity, validation: SkillPackageValidation, receipt: PackageReceiptV2 | None
) -> _AssessmentEvidence:
    return _AssessmentEvidence(
        operation=operation,
        policy=policy,
        schema_version="skill-package-assessment/v1",
        attempt_id=uuid4().hex,
        **_checks(operation, validation),
        validation=validation,
        receipt=receipt,
        outcome=validation.status,
    )


def require_assessed_build(
    assessment: SkillPackageAssessment,
    *,
    expected_id: str,
    candidate: PackageCandidateIdentity,
    policy: SkillValidationPolicy,
) -> PackageReceiptV2:
    """Recover a build only against an independently selected current assessment."""
    checked = SkillPackageAssessment.model_validate(assessment)
    if (checked.assessment_id, checked.policy) != (expected_id, _policy_identity(policy)):
        raise ValueError("assessment is stale or belongs to a different policy")
    if checked.validation.candidate != PackageCandidateIdentity.model_validate(_exact_candidate(candidate)):
        raise ValueError("assessment belongs to a different candidate")
    return _passing_receipt(checked)


def _passing_receipt(checked: SkillPackageAssessment) -> PackageReceiptV2:
    if checked.operation != "build" or checked.outcome != "pass" or checked.receipt is None:
        raise ValueError("a passing build assessment is required")
    return checked.receipt
