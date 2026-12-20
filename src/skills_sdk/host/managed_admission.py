"""Join managed plugin intake, local quality and security before evaluation preparation."""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

from skills_sdk.evaluation.plugin_quality import check_plugin_quality
from skills_sdk.host.managed_report import POLICY, Expectations, inspect
from skills_sdk.host.skillspector import Scan, SkillSpector, scan_children
from skills_sdk.intake.stage_one_caller import StageOneCaller, StageOneDeadlineVerifier
from skills_sdk.intake.stage_one_contracts import StageOnePluginHandoff, StageOneReady
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.plugin_quality import PluginQualityResult, PluginQualityResultV4
from skills_sdk.models.plugin_safety import PluginPreExecutionSafetyEvidence
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.security_screening import assess_plugin_pre_execution_safety


@dataclass(frozen=True)
class Review:
    """Exact evidence an independent, operator-configured verifier must authenticate."""

    identity: StageOneReady
    quality: PluginQualityResult
    obligations: tuple[str, ...]
    changed_paths: tuple[str, ...] = ()
    safety: PluginPreExecutionSafetyEvidence | None = None
    scans: tuple[Scan, ...] = ()
    scanner: SkillSpector | None = None
    expanded: tuple[str, ...] = ()


class ManagedVerifier(StageOneDeadlineVerifier, Protocol):
    """Trusted authority. Resolve each obligation from independently verified records."""

    def permissions(self, proof: PluginPackageValidation) -> frozenset[str] | None:
        """Authenticate the complete scoped permissions of this exact capture, or return None."""
        ...

    def verified(self, review: Review) -> frozenset[str]:
        """Return only current, applicable approvals bound to this exact review."""
        ...


@dataclass(frozen=True)
class ManagedPolicy:
    """Operator-owned configuration, never loaded from the candidate."""

    verifier: ManagedVerifier
    profile: Expectations
    scanner: SkillSpector
    intake_timeout: float = 30


@dataclass(frozen=True)
class Decision:
    """A local decision with no execution, spending, staging or release authority."""

    stage: Literal["01", "02", "03"]
    reason: str
    missing: tuple[str, ...] = ()
    evidence: Review | None = None

    @property
    def ready(self) -> bool:
        return self.reason == "evaluation_preparation" and self.stage == "03"


async def _identity(request: object, policy: ManagedPolicy) -> StageOneReady | Decision:
    caller = StageOneCaller()
    try:
        result = await caller.run(request, verifier=policy.verifier, timeout_seconds=policy.intake_timeout)
    finally:
        caller.close()
    if not isinstance(result, StageOneReady):
        return Decision("01", getattr(result, "code", result.status))
    return result


def _mechanical(handoff: StageOnePluginHandoff, profile: Expectations) -> bool:
    quality = handoff.request
    report = inspect(handoff.root, quality.candidate.source_revision, profile)
    return (
        report["status"] == "pass"
        and report["candidate"] == quality.candidate.model_dump(mode="json")
        and report["mode_manifest_sha256"] == quality.mode_manifest_sha256
    )


def _missing(review: Review, verifier: ManagedVerifier) -> tuple[str, ...]:
    verified = verifier.verified(review)
    if type(verified) is not frozenset or not verified.issubset(review.obligations):
        return review.obligations
    return tuple(item for item in review.obligations if item not in verified)


async def _check(handoff: StageOnePluginHandoff) -> PluginQualityResult:
    return await check_plugin_quality(
        handoff.root,
        handoff.request,
        assessments=dict(handoff.assessment_items),
        presentation_request=handoff.presentation_request,
        baseline_root=handoff.baseline_root,
    )


async def _quality(identity: StageOneReady, handoff: StageOnePluginHandoff, policy: ManagedPolicy) -> Review | Decision:
    if not await asyncio.to_thread(_mechanical, handoff, policy.profile):
        return Decision("02", "mechanical_checks_blocked")
    result = await _check(handoff)
    if result.status != "local_checks_passed":
        return Decision("02", result.blocker.code if result.blocker else "quality_incomplete")
    assert result.final_capture is not None
    review = Review(identity, result, _quality_checks(result.final_capture))
    if missing := _missing(review, policy.verifier):
        return Decision("02", "review_required", missing, review)
    return review


def _quality_checks(proof: PluginPackageValidation) -> tuple[str, ...]:
    required = ("professional_icon_rights", "licence_rights", "source_mapping", "readme")
    child_checks = ("disclosure", "independent_design", "reference_accuracy", "trigger_accuracy")
    return required + tuple(f"{check}/{child.path}" for child in proof.skills for check in child_checks)


def _changes(result: PluginQualityResult, current: PluginPackageValidation) -> tuple[str, ...]:
    if not isinstance(result, PluginQualityResultV4):
        return ()
    prior = result.baseline_final_capture
    if prior is None:
        raise ValueError("missing baseline")
    return _changed_paths(prior, current)


def _changed_paths(prior: PluginPackageValidation, current: PluginPackageValidation) -> tuple[str, ...]:
    old = {item.path: item for item in prior.files}
    new = {item.path: item for item in current.files}
    return tuple(sorted(path for path in old.keys() | new.keys() if old.get(path) != new.get(path)))


_SECURITY = (
    "current_ownership",
    "codex_security",
    "scanner_provenance",
    "complete_plugin_coverage",
    "permission_review",
)


def _security_review(review: Review, safety: PluginPreExecutionSafetyEvidence, profile: SkillSpector) -> Review:
    handoff = review.identity.handoff
    proof = safety.validation
    scans = scan_children(handoff.root, proof, profile)
    changes = _changes(review.quality, proof)
    required: tuple[str, ...] = _SECURITY
    if changes:
        required += ("permission_delta",)
    if any(scan.issues or scan.score for scan in scans):
        required += ("finding_disposition",)
    return Review(review.identity, review.quality, review.obligations + required, changes, safety, scans, profile)


def _permissions(proof: PluginPackageValidation, policy: ManagedPolicy) -> frozenset[str]:
    values = policy.verifier.permissions(proof)
    if type(values) is not frozenset or len(values) > 1024:
        raise ValueError("unknown permissions")
    if not all(map(_valid_permission, values)):
        raise ValueError("invalid permissions")
    return values


def _valid_permission(value: str) -> bool:
    return type(value) is str and bool(value) and value.strip() == value and len(value) <= 256


def _delta(review: Review, policy: ManagedPolicy) -> Review:
    result = review.quality
    if result.final_capture is None:
        raise ValueError("missing capture")
    current = _permissions(result.final_capture, policy)
    if not isinstance(result, PluginQualityResultV4):
        return review
    if result.baseline_final_capture is None:
        raise ValueError("missing prior permissions")
    expanded = current - _permissions(result.baseline_final_capture, policy)
    if not expanded:
        return review
    checks = (*review.obligations, "renewed_permission_approval")
    return replace(review, expanded=tuple(sorted(expanded)), obligations=checks)


def _baseline_matches(result: PluginQualityResult, handoff: StageOnePluginHandoff) -> bool:
    if not isinstance(result, PluginQualityResultV4):
        return True
    baseline = result.baseline_final_capture
    if handoff.baseline_root is None or baseline is None or baseline.candidate is None:
        return False
    revision = baseline.candidate.source_revision
    return validate_plugin_package(handoff.baseline_root, source_revision=revision, policy=POLICY) == baseline


def _security(review: Review, safety: object, policy: ManagedPolicy) -> Decision:
    root = review.identity.handoff.root
    if blocker := assess_plugin_pre_execution_safety(root, safety, policy=POLICY):
        return Decision("03", blocker.code)
    parsed = PluginPreExecutionSafetyEvidence.model_validate(safety)
    if parsed.validation != review.quality.final_capture:
        return Decision("03", "safety_capture_mismatch")
    try:
        complete = _security_review(review, parsed, policy.scanner)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, RecursionError):
        return Decision("03", "skillspector_incomplete")
    try:
        return _finish(_delta(complete, policy), policy)
    except (OSError, TypeError, ValueError, RecursionError):
        return Decision("03", "security_evidence_unavailable")


def _finish(review: Review, policy: ManagedPolicy) -> Decision:
    if missing := _missing(review, policy.verifier):
        return Decision("03", "review_required", missing, review)
    handoff = review.identity.handoff
    if not isinstance(handoff, StageOnePluginHandoff):
        return Decision("03", "whole_plugin_required")
    if not _baseline_matches(review.quality, handoff):
        return Decision("03", "source_changed")
    return _fresh_decision(review, handoff, policy.scanner)


def _fresh_decision(review: Review, handoff: StageOnePluginHandoff, scanner: SkillSpector) -> Decision:
    scanner.check()
    if any(not 0 <= (datetime.now(UTC) - scan.observed_at).total_seconds() <= 3600 for scan in review.scans):
        return Decision("03", "scan_expired")
    if blocker := assess_plugin_pre_execution_safety(handoff.root, review.safety, policy=POLICY):
        return Decision("03", blocker.code)
    return Decision("03", "evaluation_preparation", evidence=review)


async def admit_managed_plugin(request: object, safety: object, policy: ManagedPolicy) -> Decision:
    """Only a fresh complete managed decision may reach evaluation preparation."""
    identity = await _identity(request, policy)
    if isinstance(identity, Decision):
        return identity
    handoff = identity.handoff
    if not isinstance(handoff, StageOnePluginHandoff):
        return Decision("01", "whole_plugin_required")
    try:
        quality = await _quality(identity, handoff, policy)
        if isinstance(quality, Decision):
            return quality
        return await asyncio.to_thread(_security, quality, safety, policy)
    except (OSError, TypeError, ValueError, RecursionError):
        return Decision("02", "evidence_unavailable")
