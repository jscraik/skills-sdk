"""Bind each retained local-quality stage to its root and child evidence."""

from __future__ import annotations

from typing import TYPE_CHECKING

from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_distinct_portable_restore_paths
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginPackageValidation, PluginSkillBinding, PluginValidationPolicy
from skills_sdk.models.plugin_presentation import PluginPresentationCheck
from skills_sdk.models.quality_workflow import LocalCheckResultV2

if TYPE_CHECKING:
    from skills_sdk.models.plugin_quality import PluginQualityChild, PluginQualityRequest, PluginQualityResult


_BLOCKER_CODES = frozenset(
    {
        "plugin_quality_input_invalid",
        "plugin_quality_request_invalid",
        "plugin_quality_capacity_exceeded",
        "plugin_quality_root_mismatch",
        "plugin_quality_assessments_invalid",
        "plugin_quality_child_blocked",
        "plugin_quality_presentation_missing",
        "plugin_quality_presentation_blocked",
        "plugin_quality_source_changed",
    }
)
_SUCCESS_EVIDENCE = ("request", "initial_capture", "children", "presentation", "final_capture")


def supported_quality_root(request: PluginQualityRequest, capture: PluginPackageValidation) -> bool:
    """Join the skill-only supported profile to exact root and child identities."""
    return (
        capture.status == "pass"
        and _skill_only_policy(capture)
        and _matches_quality_capture(request, capture)
        and _restorable_inventory(capture)
        and _supported_root_manifest(request, capture)
    )


def _restorable_inventory(capture: PluginPackageValidation) -> bool:
    """The full release must preserve shared resources as well as each skill."""
    try:
        require_distinct_portable_restore_paths(tuple(item.path for item in capture.files), include_parents=True)
    except ContractError:
        return False
    return True


def _plugin_quality_capture_policy() -> PluginValidationPolicy:
    """Require the manifest metadata shared by plugin quality and its intake handoff."""
    return PluginValidationPolicy(require_version=True, require_description=True)


def _skill_only_policy(capture: PluginPackageValidation) -> bool:
    return capture.policy.require_version and capture.policy.require_description


def _root_identity_matches(request: PluginQualityRequest, capture: PluginPackageValidation) -> bool:
    return capture.candidate == request.candidate and capture.mode_manifest_sha256 == request.mode_manifest_sha256


def _matches_quality_capture(request: PluginQualityRequest, capture: PluginPackageValidation) -> bool:
    expected = tuple((child.path, child.request.candidate) for child in request.children)
    return capture.candidate == request.candidate and _matches_plugin_capture_pins(
        capture, request.mode_manifest_sha256, expected
    )


def _matches_plugin_capture_pins(
    capture: PluginPackageValidation,
    expected_modes: str | None,
    expected_children: tuple[tuple[str, PackageCandidateIdentity], ...],
) -> bool:
    """Compare mode and ordered child pins against an already captured plugin."""
    observed_children = tuple((child.path, child.validation.candidate) for child in capture.skills)
    return capture.mode_manifest_sha256 == expected_modes and observed_children == expected_children


def _has_mcp(capture: PluginPackageValidation) -> bool:
    return any(item.path == "mcp.json" for item in capture.files)


def _supported_root_manifest(request: PluginQualityRequest, capture: PluginPackageValidation) -> bool:
    from skills_sdk.models.plugin_quality import PluginQualityRequestV2

    if _has_mcp(capture):
        return False
    if not isinstance(request, PluginQualityRequestV2):
        return True
    return capture.manifest is not None and capture.manifest.version == request.source_snapshot.version


def _check_presentation_revision(result: PluginQualityResult) -> None:
    request = result.request
    presentation = result.presentation
    if request is None or presentation is None or presentation.candidate is None:
        return
    if presentation.candidate.source_revision != request.candidate.source_revision:
        raise ValueError("plugin presentation must retain the selected source revision")


def _children_complete(result: PluginQualityResult) -> bool:
    return (
        result.request is not None
        and len(result.children) == len(result.request.children)
        and all(child.status == "local_checks_passed" for child in result.children)
    )


def _presentation_bound(result: PluginQualityResult) -> bool:
    presentation, request = result.presentation, result.request
    return (
        presentation is not None
        and request is not None
        and presentation.status == "pass"
        and _presentation_identity_matches(presentation, request)
    )


def _presentation_identity_matches(presentation: PluginPresentationCheck, request: PluginQualityRequest) -> bool:
    return (
        presentation.candidate == request.candidate
        and presentation.mode_manifest_sha256 == request.mode_manifest_sha256
    )


_EARLY_BLOCKERS = {"plugin_quality_input_invalid", "plugin_quality_request_invalid", "plugin_quality_capacity_exceeded"}
_ROOT_EVIDENCE = {"request", "initial_capture"}
_CHILD_EVIDENCE = _ROOT_EVIDENCE | {"children"}


def _require_blocker_stage(result: PluginQualityResult) -> None:
    """Bind each typed first-stop code to the evidence that phase actually retains."""
    assert result.blocker is not None
    code = result.blocker.code
    if code not in _BLOCKER_CODES:
        raise ValueError("plugin quality blocker code is not part of this contract")
    retained = _retained_stages(result)
    if not _valid_stop(result, code, retained):
        raise ValueError("plugin quality blocker code must match its retained stage evidence")
    if code == "plugin_quality_source_changed":
        _bind_presentation_capture(result)


def _retained_stages(result: PluginQualityResult) -> set[str]:
    return {name for name in _SUCCESS_EVIDENCE if getattr(result, name)}


def _valid_stop(result: PluginQualityResult, code: str, retained: set[str]) -> bool:
    if code in _EARLY_BLOCKERS:
        return not retained
    return _valid_stop_with_capture(result, code, retained)


def _valid_stop_with_capture(result: PluginQualityResult, code: str, retained: set[str]) -> bool:
    request, capture = result.request, result.initial_capture
    if request is None or capture is None:
        return False
    if code == "plugin_quality_root_mismatch":
        return _valid_root_mismatch(request, capture, retained)
    return supported_quality_root(request, capture) and _valid_downstream_stop(result, code, retained)


def _valid_root_mismatch(request: PluginQualityRequest, capture: PluginPackageValidation, retained: set[str]) -> bool:
    return (
        retained == _ROOT_EVIDENCE
        and _skill_only_policy(capture)
        and _revision_matches(capture.candidate, request.candidate)
        and not supported_quality_root(request, capture)
    )


def _revision_matches(captured: PackageCandidateIdentity | None, expected: PackageCandidateIdentity) -> bool:
    return captured is None or captured.source_revision == expected.source_revision


def _valid_downstream_stop(result: PluginQualityResult, code: str, retained: set[str]) -> bool:
    if code == "plugin_quality_assessments_invalid":
        return retained == _ROOT_EVIDENCE
    if code == "plugin_quality_child_blocked":
        return retained == _CHILD_EVIDENCE and result.children[-1].status == "blocked"
    return _children_complete(result) and _valid_presentation_stop(result, code, retained)


def _valid_presentation_stop(result: PluginQualityResult, code: str, retained: set[str]) -> bool:
    if code == "plugin_quality_presentation_missing":
        return retained == _CHILD_EVIDENCE
    if code == "plugin_quality_presentation_blocked":
        return retained == _CHILD_EVIDENCE | {"presentation"} and not _presentation_bound(result)
    return _presentation_bound(result) and _valid_source_change(result)


def _valid_source_change(result: PluginQualityResult) -> bool:
    assert result.request is not None and result.initial_capture is not None
    final = result.final_capture
    return (
        final is not None
        and final.policy == result.initial_capture.policy
        and final != result.initial_capture
        and _candidate_name_and_revision_match(final.candidate, result.request.candidate)
    )


def _candidate_name_and_revision_match(
    captured: PackageCandidateIdentity | None, expected: PackageCandidateIdentity
) -> bool:
    return captured is None or (captured.package_id == expected.package_id and _revision_matches(captured, expected))


def _bind_children(result: PluginQualityResult) -> None:
    """Bind every retained local result to its actual root subtree."""
    request, capture = _requested_capture(result)
    _check_child_coverage(result, request, capture)
    for index, child in enumerate(result.children):
        _bind_child(child, request.children[index], capture.skills[index])
        if index < len(result.children) - 1 and child.status != "local_checks_passed":
            raise ValueError("plugin quality must stop at the first child blocker")


def _requested_capture(result: PluginQualityResult) -> tuple[PluginQualityRequest, PluginPackageValidation]:
    request, capture = result.request, result.initial_capture
    if request is None or capture is None:
        raise ValueError("child results require request and capture")
    if not _root_identity_matches(request, capture):
        raise ValueError("child quality requires matching root content and modes")
    return request, capture


def _check_child_coverage(
    result: PluginQualityResult, request: PluginQualityRequest, capture: PluginPackageValidation
) -> None:
    if tuple(child.path for child in capture.skills) != tuple(child.path for child in request.children):
        raise ValueError("quality requests must cover every root skill")
    if len(result.children) > len(request.children):
        raise ValueError("unexpected child result")


def _bind_child(result: LocalCheckResultV2, expected: PluginQualityChild, capture: PluginSkillBinding) -> None:
    if result.request != expected.request:
        raise ValueError("child quality must retain the selected request")
    candidate = expected.request.candidate
    _check_stage_revisions(result, expected)
    if candidate != capture.validation.candidate:
        raise ValueError("child quality must bind its captured subtree")


def _check_stage_revisions(result: LocalCheckResultV2, expected: PluginQualityChild) -> None:
    for stage in result.stages:
        target = expected.request.update_baseline if stage.name == "baseline" else expected.request.candidate
        if target is None or not _revision_matches(stage.receipt.candidate, target):
            raise ValueError("child stages must retain the selected source revision")


def _require_success(result: PluginQualityResult) -> None:
    """Successful composition needs all checks and a fresh unchanged capture."""
    request = _passing_root(result)
    if not _children_complete(result):
        raise ValueError("passing plugin quality requires every child")
    presentation = result.presentation
    if presentation is None or presentation.status != "pass":
        raise ValueError("passing plugin quality requires presentation assessment")
    if not _presentation_identity_matches(presentation, request):
        raise ValueError("presentation must bind root content and modes")
    _bind_presentation_capture(result)


def _passing_root(result: PluginQualityResult) -> PluginQualityRequest:
    request, initial, final = result.request, result.initial_capture, result.final_capture
    if request is None or initial is None or final is None:
        raise ValueError("passing plugin quality requires initial and final captures")
    _require_unchanged_capture(initial, final)
    if not supported_quality_root(request, initial):
        raise ValueError("passing plugin quality requires the supported skill-only root profile")
    return request


def _require_unchanged_capture(initial: PluginPackageValidation, final: PluginPackageValidation) -> None:
    if initial.status != "pass" or final != initial:
        raise ValueError("passing plugin quality requires unchanged content, modes and settings")


def _bind_presentation_capture(result: PluginQualityResult) -> None:
    """Bind passed presentation assertions to the initial capture, including after drift."""
    capture, presentation = result.initial_capture, result.presentation
    assert capture is not None and presentation is not None
    manifest = capture.manifest
    assert manifest is not None
    if not _matches_settings(presentation, manifest.openai_settings_source, manifest.openai_settings_sha256):
        raise ValueError("presentation must bind the captured settings")
    _bind_presentation_images(capture, presentation)


def _bind_presentation_images(capture: PluginPackageValidation, presentation: PluginPresentationCheck) -> None:
    files = {item.path: (item.sha256, item.size_bytes) for item in capture.files}
    if any(files.get(image.path) != (image.sha256, image.size_bytes) for image in presentation.images):
        raise ValueError("presentation must bind the captured image bytes")


def _matches_settings(presentation: PluginPresentationCheck, source: object, sha256: str | None) -> bool:
    return presentation.openai_settings_source == source and presentation.openai_settings_sha256 == sha256
