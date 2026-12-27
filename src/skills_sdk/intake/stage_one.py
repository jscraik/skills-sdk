"""Read-only Stage 1 intake for the supported local quality routes."""

from __future__ import annotations

from typing import Literal, cast

from pydantic import BaseModel

from skills_sdk.intake.stage_one_contracts import (
    IntakeGate,
    StageOneBaseline,
    StageOneBinding,
    StageOneBlocked,
    StageOneEvidenceVerifier,
    StageOneHandoff,
    StageOnePluginHandoff,
    StageOneReady,
    StageOneRequest,
    StageOneResult,
    StageOneSelection,
    StageOneSkillHandoff,
    StageOneSubject,
)
from skills_sdk.intake.stage_one_evidence import (
    _Admission,
    _admitted_context,
    _confirm,
    _open_view,
    _resolve_ownership,
    _verify_evidence,
)
from skills_sdk.models.content_review import ContentReviewAssessment
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.plugin_presentation import PluginPresentationRequest
from skills_sdk.models.plugin_quality import (
    PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES,
    PLUGIN_QUALITY_REQUEST_MAX_BYTES,
    PluginQualityRequest,
    PluginQualityRequestV4,
    bounded_json_size,
)
from skills_sdk.models.plugin_quality_bindings import _matches_plugin_capture_pins, _plugin_quality_capture_policy
from skills_sdk.models.plugin_quality_envelope import _envelope_is_safe
from skills_sdk.models.quality_workflow import LocalCheckRequestV2
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package
from skills_sdk.validation.plugin_capture import distinct_plugin_roots
from skills_sdk.validation.plugin_package import validate_plugin_package

type _Capture = PluginPackageValidation | SkillPackageValidation
type _Contexts = tuple[SkillPackageIntakeContext, ...]


def stage_one_intake(request: object, *, verifier: StageOneEvidenceVerifier) -> StageOneResult:
    """Capture source and check admission before forwarding to an existing quality service."""
    selected = _request(request)
    if isinstance(selected, StageOneBlocked):
        return selected
    capture = _capture(selected)
    if isinstance(capture, StageOneBlocked):
        return capture
    prepared = _selection(selected, capture)
    if isinstance(prepared, StageOneBlocked):
        return prepared
    return _admit(selected, prepared, verifier)


def _request(request: object) -> StageOneRequest | StageOneBlocked:
    try:
        selected = StageOneRequest.model_validate(request)
    except (ValueError, TypeError, RecursionError):
        return StageOneBlocked("A", "stage_one_invalid_request")
    return _check_route(selected)


def _check_route(selected: StageOneRequest) -> StageOneRequest | StageOneBlocked:
    if not _supported_route(selected):
        return _stop(selected, "A", "stage_one_unsupported_route")
    if (selected.baseline is not None) != (selected.intent == "update"):
        return _stop(selected, "A", "stage_one_baseline_presence")
    if not (_valid_pins(selected) and _valid_source_context(selected)):
        return _stop(selected, "A", "stage_one_invalid_request")
    return selected


def _supported_route(request: StageOneRequest) -> bool:
    return request.source_family == "repository" and (
        request.kind == "skill" or request.intent != "update" or request.baseline is not None
    )


def _valid_pins(request: StageOneRequest) -> bool:
    if request.kind == "skill":
        return request.mode_manifest_sha256 is None and not request.children
    return request.mode_manifest_sha256 is not None


def _valid_source_context(request: StageOneRequest) -> bool:
    if request.intake.source_revision != request.candidate.source_revision:
        return False
    return all(_valid_child_context(request, child.path, child.intake) for child in request.children)


def _valid_child_context(request: StageOneRequest, path: str, child: SkillPackageIntakeContext) -> bool:
    return (
        child.source_repository == request.intake.source_repository
        and child.source_revision == request.intake.source_revision
        and child.source_path == f"{request.intake.source_path}/{path}"
    )


def _capture(request: StageOneRequest) -> _Capture | StageOneBlocked:
    captured = _capture_source(request)
    if captured.status != "pass":
        return _capture_failure("B", captured, captured.candidate)
    return _check_capture(request, captured)


def _check_capture(request: StageOneRequest, captured: _Capture) -> _Capture | StageOneBlocked:
    if captured.candidate != request.candidate:
        return StageOneBlocked("B", "stage_one_candidate_mismatch", candidate=captured.candidate)
    if isinstance(captured, PluginPackageValidation) and not _plugin_pins_match(request, captured):
        return _stop(request, "B", "stage_one_plugin_binding_mismatch")
    if not _supported_capture(captured):
        return _stop(request, "C", "stage_one_unsupported_profile")
    return captured


def _capture_failure(
    gate: IntakeGate, capture: _Capture, candidate: PackageCandidateIdentity | None
) -> StageOneBlocked:
    first = next(item for item in capture.findings if item.severity == "blocker")
    return StageOneBlocked(gate, first.code, first.evidence_refs, candidate)


def _capture_source(request: StageOneRequest) -> _Capture:
    revision = request.candidate.source_revision
    if request.kind == "plugin":
        return validate_plugin_package(request.root, source_revision=revision, policy=_plugin_quality_capture_policy())
    return validate_skill_package(
        request.root, source_revision=revision, policy=SkillValidationPolicy(**request.skill_policy.model_dump())
    )


def _plugin_pins_match(request: StageOneRequest, capture: PluginPackageValidation) -> bool:
    expected = tuple((child.path, child.candidate) for child in request.children)
    return _matches_plugin_capture_pins(capture, request.mode_manifest_sha256, expected)


def _supported_capture(capture: _Capture) -> bool:
    files = {file.path for file in capture.files}
    if isinstance(capture, PluginPackageValidation):
        return bool(capture.skills) and "mcp.json" not in files
    return "plugin.json" not in files


def _prior_capture(request: StageOneRequest, baseline: StageOneBaseline) -> _Capture:
    revision = baseline.candidate.source_revision
    if request.kind == "plugin":
        return validate_plugin_package(baseline.root, source_revision=revision, policy=_plugin_quality_capture_policy())
    return validate_skill_package(baseline.root, source_revision=revision)


def _capture_baseline(request: StageOneRequest) -> _Capture | StageOneBlocked | None:
    baseline = request.baseline
    if baseline is None:
        return None
    actual = _prior_capture(request, baseline)
    if actual.status != "pass":
        return _capture_failure("D", actual, request.candidate)
    if actual.candidate != baseline.candidate:
        return _stop(request, "D", "stage_one_baseline_mismatch")
    return _check_prior_profile(request, actual, baseline)


def _check_prior_profile(
    request: StageOneRequest, actual: _Capture, baseline: StageOneBaseline
) -> _Capture | StageOneBlocked:
    if request.kind == "plugin" and not distinct_plugin_roots(request.root, baseline.root):
        return _stop(request, "D", "stage_one_baseline_mismatch")
    if baseline.candidate.package_id != request.candidate.package_id:
        return _stop(request, "D", "stage_one_baseline_mismatch")
    if not _supported_capture(actual):
        return _stop(request, "D", "stage_one_unsupported_profile")
    return actual


def _selection(request: StageOneRequest, capture: _Capture) -> StageOneSelection | StageOneBlocked:
    """Build the selection from a capture whose root and child identities matched the pins."""
    baseline = _capture_baseline(request)
    if isinstance(baseline, StageOneBlocked):
        return baseline
    binding = StageOneBinding(
        intent=request.intent,
        candidate=cast(PackageCandidateIdentity, capture.candidate),
        mode_manifest_sha256=capture.mode_manifest_sha256 if isinstance(capture, PluginPackageValidation) else None,
        baseline=baseline.candidate if baseline else None,
        baseline_mode_manifest_sha256=baseline.mode_manifest_sha256
        if isinstance(baseline, PluginPackageValidation)
        else None,
    )
    return StageOneSelection(binding=binding, subjects=_subjects(request, capture, binding.candidate))


def _subjects(
    request: StageOneRequest, capture: _Capture, candidate: PackageCandidateIdentity
) -> tuple[StageOneSubject, ...]:
    children = _children(request, capture)
    child_files = {path for child in children for path in child.files}
    root = StageOneSubject(
        repository=request.intake.source_repository,
        source_path=request.intake.source_path,
        candidate=candidate,
        requested_owner=request.intake.owner.owner,
        requested_rights=request.intake.owner.rights,
        files=tuple(file.path for file in capture.files if file.path not in child_files),
    )
    return root, *children


def _children(request: StageOneRequest, capture: _Capture) -> tuple[StageOneSubject, ...]:
    if not isinstance(capture, PluginPackageValidation):
        return ()
    return tuple(
        StageOneSubject(
            repository=pin.intake.source_repository,
            source_path=pin.intake.source_path,
            child_path=child.path,
            candidate=cast(PackageCandidateIdentity, child.validation.candidate),
            requested_owner=pin.intake.owner.owner,
            requested_rights=pin.intake.owner.rights,
            files=tuple(f"{child.path}/{file.path}" for file in child.validation.files),
        )
        for pin, child in zip(request.children, capture.skills, strict=True)
    )


def _admit(
    request: StageOneRequest, selection: StageOneSelection, verifier: StageOneEvidenceVerifier
) -> StageOneResult:
    view = _open_view(selection, verifier)
    if isinstance(view, StageOneBlocked):
        return view
    admission = _Admission(selection, view)
    if problem := _verify_evidence(admission):
        return problem
    if ownership := _resolve_ownership(admission):
        return ownership
    return _prepare_ready(request, admission, verifier)


def _prepare_ready(
    request: StageOneRequest, admission: _Admission, verifier: StageOneEvidenceVerifier
) -> StageOneResult:
    original = (request.intake, *(child.intake for child in request.children))
    contexts = _derived_contexts(request.kind, admission, original)
    if isinstance(contexts, StageOneBlocked):
        return contexts
    handoff = _quality_handoff(request, admission.selection, contexts)
    if handoff is None:
        return admission.stop("G", "stage_one_quality_inputs_invalid")
    return _ready(admission, handoff, verifier)


def _derived_contexts(
    kind: Literal["skill", "plugin"], admission: _Admission, original: _Contexts
) -> _Contexts | StageOneBlocked:
    first = int(kind == "plugin")
    try:
        return tuple(
            _admitted_context(context, item)
            for context, item in zip(original[first:], admission.view.subjects[first:], strict=True)
        )
    except (ValueError, TypeError):
        return admission.stop("F", "stage_one_intake_not_admitted")


def _ready(admission: _Admission, handoff: StageOneHandoff, verifier: StageOneEvidenceVerifier) -> StageOneResult:
    confirmed = _confirm(admission, verifier)
    if isinstance(confirmed, StageOneBlocked):
        return confirmed
    return StageOneReady(admission.selection, admission.view, confirmed.confirmed_at, handoff)


def _stop(request: StageOneRequest, gate: IntakeGate, code: str, refs: tuple[str, ...] = ()) -> StageOneBlocked:
    return StageOneBlocked(gate, code, refs, request.candidate)


def _quality_handoff(
    request: StageOneRequest, selection: StageOneSelection, contexts: _Contexts
) -> StageOneHandoff | None:
    try:
        if request.kind == "skill":
            return _skill_handoff(request, selection.binding, contexts[0])
        return _plugin_handoff(request, selection, contexts)
    except (ValueError, TypeError, RecursionError):
        return None


def _skill_handoff(
    request: StageOneRequest, binding: StageOneBinding, context: SkillPackageIntakeContext
) -> StageOneSkillHandoff:
    supplied = _read_model(LocalCheckRequestV2, request.quality_request)
    baseline = request.baseline
    if not _matches_skill_route(request, binding, supplied):
        raise ValueError("standalone quality request uses different capture settings")
    quality = _bind_skill_request(supplied, binding.candidate, binding.intent, context)
    return StageOneSkillHandoff(
        request.root, quality, _assessment(request.assessment, quality.candidate), baseline.root if baseline else None
    )


def _matches_skill_route(request: StageOneRequest, binding: StageOneBinding, supplied: LocalCheckRequestV2) -> bool:
    return (
        supplied.update_baseline == binding.baseline
        and supplied.policy == request.skill_policy
        and request.assessments is None
        and request.presentation_request is None
    )


def _bind_skill_request(
    supplied: LocalCheckRequestV2, candidate: PackageCandidateIdentity, intent: str, context: SkillPackageIntakeContext
) -> LocalCheckRequestV2:
    if supplied.candidate != candidate or supplied.intent != intent or supplied.content_review_mode != "supplied":
        raise ValueError("quality request does not bind the supplied lane and candidate")
    if supplied.intake.model_dump(exclude={"checks"}) != context.model_dump(exclude={"checks"}):
        raise ValueError("quality request does not bind the admitted repository context")
    return LocalCheckRequestV2.model_validate({**supplied.model_dump(mode="python"), "intake": context})


def _read_model[T: BaseModel](model: type[T], supplied: object) -> T:
    """Revalidate models without silently accepting another contract version."""
    if isinstance(supplied, BaseModel):
        if type(supplied) is not model:
            raise ValueError("unexpected quality contract model")
        supplied = supplied.model_dump(mode="python", warnings="error")
    return model.model_validate(supplied)


def _assessment(supplied: object, candidate: PackageCandidateIdentity) -> ContentReviewAssessment:
    assessment = _read_model(ContentReviewAssessment, supplied)
    if assessment.candidate != candidate:
        raise ValueError("assessment does not bind the selected candidate")
    return assessment


def _plugin_handoff(
    request: StageOneRequest, selection: StageOneSelection, contexts: _Contexts
) -> StageOnePluginHandoff:
    supplied = _plugin_request(request, selection.binding)
    if request.assessment is not None or not _matches_plugin_route(selection, supplied):
        raise ValueError("plugin quality request does not bind the captured root and children")
    quality = _bind_plugin_request(selection, supplied, contexts)
    assessment_items = _plugin_assessments(request.assessments, quality)
    return StageOnePluginHandoff(
        request.root,
        quality,
        assessment_items,
        _presentation_request(request, quality),
        baseline_root=request.baseline.root if request.baseline else None,
    )


def _plugin_request(request: StageOneRequest, binding: StageOneBinding) -> PluginQualityRequest:
    if binding.intent != "update":
        return _read_model(PluginQualityRequest, request.quality_request)
    supplied = _read_model(PluginQualityRequestV4, request.quality_request)
    if supplied.baseline.candidate != binding.baseline:
        raise ValueError("plugin baseline identity mismatch")
    if supplied.baseline.mode_manifest_sha256 != binding.baseline_mode_manifest_sha256:
        raise ValueError("plugin baseline mode mismatch")
    return supplied


def _matches_plugin_route(selection: StageOneSelection, supplied: PluginQualityRequest) -> bool:
    root_matches = (supplied.candidate, supplied.mode_manifest_sha256) == (
        selection.binding.candidate,
        selection.binding.mode_manifest_sha256,
    )
    return root_matches and tuple(child.path for child in supplied.children) == tuple(
        subject.child_path for subject in selection.subjects[1:]
    )


def _bind_plugin_request(
    selection: StageOneSelection, supplied: PluginQualityRequest, contexts: _Contexts
) -> PluginQualityRequest:
    intent = selection.binding.intent
    children = [
        {"path": child.path, "request": _bind_skill_request(child.request, subject.candidate, intent, context)}
        for child, subject, context in zip(supplied.children, selection.subjects[1:], contexts, strict=True)
    ]
    return type(supplied).model_validate({**supplied.model_dump(mode="python"), "children": children})


def _plugin_assessments(
    loaded: object, quality: PluginQualityRequest
) -> tuple[tuple[str, ContentReviewAssessment], ...]:
    if type(loaded) is not dict or set(loaded) != {child.path for child in quality.children}:
        raise ValueError("exactly one supplied assessment is required per captured child")
    bounded_json_size(loaded, PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES)
    bundle = cast(dict[str, object], loaded)
    items = tuple((child.path, _assessment(bundle[child.path], child.request.candidate)) for child in quality.children)
    bounded_json_size(dict(items), PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES)
    return items


def _presentation_request(request: StageOneRequest, quality: PluginQualityRequest) -> PluginPresentationRequest:
    bounded_json_size(request.presentation_request, PLUGIN_QUALITY_REQUEST_MAX_BYTES)
    if not _envelope_is_safe(request.presentation_request, PLUGIN_QUALITY_REQUEST_MAX_BYTES):
        raise ValueError("presentation request text must be redaction-safe")
    supplied = _read_model(PluginPresentationRequest, request.presentation_request)
    if supplied.candidate != quality.candidate or supplied.mode_manifest_sha256 != quality.mode_manifest_sha256:
        raise ValueError("presentation request does not bind captured plugin content and modes")
    return supplied


__all__ = ["stage_one_intake"]
