"""Safety evidence fixture construction and wire-format validation."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.pre_execution_safety import assess_pre_execution_safety
from skills_sdk.models.packaging import PackageReceiptV2
from skills_sdk.models.pre_execution_safety import SAFETY_CHECK_IDS, CapabilitySafetyReview, PreExecutionSafetyEvidence
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.risk import SecurityScreeningResult
from skills_sdk.models.safety import PackageSafetyEvidenceReceipt
from skills_sdk.packaging import build_skill_package
from skills_sdk.validation.security_screening import screen_package_security
from tests.installed_observed_calibration_smoke import _fixture_list, _fixture_present
from tests.test_provider_execution_contracts import _request

NOW = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)


def synthetic_safety_evidence(
    package_receipt: PackageReceiptV2, screening: SecurityScreeningResult, observed_at: datetime
) -> PreExecutionSafetyEvidence:
    """Explicit fixture review of all six categories, not a production admission helper."""
    checks = _review_checklist()
    digests = _fixture_review_digests(checks, screening)
    safety = _fixture_safety_receipt(package_receipt, observed_at, digests)
    return PreExecutionSafetyEvidence(
        package_receipt=package_receipt,
        safety_receipt=safety,
        screening=screening,
        checklist=checks,
    )


def _review_checklist() -> tuple[CapabilitySafetyReview, ...]:
    return tuple(
        CapabilitySafetyReview(
            check_id=check_id,
            status="reviewed_no_issue",
            rationale="Controlled fixture review covers this capability.",
            evidence_ids=("review-report",),
        )
        for check_id in SAFETY_CHECK_IDS
    )


def _fixture_review_digests(
    checks: tuple[CapabilitySafetyReview, ...], screening: SecurityScreeningResult
) -> dict[str, str]:
    return {
        "review-report": "c" * 64,
        "static-screening": canonical_json_sha256(screening.model_dump(mode="json")),
        "capability-checklist": canonical_json_sha256(
            {
                "version": "sdk-capability-checklist/v1",
                "checks": [item.model_dump(mode="json") for item in checks],
            }
        ),
    }


_FIXTURE_REVIEW = {
    "schema_version": "package-safety-evidence/v1",
    "receipt_id": "fixture-safety-review",
    "lane": "safety_review",
    "reviewer": {"adapter_id": "review/fixture", "adapter_version_or_digest": "v1", "method": "manual_review"},
    "status": "reviewed_no_issue",
}


def _fixture_safety_receipt(
    package_receipt: PackageReceiptV2, observed_at: datetime, digests: dict[str, str]
) -> PackageSafetyEvidenceReceipt:
    return PackageSafetyEvidenceReceipt.model_validate(
        {
            **_FIXTURE_REVIEW,
            "candidate": package_receipt.candidate,
            "input_receipt_id": package_receipt.receipt_id,
            "package_digest": package_receipt.package_digest,
            "observed_at": observed_at.isoformat(),
            "evidence": _fixture_safety_references(digests),
        }
    )


def _fixture_safety_references(digests: dict[str, str]) -> list[dict[str, str]]:
    return [
        {"evidence_id": key, "kind": "manual_review", "ref": f"evidence/{key}.json", "sha256": digest}
        for key, digest in digests.items()
    ]


def safety_for_package(package_root: Path, source_revision: str, observed_at: datetime) -> PreExecutionSafetyEvidence:
    """Capture and review only the disposable source fixture supplied by a test."""
    upstream = build_skill_package(package_root, source_revision=source_revision, clock=lambda: observed_at)
    screening = screen_package_security(package_root, upstream)
    if not isinstance(screening, SecurityScreeningResult):
        raise ValueError("fixture must have valid bound source")
    return synthetic_safety_evidence(upstream, screening, observed_at)


def _bound() -> tuple[ProviderExecutionRequest, PreExecutionSafetyEvidence]:
    upstream = _fixture_package_receipt()
    screening = _fixture_screening(upstream)
    evidence = synthetic_safety_evidence(upstream, screening, NOW)
    safety = evidence.safety_receipt
    payload = _request()
    assert upstream.candidate is not None
    payload.update(
        candidate=upstream.candidate.model_dump(mode="json"),
        package_safety_receipt_id=safety.receipt_id,
        package_safety_receipt_sha256=canonical_json_sha256(safety.model_dump(mode="json")),
    )
    return ProviderExecutionRequest.model_validate(payload), evidence


def test_packaged_schema_and_registry_reject_upstream_contradictions() -> None:
    _, evidence = _bound()
    registry = SchemaRegistry()
    payload = evidence.model_dump(mode="json")
    registry.validate("pre-execution-safety-evidence.v1", payload)
    review = cast(dict[str, object], payload["safety_receipt"])
    review["input_receipt_id"] = "other-upstream"
    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(payload)
    with pytest.raises(ContractError):
        registry.validate("pre-execution-safety-evidence.v1", payload)
    registry.validate("pre-execution-safety-evidence.v1", evidence.model_dump(mode="json"))


@pytest.mark.parametrize(
    "rationale",
    [
        "dbPassword=opaque-value",
        "dbPassword\u00a0=opaque-value",
        "source at\u00a0/opt/company/config.json",
        "Failed to read **/opt/company/config.json**",
        "Cannot read {/opt/acme/internal/config.json}",
        "lookup failed@/opt/customer-a/config",
        "lookup failed@//opt/customer-a/config",
    ],
)
def test_checklist_rationale_rejects_private_text_in_model_and_schema(rationale: str) -> None:
    _, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    payload["checklist"][0]["rationale"] = rationale

    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("pre-execution-safety-evidence.v1", payload)
    assert not Draft202012Validator(SchemaRegistry().load("pre-execution-safety-evidence.v1")).is_valid(payload)


def _changed_checklist_payload(change: str) -> dict[str, object]:
    _, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    _mutate_checklist(payload["checklist"], change)
    _bind_checklist_digest(payload)
    return payload


@pytest.mark.parametrize(
    "change",
    [
        "empty",
        "missing",
        "extra",
        "duplicate",
        "reordered",
        "evidence_duplicate",
        "token=private-value-long",
        "API_KEY: fixture-value",
        "Bearer fixture-value",
        "Fixture uses /" + "Users/fixture/private.",
        "file:" + "/" * 3 + "tmp/fixture",
        "   ",
        *(chr(code) for code in range(28, 32)),
        "\u0085",
    ],
)
def test_standalone_schema_rejects_checklist_contradictions_and_recovers(change: str) -> None:
    validator = _standalone_validator()
    request, valid = _bound()
    accepted = valid.model_dump(mode="json")
    validator.validate(accepted)
    changed = _changed_checklist_payload(change)
    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(changed)
    assert list(validator.iter_errors(changed)), change
    with pytest.raises(ContractError):
        SchemaRegistry().validate("pre-execution-safety-evidence.v1", changed)
    blocker = assess_pre_execution_safety(_rebind_review(request, changed), changed, checked_at=NOW)
    assert blocker is not None and blocker.code == "invalid_package_safety_evidence"
    validator.validate(accepted)
    assert assess_pre_execution_safety(request, valid, checked_at=NOW) is None


@pytest.mark.parametrize(
    "rationale",
    [
        "Public synthetic rationale.",
        "Reviewed résumé and 安全 checks.",
        "  Reviewed synthetic input.  ",
        "\u3000Reviewed synthetic input.\u3000",
        "\ufeff",
        "token\ufeff=fixture-value",
    ],
)
def test_rationale_valid_neighbours_accept_at_every_boundary(rationale: str) -> None:
    """Preserve valid public Unicode text and the contract's existing trimming."""
    schema = SchemaRegistry().load("pre-execution-safety-evidence.v1")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    raw = _changed_checklist_payload(rationale)
    validator.validate(raw)
    normalized = CapabilitySafetyReview.model_validate(_fixture_list(raw["checklist"])[0]).rationale
    payload = _changed_checklist_payload(normalized)
    request, _ = _bound()
    PreExecutionSafetyEvidence.model_validate(payload)
    SchemaRegistry().validate("pre-execution-safety-evidence.v1", payload)
    assert assess_pre_execution_safety(_rebind_review(request, payload), payload, checked_at=NOW) is None


def test_rationale_projections_avoid_engine_dependent_whitespace_shorthand() -> None:
    """Retain portable regex semantics alongside the behavioural neighbour cases."""
    schema = SchemaRegistry().load("pre-execution-safety-evidence.v1")
    constraints = schema["$defs"]["CapabilitySafetyReview"]["properties"]["rationale"]["allOf"]
    patterns = [item.get("pattern", item.get("not", {}).get("pattern", "")) for item in constraints]
    assert all(r"\s" not in pattern and r"\S" not in pattern for pattern in patterns)


def test_standalone_schema_marks_digest_and_cross_object_checks_as_semantic() -> None:
    """Keep standalone structural acceptance separate from model binding proof."""
    schema = SchemaRegistry().load("pre-execution-safety-evidence.v1")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    _, valid = _bound()
    changed = valid.model_dump(mode="json")
    changed["safety_receipt"]["input_receipt_id"] = "other-upstream"
    validator.validate(changed)
    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(changed)
    metadata = schema["x-skills-sdk-semantic-validator"]
    assert metadata["entrypoint"] == "skills_sdk.core.schema_registry.SchemaRegistry.validate"
    assert metadata["required_for"]
    assert "digest" in schema["$comment"]


@pytest.mark.parametrize("field", ["schema_version", "safe"])
def test_evidence_schema_rejects_unknown_or_changed_contract(field: str) -> None:
    _, evidence = _bound()
    payload = evidence.model_dump(mode="json")
    payload[field] = "pre-execution-safety-evidence/v2" if field == "schema_version" else True
    with pytest.raises(ContractError):
        SchemaRegistry().validate("pre-execution-safety-evidence.v1", payload)


def _rebind_review(request: ProviderExecutionRequest, payload: dict[str, object]) -> ProviderExecutionRequest:
    review = cast(dict[str, object], payload["safety_receipt"])
    normalized = PackageSafetyEvidenceReceipt.model_validate(review).model_dump(mode="json")
    return request.model_copy(update={"package_safety_receipt_sha256": canonical_json_sha256(normalized)})


def _fixture_package_receipt() -> PackageReceiptV2:
    path = Path(__file__).parent / "fixtures/package-receipts/accepted-v2.json"
    upstream = PackageReceiptV2.model_validate_json(path.read_text(encoding="utf-8"))
    assert upstream.candidate is not None and upstream.manifest is not None
    return upstream


def _fixture_screening(upstream: PackageReceiptV2) -> SecurityScreeningResult:
    return SecurityScreeningResult(
        candidate=_fixture_present(upstream.candidate),
        sensor_ids=("sdk-static-signature-v1",),
        status="pass",
        scanned_paths=tuple(item.path for item in _fixture_present(upstream.manifest).files),
    )


def _mutate_checklist(checks: list[dict[str, Any]], change: str) -> None:
    if change == "empty":
        checks.clear()
    elif change == "missing":
        checks.pop()
    elif change == "extra":
        checks.append(deepcopy(checks[0]))
    elif change == "duplicate":
        checks[1] = deepcopy(checks[0])
    else:
        _mutate_checklist_order_or_fields(checks, change)


def _mutate_checklist_order_or_fields(checks: list[dict[str, Any]], change: str) -> None:
    if change == "reordered":
        checks[0], checks[1] = checks[1], checks[0]
    elif change == "evidence_duplicate":
        checks[0]["evidence_ids"] *= 2
    else:
        checks[0]["rationale"] = change


def _bind_checklist_digest(payload: dict[str, Any]) -> None:
    checklist = {"version": payload["checklist_version"], "checks": payload["checklist"]}
    _set_reference_digest(payload, "capability-checklist", checklist)


def _set_reference_digest(payload: dict[str, Any], evidence_id: str, evidence: object) -> None:
    for reference in payload["safety_receipt"]["evidence"]:
        if reference["evidence_id"] == evidence_id:
            reference["sha256"] = canonical_json_sha256(evidence)


def _standalone_validator() -> Draft202012Validator:
    return Draft202012Validator(
        SchemaRegistry().load("pre-execution-safety-evidence.v1"), format_checker=FormatChecker()
    )
