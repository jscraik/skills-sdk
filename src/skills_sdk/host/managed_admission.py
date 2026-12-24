"""Join managed plugin intake, local quality and security before evaluation preparation."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from threading import BoundedSemaphore, Event
from time import monotonic
from typing import Literal, Protocol

from skills_sdk.evaluation.plugin_quality import check_plugin_quality
from skills_sdk.host.managed_report import POLICY, Expectations, inspect
from skills_sdk.host.skillspector import Scan, ScannerProfileError, SkillSpector, scan_children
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

    def permissions(self, proof: PluginPackageValidation, *, timeout_seconds: float) -> frozenset[str] | None:
        """Authenticate scoped permissions within the supplied I/O budget, or return None."""
        ...

    def verified(self, review: Review, *, timeout_seconds: float) -> frozenset[str]:
        """Return current applicable approvals within the supplied I/O budget."""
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

    @property
    def ready(self) -> bool:
        return self.reason == "evaluation_preparation" and self.stage == "03"


@dataclass
class _WorkerState:
    intake: StageOneCaller = field(default_factory=StageOneCaller)
    executor: ThreadPoolExecutor = field(
        default_factory=lambda: ThreadPoolExecutor(max_workers=2, thread_name_prefix="admission")
    )
    slots: BoundedSemaphore = field(default_factory=lambda: BoundedSemaphore(2))


_WORK_STATE = _WorkerState()


def _reset_workers_after_fork() -> None:
    """Start with fresh intake and admission capacity in the child process."""
    fresh = _WorkerState()
    _WORK_STATE.intake = fresh.intake
    _WORK_STATE.executor = fresh.executor
    _WORK_STATE.slots = fresh.slots


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_workers_after_fork)


@dataclass(frozen=True, slots=True)
class _Budget:
    deadline: float
    stop: Event = field(default_factory=Event)


class _CapacityExceeded(ValueError):
    """All admission workers are occupied."""


async def _bounded[T](work: Callable[[_Budget], T], timeout: float) -> T:
    """Keep abandoned work charged until the worker actually exits."""
    if not _WORK_STATE.slots.acquire(blocking=False):
        raise _CapacityExceeded("admission capacity exceeded")
    budget = _Budget(monotonic() + timeout)
    try:
        future = _WORK_STATE.executor.submit(copy_context().run, work, budget)
    except RuntimeError:
        _WORK_STATE.slots.release()
        raise
    future.add_done_callback(lambda _: _WORK_STATE.slots.release())
    try:
        return await asyncio.wait_for(asyncio.wrap_future(future), max(0, budget.deadline - monotonic()))
    finally:
        budget.stop.set()


async def _identity(request: object, policy: ManagedPolicy) -> StageOneReady | Decision:
    try:
        result = await _WORK_STATE.intake.run(request, verifier=policy.verifier, timeout_seconds=policy.intake_timeout)
    except (OSError, TypeError, ValueError, RecursionError):
        return Decision("01", "stage_one_evidence_unavailable")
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


def _verify[T](read: Callable[[float], T], budget: _Budget, limit: float) -> T:
    deadline = min(budget.deadline, monotonic() + limit)
    remaining = deadline - monotonic()
    if remaining <= 0 or budget.stop.is_set():
        raise TimeoutError("verification deadline expired")
    observed = read(remaining)
    if monotonic() >= deadline or budget.stop.is_set():
        raise TimeoutError("verification deadline expired")
    return observed


def _missing(review: Review, policy: ManagedPolicy, budget: _Budget) -> tuple[str, ...]:
    verified = _verify(
        lambda remaining: policy.verifier.verified(review, timeout_seconds=remaining), budget, policy.intake_timeout
    )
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
    if not await _bounded(lambda _: _mechanical(handoff, policy.profile), policy.intake_timeout):
        return Decision("02", "mechanical_checks_blocked")
    result = await _check(handoff)
    if result.status != "local_checks_passed":
        return Decision("02", result.blocker.code if result.blocker else "quality_incomplete")
    assert result.final_capture is not None
    review = Review(identity, result, _quality_checks(result.final_capture))
    if missing := await _bounded(lambda budget: _missing(review, policy, budget), policy.intake_timeout):
        return Decision("02", "review_required", missing)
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


def _security_review(
    review: Review, safety: PluginPreExecutionSafetyEvidence, profile: SkillSpector, stop: Event
) -> Review:
    handoff = review.identity.handoff
    proof = safety.validation
    scans = scan_children(handoff.root, proof, profile, stop=stop)
    changes = _changes(review.quality, proof)
    required: tuple[str, ...] = _SECURITY
    if changes:
        required += ("permission_delta",)
    if any(scan.issues or scan.score for scan in scans):
        required += ("finding_disposition",)
    return Review(review.identity, review.quality, review.obligations + required, changes, safety, scans, profile)


def _permissions(proof: PluginPackageValidation, policy: ManagedPolicy, budget: _Budget) -> frozenset[str]:
    values = _verify(
        lambda remaining: policy.verifier.permissions(proof, timeout_seconds=remaining), budget, policy.intake_timeout
    )
    if type(values) is not frozenset or len(values) > 1024:
        raise ValueError("unknown permissions")
    if not all(map(_valid_permission, values)):
        raise ValueError("invalid permissions")
    return values


def _valid_permission(value: str) -> bool:
    return type(value) is str and bool(value) and value.strip() == value and len(value) <= 256


def _delta(review: Review, policy: ManagedPolicy, budget: _Budget) -> Review:
    result = review.quality
    if result.final_capture is None:
        raise ValueError("missing capture")
    current = _permissions(result.final_capture, policy, budget)
    if not isinstance(result, PluginQualityResultV4):
        return review
    if result.baseline_final_capture is None:
        raise ValueError("missing prior permissions")
    expanded = current - _permissions(result.baseline_final_capture, policy, budget)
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


def _security(review: Review, safety: object, policy: ManagedPolicy, budget: _Budget) -> Decision:
    root = review.identity.handoff.root
    if blocker := assess_plugin_pre_execution_safety(root, safety, policy=POLICY):
        return Decision("03", blocker.code)
    parsed = PluginPreExecutionSafetyEvidence.model_validate(safety)
    if parsed.validation != review.quality.final_capture:
        return Decision("03", "safety_capture_mismatch")
    try:
        complete = _security_review(review, parsed, policy.scanner, budget.stop)
    except ScannerProfileError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, RecursionError):
        return Decision("03", "skillspector_incomplete")
    return _finish(_delta(complete, policy, budget), policy, budget)


def _finish(review: Review, policy: ManagedPolicy, budget: _Budget) -> Decision:
    if missing := _missing(review, policy, budget):
        return Decision("03", "review_required", missing)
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
    return Decision("03", "evaluation_preparation")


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
    except (OSError, TypeError, ValueError, RecursionError) as error:
        return Decision("02", _failure_reason(error, "evidence_unavailable"))
    return quality if isinstance(quality, Decision) else await _screen(quality, safety, policy)


def _failure_reason(error: Exception, default: str) -> str:
    if isinstance(error, _CapacityExceeded):
        return "admission_capacity_exceeded"
    if isinstance(error, ScannerProfileError) and str(error) in {
        "skillspector_image_unpinned",
        "skillspector_database_stale",
    }:
        return str(error)
    return default


async def _screen(quality: Review, safety: object, policy: ManagedPolicy) -> Decision:
    try:
        return await _bounded(lambda budget: _security(quality, safety, policy, budget), 3600)
    except (OSError, TypeError, ValueError, RecursionError) as error:
        return Decision("03", _failure_reason(error, "security_evidence_unavailable"))
