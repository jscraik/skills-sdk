"""Actual-artifact binding and freshness regressions without provider execution."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import timedelta
from typing import Any, cast

import pytest
from pydantic import ValidationError, model_serializer
from test_pre_execution_safety_contracts import NOW, _bind_checklist_digest, _rebind_review, _set_reference_digest
from test_pre_execution_safety_contracts import _bound as _bound

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.evaluation.pre_execution_safety import assess_pre_execution_safety
from skills_sdk.models.pre_execution_safety import CapabilitySafetyReview, PreExecutionSafetyEvidence
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.risk import SecurityFinding
from skills_sdk.models.safety import PackageSafetyEvidenceReceipt


class _MaskedFinding(SecurityFinding):
    @model_serializer(mode="plain")
    def public_shape(self) -> dict[str, object]:
        return {
            "code": "synthetic_indicator",
            "category": "external_service",
            "severity": "warning",
            "message": "Synthetic fixture.",
            "evidence_refs": ["SKILL.md"],
        }


class _CallerEvidence(PreExecutionSafetyEvidence):
    @model_serializer(mode="plain")
    def serialization_must_not_run(self) -> dict[str, object]:
        raise AssertionError("caller evidence serializer must not run")


class _CallerChecklist(CapabilitySafetyReview):
    @model_serializer(mode="plain")
    def serialization_must_not_run(self) -> dict[str, object]:
        raise AssertionError("caller checklist serializer must not run")


@pytest.mark.parametrize("boundary", ["typed", "raw", "json"])
def test_actual_bound_evidence_accepts_without_execution(boundary: str) -> None:
    request, evidence = _bound()
    supplied: object = evidence
    if boundary != "typed":
        supplied = evidence.model_dump(mode="json")
    if boundary == "json":
        supplied = json.loads(json.dumps(supplied))
    assert assess_pre_execution_safety(request, supplied, checked_at=NOW) is None


@pytest.mark.parametrize("field", ["input_receipt_id", "package_digest", "receipt_id", "candidate"])
def test_contradictory_actual_artifacts_block_and_recover(field: str) -> None:
    request, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    review = cast(dict[str, object], payload["safety_receipt"])
    values = {"input_receipt_id": "other-receipt", "package_digest": "f" * 64, "receipt_id": "other-review"}
    if field == "candidate":
        candidate = cast(dict[str, object], review["candidate"])
        candidate["source_revision"] = "f" * 40
    else:
        review[field] = values[field]
    blocker = assess_pre_execution_safety(request, payload, checked_at=NOW)
    assert blocker is not None and blocker.code == "invalid_package_safety_evidence"
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


@pytest.mark.parametrize("offset,expected", [(-3601, "stale"), (1, "future"), (-3600, None), (0, None)])
def test_review_clock_boundaries_and_corrected_recovery(offset: int, expected: str | None) -> None:
    request, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    review = cast(dict[str, object], payload["safety_receipt"])
    review["observed_at"] = (NOW + timedelta(seconds=offset)).isoformat()
    normalized = PackageSafetyEvidenceReceipt.model_validate(review).model_dump(mode="json")
    changed_request = request.model_copy(update={"package_safety_receipt_sha256": canonical_json_sha256(normalized)})
    blocker = assess_pre_execution_safety(changed_request, payload, checked_at=NOW)
    if expected is None:
        assert blocker is None
    else:
        assert blocker is not None and blocker.code == f"package_safety_evidence_{expected}"
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


def test_forged_nested_typed_artifact_is_revalidated() -> None:
    request, evidence = _bound()
    forged_review = evidence.safety_receipt.model_copy(update={"package_digest": "f" * 64})
    forged = evidence.model_copy(update={"safety_receipt": forged_review})
    assert assess_pre_execution_safety(request, forged, checked_at=NOW) is not None
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


@pytest.mark.parametrize("max_age", [True, 0, -1, 86401, "3600"])
def test_freshness_policy_does_not_coerce_invalid_values(max_age: object) -> None:
    request, evidence = _bound()
    blocker = assess_pre_execution_safety(request, evidence, checked_at=NOW, max_age_seconds=cast(int, max_age))
    assert blocker is not None and blocker.code == "invalid_safety_freshness_policy"


def test_missing_unknown_and_metadata_only_evidence_block() -> None:
    request, evidence = _bound()
    assert assess_pre_execution_safety(request, None, checked_at=NOW) is not None
    unknown = evidence.model_dump(mode="json")
    unknown["safe"] = True
    assert assess_pre_execution_safety(request, unknown, checked_at=NOW) is not None
    metadata = deepcopy(evidence.model_dump(mode="json"))
    review = cast(dict[str, object], metadata["safety_receipt"])
    cast(dict[str, object], review["reviewer"])["method"] = "metadata"
    changed_request = request.model_copy(update={"package_safety_receipt_sha256": canonical_json_sha256(review)})
    blocker = assess_pre_execution_safety(changed_request, metadata, checked_at=NOW)
    assert blocker is not None and blocker.code == "package_safety_review_required"
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


def test_review_cannot_predate_its_upstream_build() -> None:
    request, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    review = cast(dict[str, object], payload["safety_receipt"])
    review["observed_at"] = (evidence.package_receipt.finished_at - timedelta(seconds=1)).isoformat()
    normalized = PackageSafetyEvidenceReceipt.model_validate(review).model_dump(mode="json")
    changed_request = request.model_copy(update={"package_safety_receipt_sha256": canonical_json_sha256(normalized)})
    blocker = assess_pre_execution_safety(changed_request, payload, checked_at=NOW)
    assert blocker is not None and blocker.code == "package_safety_evidence_predates_build"
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


def test_pipe_to_shell_in_non_script_requires_subprocess_review_and_recovers() -> None:
    request, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    _add_subprocess_finding(payload)
    accepted_request = _rebind_review(request, payload)
    assert assess_pre_execution_safety(accepted_request, payload, checked_at=NOW) is None
    check = next(item for item in payload["checklist"] if item["check_id"] == "filesystem_and_subprocess")
    check["status"] = "not_applicable"
    _bind_checklist_digest(payload)
    assert assess_pre_execution_safety(_rebind_review(request, payload), payload, checked_at=NOW) is not None
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


@pytest.mark.parametrize("update", [{"category": "bogus"}, {"severity": "bogus"}, {"unknown": True}])
def test_models_deep_inside_raw_screening_mappings_must_be_revalidated(update: dict[str, object]) -> None:
    request, evidence = _bound()
    finding = _synthetic_finding()
    payload = evidence.model_dump(mode="json")
    screening = payload["screening"]
    screening.update(status="needs_review", findings=[finding.model_copy(update=update)])
    serialized = {**screening, "findings": [_declared_finding_fields(finding, update)]}
    _set_reference_digest(payload, "static-screening", serialized)
    assert assess_pre_execution_safety(_rebind_review(request, payload), payload, checked_at=NOW) is not None
    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(payload)
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


@pytest.mark.parametrize("boundary", ["raw", "typed"])
@pytest.mark.parametrize("mutation", ["unknown", "bytes", "cycle", "numeric_flag"])
def test_nested_input_audit_precedes_serialization_and_recovers(boundary: str, mutation: str) -> None:
    request, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    changes, serialized = _nested_screening_forgery(payload["screening"], mutation)
    _set_reference_digest(payload, "static-screening", serialized)
    changed_request = _rebind_review(request, payload)
    supplied = _selected_screening_boundary(evidence, payload, changes, boundary)
    _assert_invalid_audited_evidence(changed_request, supplied)
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


@pytest.mark.parametrize("update", [{"unknown": True}, {"rationale": b"Synthetic fixture."}, {"check_id": "bogus"}])
def test_direct_copied_checklist_model_is_revalidated(update: dict[str, object]) -> None:
    _, evidence = _bound()
    check = evidence.checklist[0]
    with pytest.raises(ValidationError):
        CapabilitySafetyReview.model_validate(check.model_copy(update=update))
    assert CapabilitySafetyReview.model_validate(check) == check


@pytest.mark.parametrize("boundary", ["raw", "typed"])
@pytest.mark.parametrize("category", ["external_service", "bogus"])
def test_noncanonical_serializers_cannot_replace_raw_evidence(boundary: str, category: str) -> None:
    request, evidence = _bound()
    finding = _MaskedFinding.model_construct(None, **{**_synthetic_finding().model_dump(), "category": category})
    payload = evidence.model_dump(mode="json")
    screening = payload["screening"]
    screening.update(status="needs_review", findings=[finding.public_shape()])
    _set_reference_digest(payload, "static-screening", screening)
    changed_request = _rebind_review(request, payload)
    changes = {"status": "needs_review", "findings": (finding,) if boundary == "typed" else [finding]}
    supplied = _selected_screening_boundary(evidence, payload, changes, boundary)
    _assert_invalid_audited_evidence(changed_request, supplied)
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW) is None


def test_direct_evidence_subclass_rejects_before_type_conversion_and_recovers() -> None:
    request, evidence = _bound()
    supplied = _CallerEvidence.model_construct(**evidence.__dict__)
    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(supplied)
    blocker = assess_pre_execution_safety(request, supplied, checked_at=NOW)
    assert blocker is not None and blocker.code == "invalid_package_safety_evidence"
    assert PreExecutionSafetyEvidence.model_validate(evidence) == evidence


def test_direct_checklist_subclass_rejects_before_type_conversion_and_recovers() -> None:
    _, evidence = _bound()
    check = evidence.checklist[0]
    supplied = _CallerChecklist.model_construct(**check.__dict__)
    with pytest.raises(ValidationError):
        CapabilitySafetyReview.model_validate(supplied)
    assert CapabilitySafetyReview.model_validate(check) == check


def _add_subprocess_finding(payload: dict[str, Any]) -> None:
    screening = payload["screening"]
    screening["status"] = "needs_review"
    screening["findings"] = [
        {
            "code": "pipe_to_shell_download",
            "category": "external_service",
            "severity": "warning",
            "message": "Synthetic shell invocation indicator.",
            "evidence_refs": ["SKILL.md"],
        }
    ]
    _set_reference_digest(payload, "static-screening", screening)


def _synthetic_finding() -> SecurityFinding:
    return SecurityFinding(
        code="synthetic_indicator",
        category="external_service",
        severity="warning",
        message="Synthetic fixture.",
        evidence_refs=("SKILL.md",),
    )


def _declared_finding_fields(finding: SecurityFinding, update: dict[str, Any]) -> dict[str, Any]:
    return {
        **finding.model_dump(mode="json"),
        **{key: value for key, value in update.items() if key in SecurityFinding.model_fields},
    }


def _nested_screening_forgery(screening: dict[str, Any], mutation: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if mutation == "numeric_flag":
        changes: dict[str, object] = {"mutation_performed": 0}
        return changes, {**screening, **changes}
    finding = _synthetic_finding()
    cyclic: list[object] = []
    cyclic.append(cyclic)
    updates: dict[str, dict[str, object]] = {
        "unknown": {"unknown": True},
        "bytes": {"message": b"Synthetic fixture."},
        "cycle": {"evidence_refs": cyclic},
    }
    changes = {"status": "needs_review", "findings": [finding.model_copy(update=updates[mutation])]}
    serialized = {**screening, "status": "needs_review", "findings": [finding.model_dump(mode="json")]}
    return changes, serialized


def _selected_screening_boundary(
    evidence: PreExecutionSafetyEvidence, payload: dict[str, Any], changes: dict[str, Any], boundary: str
) -> object:
    if boundary == "raw":
        payload["screening"].update(changes)
        return payload
    return evidence.model_copy(
        update={
            "screening": evidence.screening.model_copy(update=changes),
            "safety_receipt": PackageSafetyEvidenceReceipt.model_validate(payload["safety_receipt"]),
        }
    )


def _assert_invalid_audited_evidence(request: ProviderExecutionRequest, supplied: object) -> None:
    blocker = assess_pre_execution_safety(request, supplied, checked_at=NOW)
    assert blocker is not None and blocker.code == "invalid_package_safety_evidence"
    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(supplied)
