"""Evaluate rights and ownership against the same trusted Stage 1 view."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from skills_sdk.intake.stage_one_contracts import (
    IntakeGate,
    StageOneBinding,
    StageOneBlocked,
    StageOneEvidenceConfirmation,
    StageOneEvidenceVerifier,
    StageOneEvidenceView,
    StageOneNeedsOwnerDecision,
    StageOneOwnershipDecision,
    StageOneSelection,
    StageOneSubjectEvidence,
)
from skills_sdk.models.intake import SkillPackageIntakeContext, build_intake_decision
from skills_sdk.models.package import IntakeChecks, IntakeDecisionStatus

_VERIFIER_ERRORS = (OSError, ValueError, TypeError)


@dataclass(frozen=True, slots=True)
class _Admission:
    selection: StageOneSelection
    view: StageOneEvidenceView

    def stop(self, gate: IntakeGate, code: str, *refs: str) -> StageOneBlocked:
        return StageOneBlocked(
            gate, code, tuple(dict.fromkeys(refs)), self.selection.binding.candidate, self.view.version
        )


def _open_view(
    selection: StageOneSelection, verifier: StageOneEvidenceVerifier
) -> StageOneEvidenceView | StageOneBlocked:
    try:
        supplied = verifier.open_view(selection)
        view = StageOneEvidenceView.model_validate(supplied)
    except _VERIFIER_ERRORS:
        return StageOneBlocked("E", "stage_one_evidence_unavailable", candidate=selection.binding.candidate)
    if view.binding != selection.binding or tuple(item.subject for item in view.subjects) != selection.subjects:
        return _Admission(selection, view).stop("E", "stage_one_evidence_binding_mismatch")
    return view


def _attestation_problem(evidence: StageOneSubjectEvidence) -> str | None:
    if not all((evidence.identity_confirmed, evidence.provenance_confirmed)):
        return "stage_one_provenance_unconfirmed"
    if evidence.claimed_owner != evidence.subject.requested_owner:
        return "stage_one_owner_claim_mismatch"
    if evidence.verified_rights != evidence.subject.requested_rights:
        return "stage_one_rights_descriptor_mismatch"
    if not any((evidence.attester == evidence.owner_record.owner, evidence.attester_delegated)):
        return "stage_one_attester_unauthorized"
    return None


def _owner_claim_conflict(
    admission: _Admission,
    item: StageOneSubjectEvidence,
    subjects_by_source: dict[tuple[str, str], StageOneSubjectEvidence],
) -> StageOneBlocked | None:
    for claim in item.owner_claims:
        other = subjects_by_source.get((item.subject.repository, claim.source_path))
        if other is None:
            return admission.stop("E", "stage_one_unknown_owner_claim", claim.source_path, claim.reference)
        if other.claimed_owner != claim.owner:
            return admission.stop(
                "E", "stage_one_owner_claim_conflict", claim.source_path, claim.reference, other.attestation_ref
            )
    return None


def _rights_problem(admission: _Admission) -> StageOneBlocked | None:
    claims = _rights_by_path(admission.view)
    unexpected = claims.keys() - _known_files(admission.selection)
    if unexpected:
        return admission.stop("E", "stage_one_unknown_rights_path", min(unexpected))
    for item in admission.view.subjects:
        if problem := _subject_rights_problem(admission, item, claims):
            return problem
    return None


def _known_files(selection: StageOneSelection) -> set[str]:
    return {path for subject in selection.subjects for path in subject.files}


def _rights_by_path(view: StageOneEvidenceView) -> dict[str, list[tuple[bool, str | None, str]]]:
    claims: dict[str, list[tuple[bool, str | None, str]]] = {}
    for item in view.subjects:
        for right in item.rights:
            claims.setdefault(right.path, []).append((right.permits_check, right.rights_holder, right.reference))
    return claims


def _subject_rights_problem(
    admission: _Admission, evidence: StageOneSubjectEvidence, claims: dict[str, list[tuple[bool, str | None, str]]]
) -> StageOneBlocked | None:
    own_paths = {claim.path for claim in evidence.rights}
    for path in sorted(own_paths | set(evidence.subject.files)):
        if path not in own_paths:
            return admission.stop("E", "stage_one_rights_missing", path, evidence.attestation_ref)
        if problem := _path_rights_problem(admission, path, claims[path]):
            return problem
    return None


def _path_rights_problem(
    admission: _Admission, path: str, claims: list[tuple[bool, str | None, str]]
) -> StageOneBlocked | None:
    if code := _rights_conflict(claims):
        return admission.stop("E", code, path, *(ref for _, _, ref in claims))
    return None


def _rights_conflict(claims: list[tuple[bool, str | None, str]]) -> str | None:
    permits, holders, _ = zip(*claims, strict=True)
    if len(set(permits)) > 1 or len(set(holders) - {None}) > 1:
        return "stage_one_rights_conflict"
    return None if permits[0] else "stage_one_rights_denied"


def _verify_evidence(admission: _Admission) -> StageOneBlocked | None:
    subjects = admission.view.subjects
    subjects_by_source = {(item.subject.repository, item.subject.source_path): item for item in subjects}
    for item in subjects:
        if code := _attestation_problem(item):
            return admission.stop("E", code, item.subject.source_path, item.attestation_ref)
        if problem := _owner_claim_conflict(admission, item, subjects_by_source):
            return problem
    return _rights_problem(admission)


def _decision_is_bound(
    binding: StageOneBinding, item: StageOneSubjectEvidence, decision: StageOneOwnershipDecision
) -> bool:
    return (
        decision.binding == binding
        and decision.subject == item.subject
        and decision.proposed_owner == item.claimed_owner
        and (decision.issuer == decision.prior_owner or decision.issuer_delegated)
    )


def _record_precedes(item: StageOneSubjectEvidence, decision: StageOneOwnershipDecision) -> bool:
    return item.owner_record.version == decision.prior_version and item.owner_record.owner == decision.prior_owner


def _record_succeeds(item: StageOneSubjectEvidence, decision: StageOneOwnershipDecision) -> bool:
    record = item.owner_record
    return (
        record.version != decision.prior_version
        and record.previous_version == decision.prior_version
        and record.decision_ref == decision.reference
        and record.owner == decision.proposed_owner
    )


def _ownership_outcome(admission: _Admission, item: StageOneSubjectEvidence) -> LiteralOwnership | StageOneBlocked:
    decision = item.decision
    if decision is None:
        return "admit" if item.claimed_owner == item.owner_record.owner else "pending"
    return _check_decision(admission, item, decision)


def _check_decision(
    admission: _Admission, item: StageOneSubjectEvidence, decision: StageOneOwnershipDecision
) -> LiteralOwnership | StageOneBlocked:
    refs = item.subject.source_path, decision.reference
    if not _decision_is_bound(admission.selection.binding, item, decision):
        return admission.stop("F", "stage_one_ownership_decision_invalid", *refs)
    successor = _record_succeeds(item, decision)
    if not any((successor, _record_precedes(item, decision))):
        return admission.stop("F", "stage_one_owner_record_mismatch", *refs)
    return _effective_outcome(admission, decision, successor)


def _effective_outcome(
    admission: _Admission, decision: StageOneOwnershipDecision, successor: bool
) -> LiteralOwnership | StageOneBlocked:
    if decision.expires_at <= admission.view.evaluated_at:
        return "pending"
    if not decision.approved:
        return admission.stop("F", "stage_one_ownership_refused", decision.subject.source_path, decision.reference)
    return "admit" if successor else "pending"


type LiteralOwnership = Literal["admit", "pending"]


def _resolve_ownership(admission: _Admission) -> StageOneBlocked | StageOneNeedsOwnerDecision | None:
    pending: list[StageOneSubjectEvidence] = []
    for item in admission.view.subjects:
        outcome = _ownership_outcome(admission, item)
        if isinstance(outcome, StageOneBlocked):
            return outcome
        if outcome == "pending":
            pending.append(item)
    if pending:
        return StageOneNeedsOwnerDecision(admission.selection, admission.view, tuple(pending))
    return None


def _admitted_context(context: SkillPackageIntakeContext, item: StageOneSubjectEvidence) -> SkillPackageIntakeContext:
    checks = IntakeChecks(
        identity=item.identity_confirmed,
        provenance=item.provenance_confirmed,
        rights=True,
        owner_unchanged=context.owner.owner == item.owner_record.owner,
    )
    decision = build_intake_decision(item.subject.candidate, checks)
    if decision.decision is not IntakeDecisionStatus.ADMIT:
        raise ValueError("derived intake evidence did not admit")
    return SkillPackageIntakeContext.model_validate({**context.model_dump(mode="python"), "checks": checks})


def _confirm(
    admission: _Admission, verifier: StageOneEvidenceVerifier
) -> StageOneEvidenceConfirmation | StageOneBlocked:
    try:
        response = verifier.confirm(admission.selection, admission.view.version)
        confirmation = StageOneEvidenceConfirmation.model_validate(response)
    except _VERIFIER_ERRORS:
        return admission.stop("H", "stage_one_evidence_unconfirmed")
    if code := _confirmation_problem(admission, confirmation):
        return admission.stop("H", code)
    return _expired_approval_blocker(admission, confirmation) or confirmation


def _confirmation_problem(admission: _Admission, confirmation: StageOneEvidenceConfirmation) -> str | None:
    if confirmation.confirmed_at < admission.view.evaluated_at:
        return "stage_one_evidence_unconfirmed"
    if confirmation.reason is not None:
        return f"stage_one_evidence_{confirmation.reason}"
    if (confirmation.valid, confirmation.current_version) != (True, admission.view.version):
        return "stage_one_evidence_changed"
    return None


def _expired_approval_blocker(
    admission: _Admission, confirmation: StageOneEvidenceConfirmation
) -> StageOneBlocked | None:
    for item in admission.view.subjects:
        decision = item.decision
        if decision is not None and decision.expires_at <= confirmation.confirmed_at:
            return admission.stop("H", "stage_one_evidence_expired", item.subject.source_path, decision.reference)
    return None
