"""Read-only whole-plugin composition of accepted quality and presentation services."""

from __future__ import annotations

import asyncio
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from skills_sdk.core._workers import submit_bounded
from skills_sdk.evaluation.quality_workflow import check_local_quality
from skills_sdk.models.content_review import ContentReviewAssessment
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.plugin_presentation import PluginPresentationCheck, PluginPresentationRequest
from skills_sdk.models.plugin_quality import (
    PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES,
    PLUGIN_QUALITY_REQUEST_MAX_BYTES,
    PluginQualityRequest,
    PluginQualityRequestV2,
    PluginQualityRequestV3,
    PluginQualityRequestV4,
    PluginQualityResult,
    PluginQualityResultV2,
    PluginQualityResultV3,
    PluginQualityResultV4,
    _canonical_quality_request,
    _capture_metadata_is_safe,
    _child_metadata_is_safe,
    _presentation_metadata_is_safe,
    _public_envelope_is_safe,
    bounded_json_size,
    supported_quality_root,
)
from skills_sdk.models.plugin_quality_bindings import _plugin_quality_capture_policy
from skills_sdk.models.quality_workflow import LocalCheckResultV2
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation.plugin_capture import distinct_plugin_roots
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.plugin_presentation import check_plugin_presentation


@dataclass
class _WorkerState:
    """Own the process-local executor and its matching admission capacity."""

    slots: threading.BoundedSemaphore = field(default_factory=lambda: threading.BoundedSemaphore(2))
    executor: ThreadPoolExecutor = field(
        default_factory=lambda: ThreadPoolExecutor(max_workers=2, thread_name_prefix="plugin-quality")
    )


_WORK_STATE = _WorkerState()


def _reset_workers_after_fork() -> None:
    """Replace inherited thread references and admission state in the forked child."""
    fresh = _WorkerState()
    _WORK_STATE.slots = fresh.slots
    _WORK_STATE.executor = fresh.executor


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_workers_after_fork)


def _assessments_within_budget(supplied: object, selected: PluginQualityRequest) -> bool:
    """Charge raw and normalized JSON for the same set of requested children."""
    if type(supplied) is not dict or not _assessment_keys_match(cast(dict[object, object], supplied), selected):
        return False
    try:
        bounded_json_size(supplied, PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES)
        normalized = _normalize_assessments(cast(dict[str, object], supplied))
        bounded_json_size(normalized, PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES)
    except (ValueError, TypeError, RecursionError):
        return False
    return True


def _assessment_keys_match(supplied: dict[object, object], selected: PluginQualityRequest) -> bool:
    if len(supplied) > len(selected.children):
        return False
    selected_paths = {child.path for child in selected.children}
    return all(path in selected_paths for path in supplied)


def _normalize_assessments(supplied: dict[str, object]) -> dict[str, object]:
    normalized: dict[str, object] = {}
    for path, value in supplied.items():
        assessment = _parse_assessment(value)
        if assessment is not None:
            normalized[path] = assessment.model_dump(mode="json")
    return normalized


def _parse_assessment(value: object) -> ContentReviewAssessment | None:
    try:
        if isinstance(value, ContentReviewAssessment):
            if type(value) is not ContentReviewAssessment:
                return None
            value = value.model_dump(mode="python", warnings="error")
        return ContentReviewAssessment.model_validate(value)
    except (ValueError, TypeError, RecursionError):
        # Invalid individual evidence still stops in its existing child review stage.
        return None


def _result_model(request: object) -> type[PluginQualityResult]:
    if isinstance(request, PluginQualityRequestV4):
        return PluginQualityResultV4
    if isinstance(request, PluginQualityRequestV3):
        return PluginQualityResultV3
    if isinstance(request, PluginQualityRequestV2):
        return PluginQualityResultV2
    return PluginQualityResult


def _block(code: str, **evidence: object) -> PluginQualityResult:
    """Retain portable first-stop evidence with bounded public text."""
    envelope = _blocked_envelope(code, evidence)
    if evidence and not _public_envelope_is_safe(envelope):
        return _block("plugin_quality_input_invalid")
    try:
        return _result_model(evidence.get("request")).model_validate(envelope)
    except ValueError:
        if not evidence:
            raise
        return _block("plugin_quality_input_invalid")


def _blocked_envelope(code: str, evidence: dict[str, object]) -> dict[str, object]:
    return {
        **evidence,
        "status": "blocked",
        "blocker": {
            "code": code,
            "message": "Whole-plugin quality stopped; inspect retained evidence and correct the named gate.",
        },
    }


_REQUEST_MODELS: dict[object, type[PluginQualityRequest]] = {
    "plugin-quality-request/v2": PluginQualityRequestV2,
    "plugin-quality-request/v3": PluginQualityRequestV3,
    "plugin-quality-request/v4": PluginQualityRequestV4,
}


def _prepare_quality_request(request: object, presentation: object) -> PluginQualityRequest | PluginQualityResult:
    try:
        if not _safe_presentation_input(presentation):
            return _block("plugin_quality_input_invalid")
        payload = _canonical_quality_request(request)
        schema = payload.get("schema_version") if isinstance(payload, dict) else None
        return _REQUEST_MODELS.get(schema, PluginQualityRequest).model_validate(payload)
    except (ValueError, TypeError, RecursionError):
        return _block("plugin_quality_request_invalid")


def _safe_presentation_input(presentation: object) -> bool:
    if presentation is None:
        return True
    bounded_json_size(presentation, PLUGIN_QUALITY_REQUEST_MAX_BYTES)
    return _public_envelope_is_safe(presentation)


@dataclass(frozen=True, slots=True)
class _PluginQualityRun:
    root: Path
    request: PluginQualityRequest
    initial: PluginPackageValidation
    evidence: dict[str, object]
    baseline_root: Path | None

    @property
    def revision(self) -> str:
        return self.request.candidate.source_revision

    def block(self, code: str) -> PluginQualityResult:
        return _block(code, **self.evidence)


async def _check_plugin_quality(
    plugin_root: Path,
    request: object,
    *,
    assessments: dict[str, object] | None = None,
    presentation_request: object = None,
    baseline_root: Path | None = None,
) -> PluginQualityResult:
    """Compose candidate-bound root, child, and presentation checks."""
    run = _prepare_quality_run(plugin_root, request, presentation_request, baseline_root)
    if isinstance(run, PluginQualityResult):
        return run
    supplied = {} if assessments is None else assessments
    return await _check_captured_plugin(run, supplied, presentation_request)


def _prepare_quality_run(
    root: Path, request: object, presentation: object, baseline: Path | None
) -> _PluginQualityRun | PluginQualityResult:
    selected = _prepare_quality_request(request, presentation)
    if isinstance(selected, PluginQualityResult):
        return selected
    if baseline is not None and not isinstance(selected, PluginQualityRequestV4):
        return _block("plugin_quality_request_invalid")
    initial = _capture_quality_root(root, selected)
    if not _capture_metadata_is_safe(initial):
        return _block("plugin_quality_input_invalid")
    evidence: dict[str, object] = {"request": selected, "initial_capture": initial}
    return _PluginQualityRun(root, selected, initial, evidence, baseline)


def _baseline_matches(run: _PluginQualityRun) -> bool:
    """Compare the live prior tree, including root assets and file modes."""
    if not isinstance(run.request, PluginQualityRequestV4):
        return True
    return matches_plugin_baseline(run.root, run.baseline_root, run.request.baseline)


def matches_plugin_baseline(current: Path, prior: Path | None, expected: PluginPackageValidation | None) -> bool:
    """Require the same verified, separate prior tree at quality and admission handoff."""
    if prior is None or expected is None or expected.candidate is None:
        return False
    if not distinct_plugin_roots(current, prior):
        return False
    return expected == validate_plugin_package(
        prior, source_revision=expected.candidate.source_revision, policy=_plugin_quality_capture_policy()
    )


def _capture_quality_root(root: Path, request: PluginQualityRequest) -> PluginPackageValidation:
    return validate_plugin_package(
        root,
        source_revision=request.candidate.source_revision,
        policy=_plugin_quality_capture_policy(),
    )


async def _check_captured_plugin(
    run: _PluginQualityRun, supplied: dict[str, object], presentation: object
) -> PluginQualityResult:
    stopped = _check_run_inputs(run, supplied)
    if stopped is None:
        stopped = await _check_children(run, supplied)
    if stopped is None:
        stopped = _check_presentation(run, presentation)
    return stopped if stopped is not None else _finish_quality_run(run)


def _check_run_inputs(run: _PluginQualityRun, supplied: dict[str, object]) -> PluginQualityResult | None:
    if not supported_quality_root(run.request, run.initial):
        return run.block("plugin_quality_root_mismatch")
    if not _baseline_matches(run):
        return run.block("plugin_quality_baseline_mismatch")
    if not _assessments_within_budget(supplied, run.request):
        return run.block("plugin_quality_assessments_invalid")
    return None


async def _check_children(run: _PluginQualityRun, supplied: dict[str, object]) -> PluginQualityResult | None:
    children: list[LocalCheckResultV2] = []
    for child in run.request.children:
        baseline = run.baseline_root / child.path if run.baseline_root is not None else None
        result = await check_local_quality(
            run.root / child.path, child.request, assessment=supplied.get(child.path), baseline_root=baseline
        )
        if not _child_metadata_is_safe(result):
            return _block("plugin_quality_input_invalid")
        children.append(result)
        run.evidence["children"] = tuple(children)
        if result.status != "local_checks_passed":
            return run.block("plugin_quality_child_blocked")
    return None


def _check_presentation(run: _PluginQualityRun, request: object) -> PluginQualityResult | None:
    if request is None:
        return run.block("plugin_quality_presentation_missing")
    supplied = cast(PluginPresentationRequest | dict[str, object], request)
    presentation = check_plugin_presentation(run.root, request=supplied, source_revision=run.revision)
    if not _presentation_metadata_is_safe(presentation):
        return _block("plugin_quality_input_invalid")
    run.evidence["presentation"] = presentation
    if not _presentation_passed(presentation, run.request):
        return run.block("plugin_quality_presentation_blocked")
    return None


def _presentation_passed(presentation: PluginPresentationCheck, request: PluginQualityRequest) -> bool:
    return (
        presentation.status == "pass"
        and presentation.candidate == request.candidate
        and presentation.mode_manifest_sha256 == request.mode_manifest_sha256
    )


def _finish_quality_run(run: _PluginQualityRun) -> PluginQualityResult:
    baseline_matches = _baseline_matches(run)
    final = validate_plugin_package(run.root, source_revision=run.revision, policy=run.initial.policy)
    if not _capture_metadata_is_safe(final):
        return _block("plugin_quality_input_invalid")
    if _final_identity_changed(final, run.request):
        final = _blocked_final_capture(run.initial.policy)
    run.evidence["final_capture"] = final
    if final != run.initial:
        return run.block("plugin_quality_source_changed")
    return _passing_quality_result(run, baseline_matches=baseline_matches)


def _final_identity_changed(final: PluginPackageValidation, request: PluginQualityRequest) -> bool:
    candidate = final.candidate
    return candidate is not None and (
        candidate.package_id != request.candidate.package_id
        or candidate.source_revision != request.candidate.source_revision
    )


def _blocked_final_capture(policy: PluginValidationPolicy) -> PluginPackageValidation:
    finding = SkillPackageFinding(
        code="plugin_quality_source_changed",
        severity=ValidationSeverity.BLOCKER,
        message="Final source capture no longer resolves the selected plugin identity.",
        evidence_refs=("plugin.json",),
    )
    return PluginPackageValidation(status="blocked", policy=policy, findings=(finding,))


def _passing_quality_result(run: _PluginQualityRun, *, baseline_matches: bool) -> PluginQualityResult:
    if isinstance(run.request, PluginQualityRequestV4):
        if not baseline_matches:
            return run.block("plugin_quality_baseline_changed")
        run.evidence["baseline_final_capture"] = run.request.baseline
    envelope = {**run.evidence, "status": "local_checks_passed"}
    if not _public_envelope_is_safe(envelope):
        return _block("plugin_quality_input_invalid")
    try:
        return _result_model(run.request).model_validate(envelope)
    except ValueError:
        return _block("plugin_quality_input_invalid")


def _run_plugin_quality(
    plugin_root: Path,
    request: object,
    assessments: dict[str, object] | None,
    presentation_request: object,
    baseline_root: Path | None = None,
) -> PluginQualityResult:
    workflow = _check_plugin_quality(
        plugin_root,
        request,
        assessments=assessments,
        presentation_request=presentation_request,
        baseline_root=baseline_root,
    )
    return asyncio.run(workflow)


async def check_plugin_quality(
    plugin_root: Path,
    request: object,
    *,
    assessments: dict[str, object] | None = None,
    presentation_request: object = None,
    baseline_root: Path | None = None,
) -> PluginQualityResult:
    """Run in a bounded worker that can finish after caller cancellation."""
    future = _submit_plugin_quality(plugin_root, request, assessments, presentation_request, baseline_root)
    if future is None:
        return _block("plugin_quality_capacity_exceeded")
    return await asyncio.wrap_future(future)


def _submit_plugin_quality(
    root: Path, request: object, assessments: dict[str, object] | None, presentation: object, baseline: Path | None
) -> Future[PluginQualityResult] | None:
    return submit_bounded(
        _WORK_STATE.executor,
        _WORK_STATE.slots,
        lambda: _run_plugin_quality(root, request, assessments, presentation, baseline),
    )


__all__ = ["check_plugin_quality"]
