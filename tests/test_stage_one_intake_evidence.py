"""Verify evidence binding, ownership resolution and freshness at Stage 1."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from test_quality_workflow import REVISION
from test_stage_one_intake import (
    _NOW,
    _OWNER,
    _assertion,
    _repin,
    _right,
    _source_context,
    _standalone,
    _Verifier,
    _whole_plugin,
)

from skills_sdk.evaluation.quality_workflow import check_local_quality
from skills_sdk.intake import stage_one_intake
from skills_sdk.intake.stage_one_contracts import (
    StageOneBlocked,
    StageOneChild,
    StageOneEvidenceConfirmation,
    StageOneEvidenceView,
    StageOneNeedsOwnerDecision,
    StageOneOwnerClaim,
    StageOneOwnerRecord,
    StageOneOwnershipDecision,
    StageOnePluginHandoff,
    StageOneReady,
    StageOneRequest,
    StageOneSelection,
    StageOneSkillHandoff,
)
from skills_sdk.models.intake import SkillPackageIntakeReceipt
from skills_sdk.models.inventory import RightsStatus
from skills_sdk.models.package import IntakeDecisionStatus
from skills_sdk.models.plugin_quality import PluginQualityRequest
from skills_sdk.validation import validate_skill_package
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_present


def _modify(view: StageOneEvidenceView, index: int, **updates: object) -> StageOneEvidenceView:
    subjects = list(view.subjects)
    subjects[index] = subjects[index].model_copy(update=updates)
    return view.model_copy(update={"subjects": tuple(subjects)})


def _rights_conflict(view: StageOneEvidenceView) -> StageOneEvidenceView:
    root, child = view.subjects
    path = child.subject.files[0]
    child = child.model_copy(
        update={"rights": (_right(path, permitted=False, reference="evidence/denial"), *child.rights)}
    )
    root = root.model_copy(update={"rights": (*root.rights, _right(path, reference="evidence/root-claim"))})
    return view.model_copy(update={"subjects": (root, child)})


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda view: _modify(view, 1, rights=()), "stage_one_rights_missing"),
        (lambda view: _modify(view, 0, attester="unverified"), "stage_one_attester_unauthorized"),
        (lambda view: _modify(view, 0, verified_rights=_other_rights(view)), "stage_one_rights_descriptor_mismatch"),
        (_rights_conflict, "stage_one_rights_conflict"),
        (
            lambda view: _modify(
                view,
                0,
                owner_claims=(
                    StageOneOwnerClaim(
                        source_path=view.subjects[1].subject.source_path,
                        owner="different",
                        reference="evidence/root-owner",
                    ),
                ),
            ),
            "stage_one_owner_claim_conflict",
        ),
    ],
)
def test_gate_e_rejects_missing_unauthorized_or_conflicting_evidence(
    tmp_path: Path, change: Callable[[StageOneEvidenceView], StageOneEvidenceView], code: str
) -> None:
    verifier = _Verifier(change)
    result = stage_one_intake(_whole_plugin(tmp_path), verifier=verifier)
    assert isinstance(result, StageOneBlocked) and (result.gate, result.code) == ("E", code)
    assert result.evidence_refs and verifier.calls == ["open"]


def _approval(
    view: StageOneEvidenceView, *, index: int = 0, approved: bool = True, issuer: str = "prior"
) -> StageOneOwnershipDecision:
    return StageOneOwnershipDecision(
        binding=view.binding,
        subject=view.subjects[index].subject,
        prior_owner="prior",
        prior_version="record-0",
        proposed_owner=_OWNER,
        issuer=issuer,
        approved=approved,
        expires_at=_NOW + timedelta(seconds=5),
        reference="decisions/transfer",
    )


def _prior_owner() -> StageOneOwnerRecord:
    return StageOneOwnerRecord(owner="prior", version="record-0")


def _ownership_claim(view: StageOneEvidenceView, decision: StageOneOwnershipDecision | None) -> StageOneEvidenceView:
    return _modify(view, 0, owner_record=_prior_owner(), attester="prior", decision=decision)


def _verified_transfer(view: StageOneEvidenceView) -> StageOneEvidenceView:
    successor = StageOneOwnerRecord(
        owner=_OWNER,
        version="record-1",
        previous_version="record-0",
        decision_ref="decisions/transfer",
    )
    return _modify(view, 0, owner_record=successor, decision=_approval(view))


@pytest.mark.parametrize(
    "change",
    [lambda view: _ownership_claim(view, None), lambda view: _ownership_claim(view, _approval(view))],
)
def test_gate_f_holds_pending_owner_decisions(
    tmp_path: Path, change: Callable[[StageOneEvidenceView], StageOneEvidenceView]
) -> None:
    verifier = _Verifier(change)
    on_hold = stage_one_intake(_standalone(tmp_path), verifier=verifier)
    assert isinstance(on_hold, StageOneNeedsOwnerDecision)
    assert on_hold.pending[0].owner_record == _prior_owner() and verifier.calls == ["open"]


def test_gate_f_resumes_after_verified_successor_and_preserves_previous_owner(tmp_path: Path) -> None:
    request = _standalone(tmp_path)
    result = stage_one_intake(request, verifier=_Verifier(_verified_transfer))
    assert isinstance(result, StageOneReady) and isinstance(result.handoff, StageOneSkillHandoff)
    assert result.handoff.request.intake.checks.owner_unchanged is True
    assert _fixture_present(result.evidence.subjects[0].decision).prior_owner == "prior"
    selected = result.handoff
    complete = asyncio.run(check_local_quality(selected.root, selected.request, assessment=selected.assessment))
    intake = _fixture_instance(complete.stages[0].receipt, SkillPackageIntakeReceipt)
    assert _fixture_present(intake.decision).decision is IntakeDecisionStatus.ADMIT


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda view: _ownership_claim(view, _approval(view, approved=False)), "stage_one_ownership_refused"),
        (
            lambda view: _ownership_claim(view, _approval(view, issuer="unverified")),
            "stage_one_ownership_decision_invalid",
        ),
        (lambda view: _ownership_claim(view, _foreign_decision(view)), "stage_one_ownership_decision_invalid"),
    ],
)
def test_gate_f_blocks_refusal_wrong_issuer_and_stale_approval(
    tmp_path: Path, change: Callable[[StageOneEvidenceView], StageOneEvidenceView], code: str
) -> None:
    result = stage_one_intake(_standalone(tmp_path), verifier=_Verifier(change))
    assert isinstance(result, StageOneBlocked) and (result.gate, result.code) == ("F", code)


def _foreign_decision(view: StageOneEvidenceView) -> StageOneOwnershipDecision:
    candidate = view.binding.candidate.model_copy(update={"content_sha256": "b" * 64})
    binding = view.binding.model_copy(update={"candidate": candidate})
    return _approval(view).model_copy(update={"binding": binding})


def _revoked(view: StageOneEvidenceView, verifier: _Verifier) -> StageOneEvidenceView:
    verifier.current, verifier.reason = "18", "revoked"
    return _modify(view, 0, attester="delegate", attester_delegated=True)


def test_gate_h_blocks_revocation_after_the_read_and_retry_rejects_revoked_attester(tmp_path: Path) -> None:
    request = _whole_plugin(tmp_path)
    verifier = _Verifier()
    verifier.change = lambda view: _revoked(view, verifier)
    blocked = stage_one_intake(request, verifier=verifier)
    assert isinstance(blocked, StageOneBlocked) and (blocked.gate, blocked.code) == ("H", "stage_one_evidence_revoked")
    assert verifier.calls == ["open", "17"] and blocked.evidence_version == "17"
    verifier.change = lambda view: _modify(view, 0, attester="delegate").model_copy(update={"version": "18"})
    retried = stage_one_intake(request, verifier=verifier)
    assert isinstance(retried, StageOneBlocked) and retried.gate == "E"
    assert verifier.calls == ["open", "17", "open"]


def test_gate_h_blocks_an_approval_expiring_at_confirmation_even_with_same_version(tmp_path: Path) -> None:
    request = _standalone(tmp_path)
    verifier = _Verifier(_verified_transfer, confirmation_time=_NOW + timedelta(seconds=5))
    blocked = stage_one_intake(request, verifier=verifier)
    assert isinstance(blocked, StageOneBlocked) and blocked.gate == "H"
    assert blocked.code == "stage_one_evidence_expired" and blocked.evidence_version == "17"
    assert blocked.evidence_refs == (request.intake.source_path, "decisions/transfer")


def test_gate_h_blocks_when_the_evidence_verifier_is_unavailable(tmp_path: Path) -> None:
    result = stage_one_intake(_standalone(tmp_path), verifier=_Verifier(reason="offline"))
    assert isinstance(result, StageOneBlocked) and result.gate == "H"
    assert result.code == "stage_one_evidence_unconfirmed" and result.evidence_version == "17"


def _other_rights(view: StageOneEvidenceView) -> RightsStatus:
    return view.subjects[0].verified_rights.model_copy(update={"evidence_ref": "evidence/another-grant"})


class _ContradictoryVerifier(_Verifier):
    def confirm(self, selection: StageOneSelection, version: str) -> StageOneEvidenceConfirmation:
        return StageOneEvidenceConfirmation(current_version=version, confirmed_at=_NOW, valid=True, reason="revoked")


def test_gate_h_blocks_contradictory_positive_confirmation(tmp_path: Path) -> None:
    result = stage_one_intake(_standalone(tmp_path), verifier=_ContradictoryVerifier())
    assert isinstance(result, StageOneBlocked) and result.gate == "H"
    assert result.code == "stage_one_evidence_revoked"


def _child_owner(request: StageOneRequest, owner: str) -> StageOneRequest:
    pin = request.children[0]
    context = pin.intake.model_copy(update={"owner": pin.intake.owner.model_copy(update={"owner": owner})})
    quality = request.quality_request
    assert isinstance(quality, PluginQualityRequest)
    child = quality.children[0]
    child_quality = child.model_copy(update={"request": child.request.model_copy(update={"intake": context})})
    return request.model_copy(
        update={
            "children": (pin.model_copy(update={"intake": context}),),
            "quality_request": quality.model_copy(update={"children": (child_quality,)}),
        }
    )


def _owner_from_selection(view: StageOneEvidenceView) -> StageOneEvidenceView:
    subjects = tuple(_assertion(item.subject, item.subject.requested_owner) for item in view.subjects)
    return view.model_copy(update={"subjects": subjects})


def test_gate_e_allows_distinct_owners_and_presents_requested_owner_to_verifier(tmp_path: Path) -> None:
    request = _child_owner(_whole_plugin(tmp_path), "child-owner")
    result = stage_one_intake(request, verifier=_Verifier(_owner_from_selection))
    assert isinstance(result, StageOneReady) and isinstance(result.handoff, StageOnePluginHandoff)
    assert tuple(item.owner_record.owner for item in result.evidence.subjects) == (_OWNER, "child-owner")
    assert result.handoff.request.children[0].request.intake.owner.owner == "child-owner"


def test_gate_f_holds_approved_successor_when_approval_already_expired(tmp_path: Path) -> None:
    verifier = _Verifier(
        lambda view: _verified_transfer(view).model_copy(
            update={
                "evaluated_at": _NOW + timedelta(seconds=5),
            }
        )
    )
    result = stage_one_intake(_standalone(tmp_path), verifier=verifier)
    assert isinstance(result, StageOneNeedsOwnerDecision) and verifier.calls == ["open"]


def _second_child(request: StageOneRequest) -> StageOneRequest:
    child = request.root / request.children[0].path
    extra = child.with_name("zz-extra")
    shutil.copytree(child, extra)
    entry = extra / "SKILL.md"
    entry.write_text(entry.read_text().replace(f"name: {child.name}", "name: zz-extra"))
    repinned = _repin(request)
    captured = validate_skill_package(extra, source_revision=REVISION)
    assert captured.candidate is not None
    path = "skills/zz-extra"
    context = _source_context(request.intake, f"{request.intake.source_path}/{path}")
    pin = StageOneChild(path=path, candidate=captured.candidate, intake=context)
    return repinned.model_copy(update={"children": (*repinned.children, pin)})


def _pending_and_refused(view: StageOneEvidenceView) -> StageOneEvidenceView:
    pending = _modify(view, 1, owner_record=_prior_owner(), attester="prior")
    return _modify(
        pending, 2, owner_record=_prior_owner(), attester="prior", decision=_approval(view, index=2, approved=False)
    )


def test_gate_f_refusal_takes_precedence_over_pending_child(tmp_path: Path) -> None:
    request = _second_child(_whole_plugin(tmp_path))
    blocked = stage_one_intake(request, verifier=_Verifier(_pending_and_refused))
    assert isinstance(blocked, StageOneBlocked) and blocked.code == "stage_one_ownership_refused"
    assert blocked.evidence_refs == ("plugins/fixture/skills/zz-extra", "decisions/transfer")


def test_stage_one_blocks_observed_mode_only_drift(tmp_path: Path) -> None:
    request = _whole_plugin(tmp_path)
    (request.root / "assets" / "icon.png").chmod(0o755)
    assert _repin(request).candidate == request.candidate
    response = stage_one_intake(request, verifier=_Verifier())
    assert isinstance(response, StageOneBlocked) and response.code == "stage_one_plugin_binding_mismatch"


@pytest.mark.parametrize("defect", ["omitted", "reordered", "mismatched"])
def test_stage_one_compares_complete_ordered_child_pins(tmp_path: Path, defect: str) -> None:
    request = _second_child(_whole_plugin(tmp_path))
    pins = _invalid_child_pins(request.children, defect)
    verifier = _Verifier()
    result = stage_one_intake(request.model_copy(update={"children": pins}), verifier=verifier)
    assert isinstance(result, StageOneBlocked)
    assert (result.gate, result.code) == ("B", "stage_one_plugin_binding_mismatch")
    assert result.candidate == request.candidate and result.evidence_refs == () and verifier.calls == []


def _invalid_child_pins(pins: tuple[StageOneChild, ...], defect: str) -> tuple[StageOneChild, ...]:
    first, second = pins
    if defect == "omitted":
        return (first,)
    if defect == "reordered":
        return second, first
    candidate = second.candidate.model_copy(update={"content_sha256": "0" * 64})
    return first, second.model_copy(update={"candidate": candidate})
