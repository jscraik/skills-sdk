"""Binding of retained quality-stage evidence to captured source and request policy."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.models.content_review import (
    ContentReviewAssessment,
    ContentReviewExecutionResult,
    ContentReviewItem,
    ContentReviewResult,
)
from skills_sdk.models.coverage import ScenarioCoverageResult
from skills_sdk.models.intake import SkillPackageIntakeReceipt
from skills_sdk.models.inventory import _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.safety import PackageSafetyEvidenceReference, PackageSafetyReviewer
from skills_sdk.models.scorer_quality import ScorerCalibrationReceipt, ScorerQualityReceipt
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation

if TYPE_CHECKING:
    from skills_sdk.models.quality_workflow import (
        LocalCheckRequestV2,
        LocalCheckResultV2,
        LocalQualityPolicy,
        LocalQualityStage,
        QualityStageReceipt,
    )


_CANONICAL_REVIEW_TYPES = (
    ContentReviewAssessment,
    ContentReviewExecutionResult,
    ContentReviewItem,
    ContentReviewResult,
    PackageCandidateIdentity,
    PackageSafetyEvidenceReference,
    PackageSafetyReviewer,
    SkillPackageFinding,
)


def _review_types_are_canonical(value: object) -> None:
    """Preserve review canonical-only rules before typed evidence loses its class."""
    pending, visited = [value], set()
    while pending:
        item = pending.pop()
        if id(item) in visited:
            continue
        visited.add(id(item))
        _require_canonical_review_model(item)
        pending.extend(_evidence_children(item))


def _require_canonical_review_model(item: object) -> None:
    if isinstance(item, _CANONICAL_REVIEW_TYPES) and type(item) not in _CANONICAL_REVIEW_TYPES:
        raise ValueError("quality evidence requires canonical review contract models")


def _evidence_children(item: object) -> Iterable[object]:
    if isinstance(item, _ContractModel):
        return dict(item).values()
    if isinstance(item, Mapping):
        return item.values()
    if isinstance(item, (list, tuple)):
        return item
    return ()


def _validation_manifest_matches(validation: SkillPackageValidation) -> None:
    """Check internal manifest consistency without authenticating source execution."""
    candidate = validation.candidate
    _require_capture_identity(validation, candidate)
    paths = tuple(item.path for item in validation.files)
    if paths != tuple(sorted(paths)):
        raise ValueError("quality capture file paths must be sorted")
    if candidate is not None and candidate_content_sha256(validation.files) != candidate.content_sha256:
        raise ValueError("quality capture digest must match its manifest files")


def _require_capture_identity(validation: SkillPackageValidation, candidate: PackageCandidateIdentity | None) -> None:
    identity = validation.identity
    if candidate is not None and identity is not None and identity.package_id != candidate.package_id:
        raise ValueError("quality capture identity must bind its candidate package")


def _calibration_matches_declaration(calibration: ScorerCalibrationReceipt, declaration: QualityStageReceipt) -> None:
    """Join passing calibration to its scorer while retaining upstream failure evidence."""
    if calibration.status != "pass":
        return
    if not isinstance(declaration, ScorerQualityReceipt) or not _agrees_with_scorer(calibration, declaration):
        raise ValueError("passing calibration must match the declared scorer")


def _agrees_with_scorer(calibration: ScorerCalibrationReceipt, declaration: ScorerQualityReceipt) -> bool:
    return (
        calibration.scorer_id == declaration.scorer_id
        and calibration.scorer_version_or_digest == declaration.scorer_version_or_digest
        and _agrees_with_scorer_parameters(calibration, declaration)
    )


def _agrees_with_scorer_parameters(calibration: ScorerCalibrationReceipt, declaration: ScorerQualityReceipt) -> bool:
    policy = calibration.effective_policy
    if policy is None or policy.threshold != declaration.pass_threshold:
        return False
    return declaration.parameters is None or calibration.parameters == declaration.parameters


def _policy_matches_capture(policy: LocalQualityPolicy, capture: SkillPackageValidation) -> None:
    """Reject applied-policy contradictions observable in the captured manifest."""
    if capture.status != "pass":
        return
    paths = {item.path for item in capture.files}
    if not set(policy.required_files) <= paths or _reference_depth_exceeded(policy.max_reference_depth, paths):
        raise ValueError("applied policy contradicts passing captured files")


def _reference_depth_exceeded(maximum: int | None, paths: set[str]) -> bool:
    if maximum is None:
        return False
    return any(path.count("/") > maximum for path in paths if path.startswith("references/"))


def _review_matches_capture(
    receipt: ContentReviewResult | ContentReviewExecutionResult, capture: QualityStageReceipt
) -> None:
    """Bind passing review digests and actual reference coverage to captured files."""
    if receipt.status != "pass":
        return
    assessment = _passing_assessment(receipt)
    if not isinstance(capture, SkillPackageValidation):
        raise ValueError("passing review requires a captured manifest")
    files = {item.path: item.sha256 for item in capture.files}
    if not _assessment_matches_files(assessment, files):
        raise ValueError("passing review evidence and coverage must match the captured manifest")


def _passing_assessment(receipt: ContentReviewResult | ContentReviewExecutionResult) -> ContentReviewAssessment:
    review = receipt.review if isinstance(receipt, ContentReviewExecutionResult) else receipt
    if review is None or review.assessment is None:
        raise ValueError("passing review requires a captured manifest")
    return review.assessment


def _assessment_matches_files(assessment: ContentReviewAssessment, files: dict[str, str]) -> bool:
    expected = _reference_paths(files)
    reviewed = {item.path for item in assessment.items if item.dimension == "reference"}
    return reviewed == expected and _evidence_digests_match(assessment, files)


def _reference_paths(files: dict[str, str]) -> set[str]:
    return {path for path in files if path.startswith("references/")}


def _evidence_digests_match(assessment: ContentReviewAssessment, files: dict[str, str]) -> bool:
    return all(files.get(item.ref) == item.sha256 for item in assessment.evidence)


@dataclass(frozen=True, slots=True)
class _QualityEvidence:
    result: LocalCheckResultV2
    request: LocalCheckRequestV2
    expected: tuple[str, ...]
    receipts: Mapping[str, QualityStageReceipt]

    def stages_finished(self) -> bool:
        return len(self.result.stages) == len(self.expected)

    def stages_passed(self) -> bool:
        return all(stage.passed() for stage in self.result.stages)


def _verify_quality_result(result: LocalCheckResultV2) -> None:
    request = result.request
    if request is None:
        _verify_request_failure(result)
        return
    evidence = _ordered_evidence(result, request)
    mismatches = _verify_stage_evidence(evidence)
    _verify_final_captures(evidence)
    _verify_repeated_captures(evidence)
    if result.status == "local_checks_passed":
        _verify_passing_result(evidence)
    else:
        _verify_blocked_result(evidence, mismatches)


def _verify_request_failure(result: LocalCheckResultV2) -> None:
    if not _empty_blocked_result(result) or result.blocker is None:
        raise ValueError("invalid request requires an empty blocked result")
    if result.blocker.code not in {"invalid_quality_request", "unexpected_quality_baseline", "invalid_quality_input"}:
        raise ValueError("request blocker code must identify a request failure")


def _empty_blocked_result(result: LocalCheckResultV2) -> bool:
    return (
        result.status == "blocked"
        and result.blocked_stage == "request"
        and not result.stages
        and _empty_final_evidence(result)
    )


def _empty_final_evidence(result: LocalCheckResultV2) -> bool:
    return result.final_capture is None and result.baseline_final_capture is None and result.applied_policy is None


def _ordered_evidence(result: LocalCheckResultV2, request: LocalCheckRequestV2) -> _QualityEvidence:
    expected = tuple(result._stage_types)
    if request.intent != "update":
        expected = expected[1:]
    if tuple(stage.name for stage in result.stages) != expected[: len(result.stages)]:
        raise ValueError("quality stages must be an ordered prefix")
    receipts: dict[str, QualityStageReceipt] = {stage.name: stage.receipt for stage in result.stages}
    evidence = _QualityEvidence(result, request, expected, receipts)
    _verify_applied_policy(evidence)
    return evidence


def _verify_applied_policy(evidence: _QualityEvidence) -> None:
    policy = evidence.result.applied_policy
    if "intake" in evidence.receipts:
        if policy != evidence.request.policy:
            raise ValueError("quality evidence must retain the selected applied policy")
    elif policy is not None:
        raise ValueError("applied policy requires an observed intake stage")


def _verify_stage_evidence(evidence: _QualityEvidence) -> list[int]:
    mismatches: list[int] = []
    last = len(evidence.result.stages) - 1
    for index, stage in enumerate(evidence.result.stages):
        candidate = _expected_stage_candidate(evidence.request, stage)
        matched = stage.receipt.candidate == candidate
        if not matched:
            _verify_candidate_mismatch(evidence, index, last)
            mismatches.append(index)
        if index < last and not stage.passed():
            raise ValueError("quality workflow must stop at the first incomplete stage")
        _verify_stage_bindings(evidence, stage, matched)
    return mismatches


def _expected_stage_candidate(
    request: LocalCheckRequestV2, stage: LocalQualityStage
) -> PackageCandidateIdentity | None:
    return request.update_baseline if stage.name == "baseline" else request.candidate


def _verify_candidate_mismatch(evidence: _QualityEvidence, index: int, last: int) -> None:
    if evidence.result.blocked_stage != "candidate_changed" or index != last:
        raise ValueError("quality stage must bind the selected candidate")


def _verify_stage_bindings(evidence: _QualityEvidence, stage: LocalQualityStage, matched: bool) -> None:
    _verify_stage_capture_policy(evidence.request, stage, matched)
    _verify_coverage_plan(evidence.request, stage.receipt)
    if isinstance(stage.receipt, ScorerCalibrationReceipt) and matched:
        _calibration_matches_declaration(stage.receipt, evidence.receipts["scorer-quality"])
    if stage.name == "content-review":
        _verify_review_lane(evidence, stage.receipt, matched)


def _verify_stage_capture_policy(request: LocalCheckRequestV2, stage: LocalQualityStage, matched: bool) -> None:
    receipt = stage.receipt
    _verify_intake_context(receipt, request)
    if matched and stage.name in {"intake", "validate"}:
        capture = _validation_from_stage(receipt)
        if capture is not None:
            _policy_matches_capture(request.policy, capture)


def _verify_intake_context(receipt: QualityStageReceipt, request: LocalCheckRequestV2) -> None:
    if isinstance(receipt, SkillPackageIntakeReceipt) and receipt.context != request.intake:
        raise ValueError("intake receipt must retain the selected request context")


def _validation_from_stage(receipt: QualityStageReceipt) -> SkillPackageValidation | None:
    if isinstance(receipt, SkillPackageIntakeReceipt):
        return receipt.validation
    return receipt if isinstance(receipt, SkillPackageValidation) else None


def _verify_coverage_plan(request: LocalCheckRequestV2, receipt: QualityStageReceipt) -> None:
    if isinstance(receipt, ScenarioCoverageResult) and receipt.plan != request.coverage_plan:
        raise ValueError("coverage receipt must retain the selected request plan")


def _verify_review_lane(evidence: _QualityEvidence, receipt: QualityStageReceipt, matched: bool) -> None:
    observed = isinstance(receipt, ContentReviewExecutionResult)
    if observed != (evidence.request.content_review_mode == "observed"):
        raise ValueError("content evidence must match the selected review lane")
    if isinstance(receipt, (ContentReviewResult, ContentReviewExecutionResult)) and matched:
        _review_matches_capture(receipt, evidence.receipts["validate"])


def _verify_final_captures(evidence: _QualityEvidence) -> None:
    result, request = evidence.result, evidence.request
    if result.final_capture is not None or result.baseline_final_capture is not None:
        _require_capture_stage_completion(evidence)
    _verify_baseline_capture_presence(evidence)
    _verify_capture_candidate(result.final_capture, request.candidate, "final current capture")
    _verify_capture_candidate(result.baseline_final_capture, request.update_baseline, "final baseline capture")
    if result.final_capture is not None and result.final_capture.candidate == request.candidate:
        _policy_matches_capture(request.policy, result.final_capture)


def _require_capture_stage_completion(evidence: _QualityEvidence) -> None:
    if (
        evidence.result.blocked_stage == "candidate_changed"
        or not evidence.stages_finished()
        or not evidence.stages_passed()
    ):
        raise ValueError("final captures require every quality stage to pass")


def _verify_baseline_capture_presence(evidence: _QualityEvidence) -> None:
    result = evidence.result
    if evidence.request.intent != "update":
        if result.baseline_final_capture is not None:
            raise ValueError("only update intent permits a final baseline capture")
    elif result.final_capture is not None and result.baseline_final_capture is None:
        raise ValueError("update final baseline capture is required even when the current capture fails")


def _verify_capture_candidate(
    capture: SkillPackageValidation | None, expected: PackageCandidateIdentity | None, label: str
) -> None:
    if capture is None:
        return
    _validation_manifest_matches(capture)
    if (
        capture.candidate is not None
        and expected is not None
        and not _same_source_identity(capture.candidate, expected)
    ):
        raise ValueError(f"{label} must bind the selected source identity")


def _same_source_identity(actual: PackageCandidateIdentity, expected: PackageCandidateIdentity) -> bool:
    return actual.package_id == expected.package_id and actual.source_revision == expected.source_revision


def _verify_repeated_captures(evidence: _QualityEvidence) -> None:
    receipts, result = evidence.receipts, evidence.result
    intake = receipts.get("intake")
    initial = intake.validation if isinstance(intake, SkillPackageIntakeReceipt) else None
    _repeat_capture_agrees(initial, receipts.get("validate"))
    _repeat_capture_agrees(receipts.get("validate"), result.final_capture)
    _repeat_capture_agrees(receipts.get("baseline"), result.baseline_final_capture)


def _repeat_capture_agrees(first: QualityStageReceipt | None, second: QualityStageReceipt | None) -> None:
    if not isinstance(first, SkillPackageValidation) or not isinstance(second, SkillPackageValidation):
        return
    if not _captures_share_candidate(first, second):
        return
    if not _same_capture_metadata(first, second):
        raise ValueError("repeated validation captures must agree for an unchanged candidate")


def _captures_share_candidate(first: SkillPackageValidation, second: SkillPackageValidation) -> bool:
    return first.candidate is not None and first.candidate == second.candidate


def _same_capture_metadata(first: SkillPackageValidation, second: SkillPackageValidation) -> bool:
    if first.files != second.files or not _captured_identities_agree(first, second):
        return False
    return first.status != "pass" or second.status != "pass" or first == second


def _captured_identities_agree(first: SkillPackageValidation, second: SkillPackageValidation) -> bool:
    return first.identity is None or second.identity is None or first.identity == second.identity


def _captures_passed(evidence: _QualityEvidence) -> bool:
    request, result = evidence.request, evidence.result
    if not _unchanged_passing_capture(result.final_capture, request.candidate):
        return False
    return request.intent != "update" or _unchanged_passing_capture(
        result.baseline_final_capture, request.update_baseline
    )


def _unchanged_passing_capture(
    capture: SkillPackageValidation | None, candidate: PackageCandidateIdentity | None
) -> bool:
    return capture is not None and capture.status == "pass" and capture.candidate == candidate


def _verify_passing_result(evidence: _QualityEvidence) -> None:
    result = evidence.result
    if _has_stop_evidence(result) or not evidence.stages_finished():
        raise ValueError("passing quality workflow requires every stage")
    if not evidence.stages_passed():
        raise ValueError("passing quality workflow requires complete passing evidence")
    if not _captures_passed(evidence):
        raise ValueError("passing quality workflow requires unchanged final captures")


def _has_stop_evidence(result: LocalCheckResultV2) -> bool:
    return result.blocker is not None or result.blocked_stage is not None


def _verify_blocked_result(evidence: _QualityEvidence, mismatches: list[int]) -> None:
    result = evidence.result
    if result.blocker is None or result.blocked_stage is None:
        raise ValueError("blocked quality workflow requires a typed blocker and stage")
    code = result.blocker.code
    if result.blocked_stage == "candidate_changed":
        _require_candidate_change(result, code, mismatches)
    elif result.blocked_stage == "final-capture":
        _require_changed_final_capture(evidence, code)
    else:
        _require_stage_blocker(evidence, result.blocked_stage, code)


def _require_candidate_change(result: LocalCheckResultV2, code: str, mismatches: list[int]) -> None:
    if code != "quality_candidate_changed":
        raise ValueError("candidate change blocker code must match its failure")
    if mismatches != [len(result.stages) - 1]:
        raise ValueError("candidate change requires an actual last-stage mismatch")


def _require_changed_final_capture(evidence: _QualityEvidence, code: str) -> None:
    if code != "quality_final_capture_changed":
        raise ValueError("final capture blocker code must match its failure")
    if evidence.result.final_capture is None or _captures_passed(evidence):
        raise ValueError("final capture blocker requires failed or changed capture evidence")


def _require_stage_blocker(evidence: _QualityEvidence, blocked_stage: str, code: str) -> None:
    if code == "quality_input_missing":
        _require_missing_stage_input(evidence, blocked_stage)
        return
    if not _last_stage_incomplete(evidence.result, blocked_stage):
        raise ValueError("blocked workflow must identify the first incomplete stage")
    if code != "quality_stage_incomplete":
        raise ValueError("incomplete stage blocker code must match its failure")


def _last_stage_incomplete(result: LocalCheckResultV2, stage: str) -> bool:
    return bool(result.stages) and result.stages[-1].name == stage and not result.stages[-1].passed()


def _require_missing_stage_input(evidence: _QualityEvidence, blocked_stage: str) -> None:
    if blocked_stage not in {"baseline", "content-review"}:
        raise ValueError("missing input requires an input-dependent stage")
    if not _next_stage_is(evidence, blocked_stage):
        raise ValueError("missing stage input must stop before the next stage")
    if not evidence.stages_passed():
        raise ValueError("missing stage input requires passing upstream evidence")


def _next_stage_is(evidence: _QualityEvidence, stage: str) -> bool:
    completed = len(evidence.result.stages)
    return completed < len(evidence.expected) and stage == evidence.expected[completed]
