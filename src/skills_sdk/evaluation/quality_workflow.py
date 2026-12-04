"""Candidate-bound composition of existing local quality services."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from skills_sdk.evaluation.content_review import OfflineContentReviewAdapter, execute_content_review
from skills_sdk.evaluation.coverage import assess_scenario_coverage
from skills_sdk.evaluation.native_quality import assess_native_calibration
from skills_sdk.evaluation.scorer_calibration import assess_scorer_calibration
from skills_sdk.evaluation.scorer_quality import assess_scorer_quality
from skills_sdk.intake import intake_skill_package
from skills_sdk.models.coverage import ScenarioCoverageResult
from skills_sdk.models.native_quality import NativeLocalCheckRequest, NativeLocalCheckResult, NativeLocalQualityStage
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.quality_workflow import (
    LocalCheckRequestV2,
    LocalCheckRequestV3,
    LocalCheckRequestV4,
    LocalCheckResultV2,
    LocalCheckResultV3,
    LocalCheckResultV4,
    LocalQualityPolicy,
    LocalQualityStage,
    LocalQualityStageV2,
    LocalQualityStageV3,
    QualityStageName,
    QualityStageReceipt,
)
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package
from skills_sdk.validation.content_review import assess_content_review

_BlockingStage = QualityStageName | Literal["request", "candidate_changed", "final-capture"]

_REQUEST_MODELS: dict[object, type[LocalCheckRequestV2]] = {
    "native-local-check-request/v1": NativeLocalCheckRequest,
    "local-check-request/v3": LocalCheckRequestV3,
    "local-check-request/v4": LocalCheckRequestV4,
}


def _result_model(request: LocalCheckRequestV2 | None) -> type[LocalCheckResultV2]:
    if isinstance(request, NativeLocalCheckRequest):
        return NativeLocalCheckResult
    if isinstance(request, LocalCheckRequestV4):
        return LocalCheckResultV4
    if isinstance(request, LocalCheckRequestV3):
        return LocalCheckResultV3
    return LocalCheckResultV2


def _stage_model(request: LocalCheckRequestV2) -> type[LocalQualityStage]:
    if isinstance(request, NativeLocalCheckRequest):
        return NativeLocalQualityStage
    if isinstance(request, LocalCheckRequestV4):
        return LocalQualityStageV3
    if isinstance(request, LocalCheckRequestV3):
        return LocalQualityStageV2
    return LocalQualityStage


def _blocked(
    request: LocalCheckRequestV2 | None, stages: list[LocalQualityStage], stage: _BlockingStage, code: str
) -> LocalCheckResultV2:
    """Return portable orchestration failure with its completed stage receipts."""
    return _result_model(request)(
        status="blocked",
        request=request,
        applied_policy=_intake_policy(request, stages),
        stages=tuple(stages),
        blocked_stage=stage,
        blocker=PackageReceiptBlocker(code=code, message="Local quality workflow stopped at the reported stage."),
    )


def _intake_policy(request: LocalCheckRequestV2 | None, stages: list[LocalQualityStage]) -> LocalQualityPolicy | None:
    if request is not None and any(item.name == "intake" for item in stages):
        return request.policy
    return None


def _record(
    request: LocalCheckRequestV2, stages: list[LocalQualityStage], name: QualityStageName, receipt: QualityStageReceipt
) -> LocalCheckResultV2 | None:
    """Stop at the first changed candidate or incomplete stage and retain its receipt."""
    stage = _stage_model(request)(name=name, receipt=receipt)
    stages.append(stage)
    candidate = request.update_baseline if name == "baseline" else request.candidate
    if receipt.candidate != candidate:
        return _blocked(request, stages, "candidate_changed", "quality_candidate_changed")
    if not stage.passed():
        return _blocked(request, stages, name, "quality_stage_incomplete")
    return None


def _deterministic_stages(
    root: Path, request: LocalCheckRequestV2, policy: SkillValidationPolicy
) -> Iterator[tuple[QualityStageName, QualityStageReceipt]]:
    """Yield actual receipts lazily so downstream stages stop at the first blocker."""
    revision = request.candidate.source_revision
    yield "intake", intake_skill_package(root, request.intake, policy=policy)
    yield "validate", validate_skill_package(root, source_revision=revision, policy=policy)
    yield "scenario-coverage", _scenario_coverage(root, request)
    yield from _scorer_checks(root, request, revision)


def _scenario_coverage(root: Path, request: LocalCheckRequestV2) -> ScenarioCoverageResult:
    return assess_scenario_coverage(
        root,
        source_revision=request.candidate.source_revision,
        scenario_set_id=request.coverage_plan.scenario_set_id,
        coverage_plan=request.coverage_plan,
    )


def _scorer_checks(
    root: Path, request: LocalCheckRequestV2, revision: str
) -> Iterator[tuple[QualityStageName, QualityStageReceipt]]:
    if isinstance(request, NativeLocalCheckRequest):
        from skills_sdk.evaluation.scorer_quality import _assess_scorer_quality

        declaration = _assess_scorer_quality(root, source_revision=revision, native=True)
        yield "scorer-quality", declaration
        yield "scorer-calibration", assess_native_calibration(request, declaration, request.calibration)
    else:
        yield "scorer-quality", assess_scorer_quality(root, source_revision=revision)
        yield "scorer-calibration", assess_scorer_calibration(root, source_revision=revision)


@dataclass(frozen=True, slots=True)
class _QualityRun:
    root: Path
    request: LocalCheckRequestV2
    baseline_root: Path | None
    stages: list[LocalQualityStage]

    def block(self, stage: _BlockingStage, code: str) -> LocalCheckResultV2:
        return _blocked(self.request, self.stages, stage, code)

    def record(self, name: QualityStageName, receipt: QualityStageReceipt) -> LocalCheckResultV2 | None:
        return _record(self.request, self.stages, name, receipt)


def _final_result(run: _QualityRun) -> LocalCheckResultV2:
    """Capture both current and baseline source after every quality stage has passed."""
    policy = SkillValidationPolicy(**run.request.policy.model_dump())
    current = validate_skill_package(run.root, source_revision=run.request.candidate.source_revision, policy=policy)
    baseline = _capture_baseline(run.baseline_root, run.request.update_baseline)
    unchanged = _capture_matches(current, run.request.candidate) and _baseline_matches(run, baseline)
    return _final_capture_receipt(run, current, baseline, unchanged)


def _capture_baseline(root: Path | None, candidate: PackageCandidateIdentity | None) -> SkillPackageValidation | None:
    if root is None or candidate is None:
        return None
    return validate_skill_package(root, source_revision=candidate.source_revision)


def _capture_matches(capture: SkillPackageValidation | None, candidate: PackageCandidateIdentity) -> bool:
    return capture is not None and capture.status == "pass" and capture.candidate == candidate


def _baseline_matches(run: _QualityRun, baseline: SkillPackageValidation | None) -> bool:
    expected = run.request.update_baseline
    return expected is None or _capture_matches(baseline, expected)


def _capture_blocker() -> PackageReceiptBlocker:
    return PackageReceiptBlocker(
        code="quality_final_capture_changed", message="Final source capture failed or changed candidate identity."
    )


def _final_capture_receipt(
    run: _QualityRun, current: SkillPackageValidation, baseline: SkillPackageValidation | None, unchanged: bool
) -> LocalCheckResultV2:
    return _result_model(run.request)(
        status="local_checks_passed" if unchanged else "blocked",
        request=run.request,
        applied_policy=run.request.policy,
        stages=tuple(run.stages),
        final_capture=current,
        baseline_final_capture=baseline,
        blocked_stage=None if unchanged else "final-capture",
        blocker=None if unchanged else _capture_blocker(),
    )


async def check_local_quality(
    package_root: Path,
    request: object,
    *,
    baseline_root: Path | None = None,
    assessment: object = None,
    adapter: OfflineContentReviewAdapter | None = None,
) -> LocalCheckResultV2:
    """Check local quality with supplied evidence or an explicitly provided offline callback."""
    selected = _parse_quality_request(request)
    if selected is None:
        return _blocked(None, [], "request", "invalid_quality_request")
    run = _QualityRun(package_root, selected, baseline_root, [])
    return await _execute_quality_run(run, assessment, adapter)


def _parse_quality_request(request: object) -> LocalCheckRequestV2 | None:
    from skills_sdk.models.native_quality import _native_quality_input

    try:
        payload = _native_quality_input(request)
        return _request_model(payload).model_validate(payload)
    except (ValidationError, ValueError, TypeError, RecursionError):
        return None


def _request_model(payload: object) -> type[LocalCheckRequestV2]:
    if not isinstance(payload, dict):
        return LocalCheckRequestV2
    return _REQUEST_MODELS.get(payload.get("schema_version"), LocalCheckRequestV2)


async def _execute_quality_run(
    run: _QualityRun, assessment: object, adapter: OfflineContentReviewAdapter | None
) -> LocalCheckResultV2:
    stopped = _baseline_stage(run)
    if stopped is not None:
        return stopped
    stopped = _run_deterministic_stages(run)
    if stopped is not None:
        return stopped
    stopped = await _content_review_stage(run, assessment, adapter)
    return stopped if stopped is not None else _final_result(run)


def _baseline_stage(run: _QualityRun) -> LocalCheckResultV2 | None:
    if run.request.intent != "update":
        if run.baseline_root is not None:
            return _blocked(None, [], "request", "unexpected_quality_baseline")
        return None
    if run.baseline_root is None:
        return run.block("baseline", "quality_input_missing")
    capture = _capture_baseline(run.baseline_root, run.request.update_baseline)
    if capture is None:
        raise ValueError("update request requires baseline candidate")
    return run.record("baseline", capture)


def _run_deterministic_stages(run: _QualityRun) -> LocalCheckResultV2 | None:
    policy = SkillValidationPolicy(**run.request.policy.model_dump())
    for name, receipt in _deterministic_stages(run.root, run.request, policy):
        stopped = run.record(name, receipt)
        if stopped is not None:
            return stopped
    return None


async def _content_review_stage(
    run: _QualityRun, assessment: object, adapter: OfflineContentReviewAdapter | None
) -> LocalCheckResultV2 | None:
    revision = run.request.candidate.source_revision
    content: QualityStageReceipt
    if run.request.content_review_mode == "observed":
        if adapter is None or assessment is not None:
            return run.block("content-review", "quality_input_missing")
        content = await execute_content_review(run.root, source_revision=revision, adapter=adapter)
    else:
        if adapter is not None:
            return run.block("content-review", "quality_input_missing")
        content = assess_content_review(run.root, source_revision=revision, assessment=assessment)
    return run.record("content-review", content)


__all__ = ["check_local_quality"]
