"""Direct-input boundary regressions for package safety evidence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceipt, PackageReceiptV2
from skills_sdk.models.safety import (
    PackageSafetyEvidenceReceipt,
    PackageSafetyEvidenceReference,
    PackageSafetyFinding,
    PackageSafetyReviewer,
)

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "package-receipts"


def _payload() -> dict[str, object]:
    return {**_review_identity(), **_review_observation()}


def _review_identity() -> dict[str, object]:
    return {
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
    }


def _review_observation() -> dict[str, object]:
    return {
        "reviewer": {"adapter_id": "review/manual", "adapter_version_or_digest": "v1", "method": "manual_review"},
        "status": "reviewed_no_issue",
        "observed_at": "2026-08-30T14:00:00Z",
        "evidence": [_review_evidence()],
        "findings": [],
        "blocker": None,
        "blockers": [],
        "mutation_performed": False,
        "rights_decision_performed": False,
        "admission_performed": False,
    }


def _review_evidence() -> dict[str, str]:
    return {
        "evidence_id": "review-report",
        "kind": "manual_review",
        "ref": "evidence/safety-review.json",
        "sha256": "c" * 64,
    }


def _finding_payload(category: str, message: str) -> dict[str, object]:
    return {
        "code": "unsafe_operation",
        "category": category,
        "severity": "blocker",
        "message": message,
        "evidence_ids": ["review-report"],
    }


def _issue_found(finding: object) -> dict[str, object]:
    blocker = {
        "code": "issue_found",
        "message": "package safety issue found",
        "evidence_refs": ["evidence/safety-review.json"],
    }
    return {**_payload(), "status": "issue_found", "findings": [finding], "blocker": blocker, "blockers": [blocker]}


def _assert_rejected_at_all_boundaries(payload: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_safety_receipt_rejects_excessive_adapter_input_nesting() -> None:
    payload = _payload()
    nested: object = None
    for _ in range(102):
        nested = [nested]
    payload["adapter_input"] = nested

    with pytest.raises(ValidationError, match="maximum JSON nesting depth"):
        PackageSafetyEvidenceReceipt.model_validate(payload)


def test_safety_observed_at_rejects_non_rfc3339_offsets_at_all_boundaries() -> None:
    payload = _payload()
    payload["observed_at"] = "2026-08-30T14:00:00+0000"

    _assert_rejected_at_all_boundaries(payload, "observed_at must be an RFC3339 string")


@pytest.mark.parametrize("value", ['{"token":"opaque-value"}', "{'password':'opaque-value'}"])
def test_safety_rejects_quoted_credential_keys_at_all_boundaries(value: str) -> None:
    finding = _finding_payload("unsafe_operation", f"declared credential-shaped input {value}")
    _assert_rejected_at_all_boundaries(_issue_found(finding), "credential-shaped")


@pytest.mark.parametrize("value", ["AWS_ACCESS_KEY_ID=opaque-value", "access_key_id: opaque-value"])
def test_safety_rejects_access_key_assignments_at_all_boundaries(value: str) -> None:
    finding = _finding_payload("secret", value)
    _assert_rejected_at_all_boundaries(_issue_found(finding), "credential-shaped")


@pytest.mark.parametrize(
    "value",
    [
        "source at $" + "HOME/review.json",
        "$" + "TMPDIR/safety.json",
        "build\\output",
        "workspace\\private\\skill.md",
        "eyJ" + "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturevalue",
    ],
)
def test_safety_rejects_environment_paths_and_raw_jwts_at_all_boundaries(value: str) -> None:
    finding = _finding_payload("secret", value)
    _assert_rejected_at_all_boundaries(_issue_found(finding), "credential-shaped")


def test_safety_package_digest_rejects_whitespace_at_all_boundaries() -> None:
    payload = _payload()
    payload["package_digest"] = " " + "a" * 64 + " "

    _assert_rejected_at_all_boundaries(payload, "package digest must already be normalized")


def test_safety_revalidates_mutated_nested_model_instances() -> None:
    finding = PackageSafetyFinding(
        code="unsafe_operation",
        category="secret",
        severity="blocker",
        message="declared operation requires review",
        evidence_ids=("review-report",),
    )
    payload = _issue_found(finding.model_copy(update={"message": "password=hunter2"}))
    with pytest.raises(ValidationError, match="credential-shaped"):
        PackageSafetyEvidenceReceipt.model_validate(payload)


def test_safety_rejects_control_whitespace_credential_keys_at_all_boundaries() -> None:
    finding = _finding_payload("unsafe_operation", "declared token\x1c=opaque-value")
    _assert_rejected_at_all_boundaries(_issue_found(finding), "credential-shaped")


def test_safety_rejects_generator_carried_bytes_at_direct_model_boundary() -> None:
    finding = _finding_payload("unsafe_operation", "declared operation requires review")
    finding["evidence_ids"] = (value for value in [b"review-report"])
    payload = _issue_found(finding)
    with pytest.raises(ValidationError, match="JSON-compatible containers"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="invalid_json_value"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_safety_accepts_nested_exported_contract_models() -> None:
    payload = _payload()
    payload["candidate"] = PackageCandidateIdentity.model_validate(payload["candidate"])
    payload["reviewer"] = PackageSafetyReviewer.model_validate(payload["reviewer"])
    evidence = payload["evidence"]
    assert isinstance(evidence, list)
    payload["evidence"] = tuple(PackageSafetyEvidenceReference.model_validate(item) for item in evidence)

    receipt = PackageSafetyEvidenceReceipt.model_validate(payload)

    assert receipt.candidate.package_id == "synthetic-skill"


def test_safety_rejects_whitespace_candidate_identity_before_upstream_binding() -> None:
    upstream = PackageReceiptV2.model_validate(
        json.loads((FIXTURE_ROOT / "accepted-v2.json").read_text(encoding="utf-8"))
    )
    payload = _bound_payload(upstream)
    candidate = payload["candidate"]
    assert isinstance(candidate, dict)
    candidate["package_id"] = f" {candidate['package_id']} "
    _assert_rejected_at_all_boundaries(payload, "safety candidate identity fields must already be normalized")


def _bound_payload(upstream: PackageReceipt | PackageReceiptV2) -> dict[str, object]:
    assert upstream.candidate is not None
    assert upstream.package_digest is not None
    payload = _payload()
    payload["candidate"] = upstream.candidate.model_dump(mode="json")
    payload["input_receipt_id"] = upstream.receipt_id
    payload["package_digest"] = upstream.package_digest
    return payload


def test_package_candidate_identity_keeps_its_existing_whitespace_normalization() -> None:
    candidate = PackageCandidateIdentity(
        package_id=" synthetic-skill ",
        source_revision=" " + "1" * 40 + " ",
        content_sha256=" " + "a" * 64 + " ",
    )

    assert candidate.package_id == "synthetic-skill"
    assert candidate.source_revision == "1" * 40
    assert candidate.content_sha256 == "a" * 64


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mutation_performed", 0),
        ("rights_decision_performed", 0.0),
        ("admission_performed", 0),
    ],
)
def test_safety_false_only_proof_fields_reject_non_boolean_values_at_all_boundaries(field: str, value: object) -> None:
    payload = _payload()
    payload[field] = value

    _assert_rejected_at_all_boundaries(payload, "false-only proof fields must be JSON booleans")


def test_safety_direct_binding_revalidates_mutated_typed_upstream_receipts() -> None:
    upstream = PackageReceiptV2.model_validate(
        json.loads((FIXTURE_ROOT / "accepted-v2.json").read_text(encoding="utf-8"))
    )
    assert upstream.candidate is not None
    forged_digest = "b" * 64
    payload = _payload()
    payload["candidate"] = upstream.candidate.model_dump(mode="json")
    payload["input_receipt_id"] = upstream.receipt_id
    payload["package_digest"] = forged_digest
    safety_receipt = PackageSafetyEvidenceReceipt.model_validate(payload)
    forged_upstream = upstream.model_copy(update={"package_digest": forged_digest})

    with pytest.raises(ValidationError, match="built package receipt digest must match the canonical manifest"):
        safety_receipt.validate_against_package_receipt(forged_upstream)


def test_safety_rejects_historical_v1_upstream_receipt_binding() -> None:
    upstream_receipt = PackageReceipt.model_validate(
        json.loads((FIXTURE_ROOT / "accepted.json").read_text(encoding="utf-8"))
    )
    payload = _bound_payload(upstream_receipt)
    safety_receipt = PackageSafetyEvidenceReceipt.model_validate(payload)

    with pytest.raises(ValueError, match="built v2 upstream package receipt"):
        safety_receipt.validate_against_package_receipt(cast(PackageReceiptV2, upstream_receipt))
    with pytest.raises(ContractError, match="upstream package receipt binding"):
        SchemaRegistry().validate_package_safety_evidence_against_package_receipt(payload, upstream_receipt)
