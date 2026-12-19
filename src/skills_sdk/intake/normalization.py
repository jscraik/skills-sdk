"""Read-only standalone-skill intake and normalization."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

from skills_sdk.models.intake import (
    SkillPackageIntakeContext,
    SkillPackageIntakeContextV2,
    SkillPackageIntakeContextV3,
    SkillPackageIntakeReceipt,
    SkillPackageIntakeReceiptV2,
    SkillPackageIntakeReceiptV3,
    build_intake_decision,
)
from skills_sdk.models.package import (
    ArchivePackageSource,
    IntakeDecision,
    NormalizedPackage,
    NormalizedPackageV2,
    NormalizedPackageV3,
    PackageCandidateIdentity,
    PackageLifecycleState,
    PackageSource,
    SavedReleasePackageSource,
)
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package

_IntakeContext = SkillPackageIntakeContext | SkillPackageIntakeContextV2 | SkillPackageIntakeContextV3
_IntakeReceipt = SkillPackageIntakeReceipt | SkillPackageIntakeReceiptV2
_NormalizedSkill = NormalizedPackage | NormalizedPackageV2 | NormalizedPackageV3
_IntakeSource = PackageSource | SavedReleasePackageSource | ArchivePackageSource


@dataclass(frozen=True, slots=True)
class _IntakeFamily:
    context: type[_IntakeContext]
    receipt: type[_IntakeReceipt]
    normalized: type[_NormalizedSkill]


_REPOSITORY = _IntakeFamily(SkillPackageIntakeContext, SkillPackageIntakeReceipt, NormalizedPackage)
_SAVED_RELEASE = _IntakeFamily(SkillPackageIntakeContextV2, SkillPackageIntakeReceiptV2, NormalizedPackageV2)
_ARCHIVE = _IntakeFamily(SkillPackageIntakeContextV3, SkillPackageIntakeReceiptV3, NormalizedPackageV3)


@dataclass(frozen=True, slots=True)
class _IntakeReview:
    family: _IntakeFamily
    context: _IntakeContext
    validation: SkillPackageValidation


def intake_skill_package(
    package_root: Path, context: _IntakeContext, *, policy: SkillValidationPolicy | None = None
) -> _IntakeReceipt:
    """Validate and normalize one package without copying, executing, or admitting it."""
    family = _intake_family(context)
    context = family.context.model_validate(dict(context))
    validation = validate_skill_package(package_root, source_revision=context.source_revision, policy=policy)
    if _source_candidate_mismatch(context, validation):
        validation = _block_mismatched_source(validation, family)
    review = _IntakeReview(family, context, validation)
    if validation.status == "blocked":
        return _blocked_intake(review)
    return _normalized_intake(review)


def _intake_family(context: object) -> _IntakeFamily:
    if _uses_intake_version(context, SkillPackageIntakeContextV3, "skill-package-intake-context/v3"):
        return _ARCHIVE
    if _uses_intake_version(context, SkillPackageIntakeContextV2, "skill-package-intake-context/v2"):
        return _SAVED_RELEASE
    return _REPOSITORY


def _uses_intake_version(context: object, model: type[_IntakeContext], version: str) -> bool:
    return type(context) is model or (type(context) is dict and context.get("schema_version") == version)


def _source_candidate_mismatch(context: _IntakeContext, validation: SkillPackageValidation) -> bool:
    candidate = validation.candidate
    if not isinstance(context, SkillPackageIntakeContextV2) or validation.status != "pass" or candidate is None:
        return False
    return _stored_source_mismatch(context, candidate)


def _stored_source_mismatch(
    context: SkillPackageIntakeContextV2 | SkillPackageIntakeContextV3, candidate: PackageCandidateIdentity
) -> bool:
    return candidate != context.source.candidate or context.source.path != f"skills/{candidate.package_id}"


def _block_mismatched_source(validation: SkillPackageValidation, family: _IntakeFamily) -> SkillPackageValidation:
    payload = validation.model_dump(mode="json")
    payload.update(status="blocked", findings=[_source_mismatch_finding(family).model_dump(mode="json")])
    return SkillPackageValidation.model_validate(payload)


def _source_mismatch_finding(family: _IntakeFamily) -> SkillPackageFinding:
    kind = "Archive-source" if family is _ARCHIVE else "Saved-release"
    return SkillPackageFinding(
        code="saved_source_candidate_mismatch",
        severity=ValidationSeverity.BLOCKER,
        message=f"{kind} provenance does not bind the freshly captured child.",
    )


def _blocked_intake(review: _IntakeReview) -> _IntakeReceipt:
    first = _primary_blocker(review.validation)
    payload = {
        "status": "blocked",
        "context": review.context,
        "candidate": review.validation.candidate,
        "validation": review.validation,
        "decision": _blocked_decision(review, first.code),
        "blocker": PackageReceiptBlocker(code=first.code, message=first.message, evidence_refs=first.evidence_refs),
    }
    return review.family.receipt.model_validate(payload)


def _primary_blocker(validation: SkillPackageValidation) -> SkillPackageFinding:
    return next(finding for finding in validation.findings if finding.severity is ValidationSeverity.BLOCKER)


def _blocked_decision(review: _IntakeReview, primary_code: str) -> IntakeDecision | None:
    candidate = review.validation.candidate
    if candidate is None:
        return None
    return build_intake_decision(candidate, review.context.checks, additional_blocker_codes=(primary_code,))


def _normalized_intake(review: _IntakeReview) -> _IntakeReceipt:
    candidate = review.validation.candidate
    assert candidate is not None and review.validation.identity is not None
    source = _intake_source(review.context, candidate)
    payload = {
        "status": "normalized",
        "context": review.context,
        "candidate": candidate,
        "validation": review.validation,
        "source": source,
        "decision": build_intake_decision(candidate, review.context.checks),
        "normalized_package": _normalized_skill(review, source),
    }
    return review.family.receipt.model_validate(payload)


def _intake_source(context: _IntakeContext, candidate: PackageCandidateIdentity) -> _IntakeSource:
    if isinstance(context, SkillPackageIntakeContextV3):
        return ArchivePackageSource(package_id=candidate.package_id, provenance=context.source)
    if isinstance(context, SkillPackageIntakeContextV2):
        saved = cast(SkillPackageIntakeContextV2, context)
        return SavedReleasePackageSource(package_id=candidate.package_id, provenance=saved.source)
    return _repository_source(context, candidate)


def _repository_source(context: SkillPackageIntakeContext, candidate: PackageCandidateIdentity) -> PackageSource:
    provenance = {
        "repository": context.source_repository,
        "revision": candidate.source_revision,
        "path": context.source_path,
        "content_sha256": candidate.content_sha256,
    }
    return PackageSource.model_validate(
        {"package_id": candidate.package_id, "provenance": provenance, "source_kind": context.source_kind}
    )


def _normalized_skill(review: _IntakeReview, source: _IntakeSource) -> _NormalizedSkill:
    return review.family.normalized.model_validate(
        {
            "package_type": "skill",
            "identity": review.validation.identity,
            "source": source,
            "owner": review.context.owner,
            "lifecycle": PackageLifecycleState.NORMALIZED,
        }
    )


__all__ = ["intake_skill_package"]
