"""Exercise accepted Stage 1 branches and run both ready handoffs end to end."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest
from test_plugin_quality import _plugin, _tree_state
from test_quality_workflow import _assessment, _package_path, _request

from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.evaluation.quality_workflow import check_local_quality
from skills_sdk.intake import stage_one_intake
from skills_sdk.intake.stage_one_contracts import (
    StageOneBaseline,
    StageOneBlocked,
    StageOneChild,
    StageOneEvidenceConfirmation,
    StageOneEvidenceView,
    StageOneOwnerRecord,
    StageOnePluginHandoff,
    StageOneReady,
    StageOneRequest,
    StageOneRight,
    StageOneSelection,
    StageOneSkillHandoff,
    StageOneSubject,
    StageOneSubjectEvidence,
)
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.plugin_quality import PluginQualityRequest, PluginQualityResult
from skills_sdk.models.quality_workflow import LocalCheckRequestV2
from skills_sdk.validation import validate_skill_package
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_present

_NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)
_OWNER = "sdk-tests"


def _assertion(subject: StageOneSubject, owner: str) -> StageOneSubjectEvidence:
    return StageOneSubjectEvidence(
        subject=subject,
        owner_record=StageOneOwnerRecord(owner=owner, version="record-1"),
        identity_confirmed=True,
        provenance_confirmed=True,
        attester=owner,
        attestation_ref="evidence/attestation",
        claimed_owner=owner,
        rights=tuple(_right(path) for path in subject.files),
        verified_rights=subject.requested_rights,
    )


def _right(path: str, *, permitted: bool = True, reference: str = "evidence/permission") -> StageOneRight:
    return StageOneRight(path=path, permits_check=permitted, reference=reference)


@dataclass
class _Verifier:
    change: Callable[[StageOneEvidenceView], StageOneEvidenceView] = lambda view: view
    current: str = "17"
    reason: Literal["offline", "changed", "revoked", "expired", "unavailable"] | None = None
    confirmation_time: datetime = _NOW
    calls: list[str] = field(default_factory=list)

    def open_view(self, selection: StageOneSelection) -> StageOneEvidenceView:
        self.calls.append("open")
        subjects = tuple(_assertion(subject, _OWNER) for subject in selection.subjects)
        view = StageOneEvidenceView(binding=selection.binding, version="17", evaluated_at=_NOW, subjects=subjects)
        return self.change(view)

    def confirm(self, selection: StageOneSelection, version: str) -> StageOneEvidenceConfirmation | None:
        self.calls.append(version)
        if self.reason == "offline":
            return None
        return StageOneEvidenceConfirmation(
            current_version=self.current,
            confirmed_at=self.confirmation_time,
            valid=self.reason is None,
            reason=self.reason,
        )


def _standalone(tmp_path: Path, intent: str = "create") -> StageOneRequest:
    payload = _request(tmp_path, intent)
    root = _package_path(tmp_path)
    baseline = _prior_capture(root) if intent == "update" else None
    if baseline is not None:
        payload["update_baseline"] = baseline.candidate
    return _skill_input(root, LocalCheckRequestV2.model_validate(payload), baseline)


def _skill_input(root: Path, quality: LocalCheckRequestV2, baseline: StageOneBaseline | None) -> StageOneRequest:
    return StageOneRequest(
        root=root,
        kind="skill",
        intent=quality.intent,
        candidate=quality.candidate,
        intake=_fixture_instance(quality.intake, SkillPackageIntakeContext),
        skill_policy=quality.policy,
        quality_request=quality,
        assessment=_assessment(root),
        baseline=baseline,
    )


def _prior_capture(root: Path) -> StageOneBaseline:
    old = root.parent / "prior" / root.name
    shutil.copytree(root, old)
    entry = old / "SKILL.md"
    entry.write_text(entry.read_text() + "\nEarlier design.\n")
    capture = validate_skill_package(old, source_revision="2" * 40)
    assert capture.status == "pass" and capture.candidate is not None
    return StageOneBaseline(root=old, candidate=capture.candidate)


def _whole_plugin(tmp_path: Path, intent: str = "external-check") -> StageOneRequest:
    root, payload, assessments, presentation = _plugin(tmp_path)
    quality = PluginQualityRequest.model_validate(payload)
    old = quality.children[0]
    context = _source_context(
        _fixture_instance(old.request.intake, SkillPackageIntakeContext), f"plugins/fixture/{old.path}"
    )
    child = StageOneChild(path=old.path, candidate=old.request.candidate, intake=context)
    child_quality = old.request.model_copy(update={"intent": intent, "intake": context})
    updated = quality.model_copy(update={"children": (old.model_copy(update={"request": child_quality}),)})
    return _plugin_input(root, updated, child, assessments, presentation)


def _plugin_input(
    root: Path, quality: PluginQualityRequest, child: StageOneChild, assessments: object, presentation: object
) -> StageOneRequest:
    return StageOneRequest(
        root=root,
        kind="plugin",
        intent=quality.children[0].request.intent,
        candidate=quality.candidate,
        mode_manifest_sha256=quality.mode_manifest_sha256,
        intake=_source_context(child.intake, "plugins/fixture"),
        children=(child,),
        quality_request=quality,
        assessments=assessments,
        presentation_request=presentation,
    )


def _source_context(context: SkillPackageIntakeContext, path: str) -> SkillPackageIntakeContext:
    return SkillPackageIntakeContext.model_validate({**context.model_dump(mode="python"), "source_path": path})


@pytest.mark.parametrize("intent", ["create", "update", "external-check"])
def test_ready_standalone_handoff_runs_existing_quality(tmp_path: Path, intent: str) -> None:
    request = _standalone(tmp_path, intent)
    verifier = _Verifier()
    before = _tree_state(tmp_path)
    ready = stage_one_intake(request, verifier=verifier)
    assert isinstance(ready, StageOneReady) and isinstance(ready.handoff, StageOneSkillHandoff)
    handoff = ready.handoff
    assert handoff.command == "check-quality" and verifier.calls == ["open", "17"]
    assert handoff.request.candidate == request.candidate
    assert _skill_quality(handoff) == "local_checks_passed"
    assert _tree_state(tmp_path) == before
    assert ready.selection.binding.baseline == (request.baseline.candidate if request.baseline else None)


@pytest.mark.parametrize("intent", ["create", "external-check"])
def test_ready_plugin_handoff_runs_existing_quality(tmp_path: Path, intent: str) -> None:
    request = _whole_plugin(tmp_path, intent)
    before = _tree_state(tmp_path)
    ready = stage_one_intake(request, verifier=_Verifier())
    assert isinstance(ready, StageOneReady) and isinstance(ready.handoff, StageOnePluginHandoff)
    handoff = ready.handoff
    assert handoff.command == "check-plugin-quality" and ready.evidence.version == "17"
    assert handoff.request.mode_manifest_sha256 == request.mode_manifest_sha256
    assert _plugin_quality(handoff) == "local_checks_passed"
    assert _tree_state(tmp_path) == before


def _skill_quality(handoff: StageOneSkillHandoff) -> str:
    result = asyncio.run(
        check_local_quality(
            handoff.root, handoff.request, baseline_root=handoff.baseline_root, assessment=handoff.assessment
        )
    )
    return result.status


def _plugin_quality(handoff: StageOnePluginHandoff) -> str:
    result = _check_plugin_handoff(handoff)
    assert tuple(_fixture_present(child.request).candidate for child in result.children) == tuple(
        pin.request.candidate for pin in handoff.request.children
    )
    return result.status


def _check_plugin_handoff(handoff: StageOnePluginHandoff) -> PluginQualityResult:
    return asyncio.run(
        check_plugin_quality(
            handoff.root,
            handoff.request,
            assessments=dict(handoff.assessments),
            presentation_request=handoff.presentation_request,
        )
    )


@pytest.mark.parametrize("field", ["version", "description"])
def test_plugin_metadata_is_required_at_each_capture(tmp_path: Path, field: str) -> None:
    request = _whole_plugin(tmp_path)
    verifier = _Verifier()
    ready = stage_one_intake(request, verifier=verifier)
    assert isinstance(ready, StageOneReady) and isinstance(ready.handoff, StageOnePluginHandoff)
    manifest = request.root / "plugin.json"
    payload = json.loads(manifest.read_text())
    del payload[field]
    manifest.write_text(json.dumps(payload))
    code = f"sdk_plugin_{field}_required"
    stopped = stage_one_intake(request, verifier=verifier)
    assert isinstance(stopped, StageOneBlocked) and (stopped.gate, stopped.code) == ("B", code)
    assert stopped.evidence_refs == ("plugin.json",) and verifier.calls == ["open", "17"]
    _assert_quality_capture_block(_check_plugin_handoff(ready.handoff), code)


def _assert_quality_capture_block(result: PluginQualityResult, finding_code: str) -> None:
    capture = _assert_root_mismatch(result)
    assert capture.status == "blocked"
    assert (capture.policy.require_version, capture.policy.require_description) == (True, True)
    assert (finding_code, ("plugin.json",)) in {(item.code, item.evidence_refs) for item in capture.findings}


def _assert_root_mismatch(result: PluginQualityResult) -> PluginPackageValidation:
    assert result.blocker is not None and result.blocker.code == "plugin_quality_root_mismatch"
    assert (result.children, result.presentation, result.final_capture) == ((), None, None)
    assert result.initial_capture is not None
    return result.initial_capture


def test_mode_drift_after_ready_is_rejected_by_plugin_quality(tmp_path: Path) -> None:
    request = _whole_plugin(tmp_path)
    ready = stage_one_intake(request, verifier=_Verifier())
    assert isinstance(ready, StageOneReady) and isinstance(ready.handoff, StageOnePluginHandoff)
    (request.root / "assets" / "icon.png").chmod(0o755)
    capture = _assert_root_mismatch(_check_plugin_handoff(ready.handoff))
    assert (capture.status, capture.candidate) == ("pass", request.candidate)
    assert capture.mode_manifest_sha256 != request.mode_manifest_sha256


@pytest.mark.parametrize(
    ("update", "gate", "code"),
    [
        ({"intent": "update"}, "A", "stage_one_unsupported_route"),
        ({"source_family": "saved-release"}, "A", "stage_one_unsupported_route"),
        ({"source_family": "recovery-archive"}, "A", "stage_one_unsupported_route"),
        ({"mode_manifest_sha256": "0" * 64}, "B", "stage_one_plugin_binding_mismatch"),
        ({"children": ()}, "B", "stage_one_plugin_binding_mismatch"),
        ({"presentation_request": None}, "G", "stage_one_quality_inputs_invalid"),
        ({"assessments": {}}, "G", "stage_one_quality_inputs_invalid"),
    ],
)
def test_plugin_rejects_unusable_inputs(tmp_path: Path, update: dict[str, object], gate: str, code: str) -> None:
    request = _whole_plugin(tmp_path).model_copy(update=update)
    result = stage_one_intake(request, verifier=_Verifier())
    assert isinstance(result, StageOneBlocked) and (result.gate, result.code) == (gate, code)


def test_malformed_plugin_and_mcp_stop_before_evidence(tmp_path: Path) -> None:
    request = _whole_plugin(tmp_path)
    manifest = request.root / "plugin.json"
    original = manifest.read_bytes()
    manifest.write_text("{")
    verifier = _Verifier()
    blocked = stage_one_intake(request, verifier=verifier)
    assert isinstance(blocked, StageOneBlocked) and blocked.gate == "B"
    manifest.write_bytes(original)
    (request.root / "mcp.json").write_text('{"mcpServers":{"fixture":{"command":"example"}}}')
    repinned = _repin(request)
    blocked = stage_one_intake(repinned, verifier=verifier)
    assert isinstance(blocked, StageOneBlocked) and blocked.gate == "C" and verifier.calls == []


def _repin(request: StageOneRequest) -> StageOneRequest:
    from test_plugin_quality import _capture

    capture = _capture(request.root)
    assert capture.status == "pass"
    return request.model_copy(
        update={
            "candidate": capture.candidate,
            "mode_manifest_sha256": capture.mode_manifest_sha256,
        }
    )


def test_missing_and_stale_baseline_block_before_rights(tmp_path: Path) -> None:
    request = _standalone(tmp_path, "update")
    verifier = _Verifier()
    missing = stage_one_intake(request.model_copy(update={"baseline": None}), verifier=verifier)
    assert isinstance(missing, StageOneBlocked) and missing.gate == "A"
    assert request.baseline is not None
    entry = request.baseline.root / "SKILL.md"
    entry.write_text(entry.read_text() + "\nLate edit.\n")
    changed = stage_one_intake(request, verifier=verifier)
    assert isinstance(changed, StageOneBlocked) and changed.gate == "D" and verifier.calls == []
