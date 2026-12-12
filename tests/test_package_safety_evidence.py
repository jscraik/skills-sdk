from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.receipts import Receipt, parse_receipt
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.packaging import PackageReceiptV2
from skills_sdk.models.safety import PackageSafetyEvidenceReceipt
from tests.installed_observed_calibration_smoke import _fixture_list, _fixture_mapping

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "package-receipts"


_BASE_RECEIPT = {
    "schema_version": "package-safety-evidence/v1",
    "receipt_id": "package-safety-review-1234",
    "candidate": {
        "schema_version": "package-candidate/v1",
        "package_id": "synthetic-skill",
        "source_revision": "1" * 40,
        "content_sha256": "a" * 64,
    },
    "lane": "safety_review",
    "input_receipt_id": "package-receipt-1234",
    "package_digest": "a" * 64,
    "reviewer": {
        "adapter_id": "review/manual",
        "adapter_version_or_digest": "v1",
        "method": "manual_review",
    },
    "status": "reviewed_no_issue",
    "observed_at": "2026-08-29T09:00:00Z",
    "evidence": [
        {
            "evidence_id": "review-report",
            "kind": "manual_review",
            "ref": "evidence/safety-review.json",
            "sha256": "c" * 64,
        }
    ],
    "findings": [],
    "blocker": None,
    "blockers": [],
    "mutation_performed": False,
    "rights_decision_performed": False,
    "admission_performed": False,
}
_ISSUE_FINDING = {
    "code": "unsafe_operation",
    "category": "unsafe_operation",
    "severity": "blocker",
    "message": "declared operation requires review",
    "evidence_ids": ["review-report"],
}
_ISSUE_BLOCKER: dict[str, object] = {
    "code": "issue_found",
    "message": "package safety issue found",
    "evidence_refs": ["evidence/safety-review.json"],
}
_INSUFFICIENT_BLOCKER: dict[str, object] = {
    "code": "metadata_insufficient",
    "message": "metadata cannot establish a review result",
    "evidence_refs": [],
}


def _payload(status: str = "reviewed_no_issue") -> dict[str, object]:
    """Create isolated evidence and attach the proof required by the selected state."""
    payload: dict[str, object] = deepcopy(dict(_BASE_RECEIPT))
    payload["status"] = status
    if status in {"not_reviewed", "metadata_insufficient"}:
        payload["evidence"] = []
    if status == "issue_found":
        payload["findings"] = [deepcopy(_ISSUE_FINDING)]
        _add_blocker(payload, _ISSUE_BLOCKER)
    if status == "metadata_insufficient":
        _add_blocker(payload, _INSUFFICIENT_BLOCKER)
    return payload


def _add_blocker(payload: dict[str, object], fixture: dict[str, object]) -> None:
    """Use one independent primary blocker consistently in both receipt fields."""
    blocker = deepcopy(fixture)
    payload["blocker"] = blocker
    payload["blockers"] = [blocker]


@pytest.mark.parametrize(
    "status",
    ["not_reviewed", "reviewed_no_issue", "issue_found", "metadata_insufficient"],
)
def test_all_package_safety_states_validate_in_model_registry_and_draft(status: str) -> None:
    payload = _payload(status)
    receipt = PackageSafetyEvidenceReceipt.model_validate(payload)
    SchemaRegistry().validate("package-safety-evidence.v1", payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    errors = list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(payload))

    assert receipt.status == status
    assert errors == []


def test_reviewed_no_issue_requires_evidence_in_model_and_draft() -> None:
    payload = _payload()
    payload["evidence"] = []

    with pytest.raises(ValidationError, match="requires evidence"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


@pytest.mark.parametrize(
    ("status", "missing_fields"),
    [
        ("reviewed_no_issue", ("evidence",)),
        ("issue_found", ("evidence", "findings", "blockers")),
        ("metadata_insufficient", ("blockers",)),
    ],
)
def test_state_required_fields_cannot_be_omitted_in_any_validation_lane(
    status: str,
    missing_fields: tuple[str, ...],
) -> None:
    payload = _payload(status)
    for field in missing_fields:
        payload.pop(field)

    with pytest.raises(ValidationError):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_issue_found_rejects_info_only_findings_in_model_and_draft() -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["severity"] = "info"

    with pytest.raises(ValidationError, match="warning or blocker"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


def test_findings_must_reference_supplied_evidence_ids() -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["evidence_ids"] = ["missing-report"]

    with pytest.raises(ValidationError, match="supplied evidence ids"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_blockers_must_reference_supplied_digest_bound_evidence() -> None:
    payload = _payload("issue_found")
    blocker = payload["blocker"]
    blockers = payload["blockers"]
    assert isinstance(blocker, dict)
    assert isinstance(blockers, list)
    blocker["evidence_refs"] = ["evidence/not-supplied.json"]
    blockers[0] = blocker

    with pytest.raises(ValidationError, match="digest-bound evidence"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_schema_names_structural_only_package_safety_semantics() -> None:
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    _assert_semantic_metadata(schema)
    for payload in (_missing_evidence_id(), _missing_evidence_ref(), _primary_not_first()):
        assert not list(Draft202012Validator(schema).iter_errors(payload))
        with pytest.raises(ValidationError):
            PackageSafetyEvidenceReceipt.model_validate(payload)
        with pytest.raises(ContractError, match="contract_validation_failed"):
            SchemaRegistry().validate("package-safety-evidence.v1", payload)


def _assert_semantic_metadata(schema: dict[str, object]) -> None:
    """Check the schema explicitly names the semantic and upstream validation entrypoints."""
    entrypoint = "skills_sdk.core.schema_registry.SchemaRegistry"
    assert schema["$comment"] == (
        "Validate evidence-id references, unique finding codes, and primary blocker ordering with "
        f"{entrypoint}.validate."
    )
    assert schema["x-skills-sdk-semantic-validator"] == {
        "entrypoint": f"{entrypoint}.validate",
        "required_for": _SEMANTIC_CHECKS,
        "external_entrypoint": f"{entrypoint}.validate_package_safety_evidence_against_package_receipt",
        "external_inputs_required_for": [
            "input receipt id, candidate, and package digest must match a supplied package-receipt/v2",
        ],
    }


_SEMANTIC_CHECKS = [
    "findings must reference supplied evidence ids",
    "finding codes, evidence ids, and evidence refs must be unique",
    "issue and insufficient states must retain the primary blocker first",
    "blocker evidence refs must resolve to supplied digest-bound evidence",
]


def _missing_evidence_id() -> dict[str, object]:
    """Keep a structurally valid finding with an unknown evidence ID."""
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["evidence_ids"] = ["missing-report"]
    return payload


def _missing_evidence_ref() -> dict[str, object]:
    """Keep a blocker with an unresolved digest-bound evidence reference."""
    payload = _payload("issue_found")
    blocker = payload["blocker"]
    blockers = payload["blockers"]
    assert isinstance(blocker, dict)
    assert isinstance(blockers, list)
    blocker["evidence_refs"] = ["evidence/not-supplied.json"]
    blockers[0] = blocker
    return payload


def _primary_not_first() -> dict[str, object]:
    """Keep a primary blocker behind the secondary blocker."""
    payload = _payload("issue_found")
    primary = payload["blocker"]
    assert isinstance(primary, dict)
    assert isinstance(payload["blockers"], list)
    secondary = deepcopy(primary)
    secondary["code"] = "secondary_review"
    secondary["message"] = "secondary review blocker"
    payload["blockers"] = [secondary, primary]
    return payload


def test_safety_receipt_accepts_upstream_manifest_digest_distinct_from_source_identity() -> None:
    upstream, payload = _bound_payload()
    assert upstream.candidate is not None
    assert upstream.package_digest != upstream.candidate.content_sha256
    registry = SchemaRegistry()
    schema = registry.load("package-safety-evidence.v1")
    assert not list(Draft202012Validator(schema).iter_errors(payload))
    receipt = PackageSafetyEvidenceReceipt.model_validate(payload)
    registry.validate("package-safety-evidence.v1", payload)
    assert receipt.input_receipt_id == upstream.receipt_id
    assert receipt.package_digest == upstream.package_digest
    receipt.validate_against_package_receipt(upstream)
    registry.validate_package_safety_evidence_against_package_receipt(payload, upstream)


def _bound_payload(status: str = "reviewed_no_issue") -> tuple[PackageReceiptV2, dict[str, object]]:
    """Bind synthetic safety evidence to the accepted upstream build receipt."""
    upstream = PackageReceiptV2.model_validate(
        json.loads((FIXTURE_ROOT / "accepted-v2.json").read_text(encoding="utf-8"))
    )
    assert upstream.candidate is not None
    assert upstream.package_digest is not None
    payload = _payload(status)
    payload["candidate"] = upstream.candidate.model_dump(mode="json")
    payload["input_receipt_id"] = upstream.receipt_id
    payload["package_digest"] = upstream.package_digest
    return upstream, payload


@pytest.mark.parametrize("field", ["input_receipt_id", "candidate", "package_digest"])
def test_safety_receipt_rejects_mismatched_upstream_package_receipt_binding(field: str) -> None:
    upstream, payload = _bound_payload()
    if field == "input_receipt_id":
        payload[field] = "other-package-receipt"
    elif field == "candidate":
        payload[field] = {**_fixture_mapping(payload[field]), "content_sha256": "b" * 64}
    else:
        payload[field] = "b" * 64

    safety_receipt = PackageSafetyEvidenceReceipt.model_validate(payload)
    with pytest.raises(ValueError, match="upstream package receipt"):
        safety_receipt.validate_against_package_receipt(upstream)
    with pytest.raises(ContractError, match="upstream package receipt binding"):
        SchemaRegistry().validate_package_safety_evidence_against_package_receipt(payload, upstream)


def test_safety_receipt_rejects_non_json_upstream_package_receipt_mappings() -> None:
    upstream, payload = _bound_payload("not_reviewed")
    payload["observed_at"] = "2026-08-30T14:00:00Z"
    raw_upstream = upstream.model_dump(mode="json")
    raw_upstream["receipt_id"] = b"synthetic-package-receipt-2"

    with pytest.raises(ContractError, match="invalid_json_value"):
        SchemaRegistry().validate_package_safety_evidence_against_package_receipt(payload, raw_upstream)


def test_duplicate_evidence_refs_fail_semantic_validation() -> None:
    payload = _payload()
    evidence = payload["evidence"]
    assert isinstance(evidence, list)
    evidence.append({**evidence[0], "evidence_id": "second-report", "sha256": "d" * 64})
    schema = SchemaRegistry().load("package-safety-evidence.v1")

    assert not list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ValidationError, match="evidence refs must be unique"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_duplicate_blockers_fail_in_model_and_draft() -> None:
    payload = _payload("issue_found")
    blockers = payload["blockers"]
    assert isinstance(blockers, list)
    blockers.append(deepcopy(blockers[0]))

    with pytest.raises(ValidationError, match="blockers must be unique"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


def test_safety_receipt_requires_lane_at_all_boundaries() -> None:
    payload = _payload()
    payload.pop("lane")

    with pytest.raises(ValidationError):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        parse_receipt(payload)


def test_safety_receipt_requires_schema_version_at_all_boundaries() -> None:
    payload = _payload()
    payload.pop("schema_version")

    with pytest.raises(ValidationError):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)
    with pytest.raises(ContractError, match="invalid_receipt_schema_version"):
        parse_receipt(payload)


def test_package_safety_contract_rejects_generic_safe_boolean() -> None:
    payload = _payload()
    payload["safe"] = True

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize("field", ["receipt_id", "input_receipt_id"])
def test_safety_receipt_ids_reject_credential_shapes_at_all_boundaries(field: str) -> None:
    payload = _payload()
    payload[field] = "ghp_secret_marker"

    with pytest.raises(ValidationError, match="credential-shaped"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        parse_receipt(payload)


@pytest.mark.parametrize("field", ["receipt_id", "input_receipt_id"])
def test_safety_receipt_ids_reject_surrounding_whitespace_at_all_boundaries(field: str) -> None:
    payload = _payload()
    payload[field] = f" {payload[field]} "

    with pytest.raises(ValidationError, match="already be normalized"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        parse_receipt(payload)


@pytest.mark.parametrize(
    ("status", "generic_status"),
    [
        ("not_reviewed", "blocked"),
        ("reviewed_no_issue", "pass"),
        ("issue_found", "blocked"),
        ("metadata_insufficient", "blocked"),
    ],
)
def test_generic_parser_preserves_safety_state_and_immutable_payload(status: str, generic_status: str) -> None:
    payload = _payload(status)
    original = deepcopy(payload)
    receipt = parse_receipt(payload)
    payload["status"] = "not_reviewed"

    assert (receipt.status, receipt.artifact_status) == (generic_status, status)
    assert receipt.candidate is not None
    assert receipt.candidate.package_id == "synthetic-skill"
    assert receipt.evidence == tuple(
        item["ref"] for item in _fixture_list(original["evidence"]) if isinstance(item, dict)
    )
    assert receipt.payload["status"] == status
    if status == "not_reviewed":
        _assert_not_reviewed_blocker(receipt)


def _assert_not_reviewed_blocker(receipt: Receipt) -> None:
    """Verify the parser derives the expected blocker for an unperformed review."""
    assert receipt.blocker is not None
    assert receipt.blocker.code == "not_reviewed"
    assert receipt.blocker.message == "package safety review was not performed"
    assert receipt.blocker.evidence_refs == ()


def test_safety_contract_does_not_reinterpret_existing_receipt_families() -> None:
    with pytest.raises(ContractError, match="unsupported_receipt_family"):
        parse_receipt({"schema_version": "package-safety-evidence/v2"})
    with pytest.raises(ContractError, match="invalid_receipt_schema_version"):
        parse_receipt({"schema_version": None})
