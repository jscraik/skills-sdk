from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from skills_sdk import (
    ProviderExecutionRequest,
    ProviderExecutionResult,
)
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.safety import PackageSafetyEvidenceReceipt

FIXTURES = Path(__file__).parent / "fixtures" / "provider-execution"


def _candidate() -> dict[str, object]:
    return {
        "schema_version": "package-candidate/v1",
        "package_id": "synthetic-skill",
        "source_revision": "1" * 40,
        "content_sha256": "a" * 64,
    }


def _provider() -> dict[str, object]:
    return {
        "schema_version": "provider-identity/v2",
        "provider_id": "synthetic-provider",
        "provider_kind": "external",
        "model_id": "provider/model-v1",
        "version_or_digest": "v1",
        "adapter_id": "synthetic-adapter",
        "adapter_version_or_digest": "v1",
    }


_SAFETY_RECEIPT = {
    "schema_version": "package-safety-evidence/v1",
    "receipt_id": "package-safety-review-1234",
    "candidate": _candidate(),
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


def _safety_receipt() -> PackageSafetyEvidenceReceipt:
    """Provide independent reviewer evidence for request binding."""
    return PackageSafetyEvidenceReceipt.model_validate(deepcopy(_SAFETY_RECEIPT))


_REQUEST = {
    "schema_version": "provider-execution-request/v1",
    "request_id": "request-1234",
    "candidate": _candidate(),
    "scenario_set_id": "scenario-set-1",
    "case_id": "case-1",
    "provider": _provider(),
    "declared_capability": "response_generation",
    "input_sha256": "b" * 64,
    "idempotency_key_sha256": "c" * 64,
    "package_safety_receipt_id": "package-safety-review-1234",
    "package_safety_receipt_sha256": "d" * 64,
    "prepared_at": "2026-08-29T14:00:00Z",
    "status": "prepared",
    "blocker": None,
    "evidence_refs": ["evidence/request.json"],
    "provider_execution_performed": False,
    "credentials_included": False,
    "raw_payloads_included": False,
    "cost_claimed": False,
}


def _request(status: str = "prepared") -> dict[str, object]:
    """Create an independent request with the selected preparation status."""
    payload: dict[str, object] = deepcopy(dict(_REQUEST))
    payload["status"] = status
    if status == "blocked":
        payload["blocker"] = {
            "code": "safety_review_required",
            "category": "safety",
            "evidence_refs": ["evidence/safety.json"],
        }
    return payload


_RESULT = {
    "schema_version": "provider-execution-result/v1",
    "result_id": "result-1234",
    "request_id": "request-1234",
    "request_sha256": "e" * 64,
    "idempotency_key_sha256": "c" * 64,
    "candidate": _candidate(),
    "scenario_set_id": "scenario-set-1",
    "case_id": "case-1",
    "provider": _provider(),
    "status": "completed",
    "started_at": "2026-08-29T14:01:00Z",
    "finished_at": "2026-08-29T14:01:02Z",
    "output_sha256": "f" * 64,
    "usage": {"unit_kind": "tokens", "input_units": 3, "output_units": 2, "total_units": 5},
    "evidence_refs": ["evidence/result.json"],
    "blocker": None,
    "error": None,
    "replay_of_result_id": None,
    "replay_of_result_sha256": None,
    "sdk_execution_performed": False,
    "credentials_retained": False,
    "raw_payloads_retained": False,
    "cost_claimed": False,
}


_RESULT_CHANGES: dict[str, dict[str, object]] = {
    "failed": {
        "output_sha256": None,
        "error": {
            "code": "provider_rejected",
            "category": "provider",
            "retryable": False,
            "evidence_refs": ["evidence/error.json"],
        },
    },
    "blocked": {
        "output_sha256": None,
        "usage": None,
        "blocker": {
            "code": "policy_blocked",
            "category": "policy",
            "evidence_refs": ["evidence/policy.json"],
        },
    },
    "indeterminate": {
        "output_sha256": None,
        "usage": None,
        "error": {
            "code": "transport_indeterminate",
            "category": "transport",
            "retryable": True,
            "evidence_refs": ["evidence/transport.json"],
        },
    },
}


def _result(status: str = "completed") -> dict[str, object]:
    """Create an independent result with evidence for the selected outcome."""
    payload: dict[str, object] = deepcopy(dict(_RESULT))
    payload["status"] = status
    payload.update(deepcopy(_RESULT_CHANGES.get(status, {})))
    return payload


def _assert_model_draft_and_registry_reject(payload: dict[str, object]) -> None:
    schema_version = str(payload["schema_version"])
    model = ProviderExecutionRequest if schema_version.endswith("request/v1") else ProviderExecutionResult
    schema_name = schema_version.replace("/", ".")

    with pytest.raises(ValidationError):
        model.model_validate(payload)
    schema = SchemaRegistry().load(schema_name)
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match=r"contract_validation_failed|invalid_json_value"):
        SchemaRegistry().validate(schema_name, payload)


@pytest.mark.parametrize(
    ("schema_name", "payload"),
    [
        ("provider-execution-request.v1", _request()),
        ("provider-execution-request.v1", _request("blocked")),
        ("provider-execution-result.v1", _result()),
        ("provider-execution-result.v1", _result("failed")),
        ("provider-execution-result.v1", _result("blocked")),
        ("provider-execution-result.v1", _result("indeterminate")),
    ],
)
def test_provider_execution_states_validate_in_model_registry_and_draft(
    schema_name: str, payload: dict[str, object]
) -> None:
    model = ProviderExecutionRequest if "request" in schema_name else ProviderExecutionResult
    instance = model.model_validate(payload)
    assert instance.status == payload["status"]
    assert model.model_validate(instance) == instance
    SchemaRegistry().validate(schema_name, payload)
    schema = SchemaRegistry().load(schema_name)
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(payload)) == []
    assert schema["x-skills-sdk-semantic-validator"]["entrypoint"].endswith("SchemaRegistry.validate")
    assert schema["x-skills-sdk-semantic-validator"]["external_inputs_required_for"]


@pytest.mark.parametrize(
    ("factory", "field"),
    [
        (_request, "provider_execution_performed"),
        (_request, "credentials_included"),
        (_request, "raw_payloads_included"),
        (_request, "cost_claimed"),
        (_result, "sdk_execution_performed"),
        (_result, "credentials_retained"),
        (_result, "raw_payloads_retained"),
        (_result, "cost_claimed"),
    ],
)
def test_false_only_adapter_claims_are_required_at_all_boundaries(
    factory: Callable[[], dict[str, object]], field: str
) -> None:
    payload = factory()
    del payload[field]
    _assert_model_draft_and_registry_reject(payload)


@pytest.mark.parametrize(
    "mutate",
    [
        None,
        lambda payload: payload.__setitem__("package_safety_receipt_id", "package-safety-review-other"),
        lambda payload: payload.__setitem__("package_safety_receipt_sha256", "e" * 64),
        lambda payload: payload.__setitem__("candidate", {**_candidate(), "content_sha256": "b" * 64}),
    ],
)
def test_request_must_bind_the_supplied_safety_receipt(mutate: Callable[[dict[str, object]], None] | None) -> None:
    safety = _safety_receipt()
    safety_payload = safety.model_dump(mode="json")
    request_payload = _request()
    request_payload["package_safety_receipt_sha256"] = canonical_json_sha256(safety_payload)
    request = ProviderExecutionRequest.model_validate(request_payload)
    if mutate is None:
        assert request.validate_against_package_safety_evidence(safety) is request
        SchemaRegistry().validate_provider_execution_request_against_safety_evidence(request_payload, safety_payload)
        return
    mutate(request_payload)
    _assert_invalid_safety_binding(request_payload, safety, safety_payload)


def _assert_invalid_safety_binding(
    request_payload: dict[str, object], safety: PackageSafetyEvidenceReceipt, safety_payload: dict[str, object]
) -> None:
    """Check both binding APIs reject valid requests with mismatched safety evidence."""
    request = ProviderExecutionRequest.model_validate(request_payload)
    with pytest.raises(ValueError, match=r"safety receipt|candidate"):
        request.validate_against_package_safety_evidence(safety)
    with pytest.raises(ContractError, match="package safety evidence binding"):
        SchemaRegistry().validate_provider_execution_request_against_safety_evidence(request_payload, safety_payload)


@pytest.mark.parametrize(
    "mutate",
    [
        None,
        lambda payload: payload.__setitem__("request_sha256", "d" * 64),
        lambda payload: payload.__setitem__("request_id", "request-other"),
        lambda payload: payload.__setitem__("idempotency_key_sha256", "d" * 64),
        lambda payload: payload.__setitem__("candidate", {**_candidate(), "content_sha256": "b" * 64}),
        lambda payload: payload.__setitem__("scenario_set_id", "scenario-set-other"),
        lambda payload: payload.__setitem__("case_id", "case-other"),
        lambda payload: payload.__setitem__("provider", {**_provider(), "model_id": "provider/model-other"}),
    ],
)
def test_result_must_bind_the_supplied_request(mutate: Callable[[dict[str, object]], None] | None) -> None:
    request_payload = _request()
    if mutate is None:
        _use_noncanonical_request(request_payload)
    request = ProviderExecutionRequest.model_validate(request_payload)
    result_payload = _bound_result(request)
    if mutate is None:
        _assert_valid_request_binding(request, request_payload, result_payload)
        _assert_blocked_request_requires_blocked_result()
        return
    ProviderExecutionResult.model_validate(result_payload)
    mutate(result_payload)
    _assert_invalid_request_binding(request, request_payload, result_payload)


def _use_noncanonical_request(payload: dict[str, object]) -> None:
    """Omit optional fields and offset the timestamp before canonically hashing a request."""
    payload.pop("blocker")
    payload.pop("evidence_refs")
    payload["prepared_at"] = "2026-08-29T15:00:00+01:00"


def _bound_result(request: ProviderExecutionRequest) -> dict[str, object]:
    """Reference the canonical digest of the supplied request."""
    payload = _result()
    payload["request_sha256"] = canonical_json_sha256(request.model_dump(mode="json"))
    return payload


def _assert_valid_request_binding(
    request: ProviderExecutionRequest, request_payload: dict[str, object], result_payload: dict[str, object]
) -> None:
    """Assert both binding entrances resolve the canonical request digest."""
    assert result_payload["request_sha256"] != canonical_json_sha256(request_payload)
    result = ProviderExecutionResult.model_validate(result_payload)
    assert result.validate_against_request(request) is result
    SchemaRegistry().validate_provider_execution_result_against_request(result_payload, request_payload)


def _assert_blocked_request_requires_blocked_result() -> None:
    """Reject a completed result that is otherwise bound to a blocked request."""
    request_payload = _request("blocked")
    request = ProviderExecutionRequest.model_validate(request_payload)
    result_payload = _bound_result(request)
    with pytest.raises(ValueError, match="blocked result"):
        ProviderExecutionResult.model_validate(result_payload).validate_against_request(request)
    with pytest.raises(ContractError, match="provider request binding"):
        SchemaRegistry().validate_provider_execution_result_against_request(result_payload, request_payload)


def _assert_invalid_request_binding(
    request: ProviderExecutionRequest, request_payload: dict[str, object], result_payload: dict[str, object]
) -> None:
    """Require model and registry agreement when result bindings are inconsistent."""
    result = ProviderExecutionResult.model_validate(result_payload)
    with pytest.raises(ValueError, match=r"request|bindings|idempotency"):
        result.validate_against_request(request)
    with pytest.raises(ContractError, match="provider request binding"):
        SchemaRegistry().validate_provider_execution_result_against_request(result_payload, request_payload)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({**_request(), "status": "blocked", "blocker": None}, "requires a blocker"),
        ({**_request(), "blocker": {"code": "blocked", "category": "policy", "evidence_refs": []}}, "cannot contain"),
        ({**_result(), "output_sha256": None}, "requires output evidence"),
        (
            {
                **_result("blocked"),
                "usage": {"unit_kind": "tokens", "input_units": 1, "output_units": 0, "total_units": 1},
            },
            "requires only a blocker",
        ),
    ],
)
def test_status_boundaries_fail_closed_in_model_and_draft(payload: dict[str, object], message: str) -> None:
    model = (
        ProviderExecutionRequest
        if payload["schema_version"] == "provider-execution-request/v1"
        else ProviderExecutionResult
    )
    schema_name = str(payload["schema_version"]).replace("/", ".")
    with pytest.raises(ValidationError, match=message):
        model.model_validate(payload)
    schema = SchemaRegistry().load(schema_name)
    assert list(Draft202012Validator(schema).iter_errors(payload))


def test_result_timestamps_and_usage_totals_fail_semantic_validation() -> None:
    payload = _result()
    payload["finished_at"] = "2026-08-29T13:59:00Z"
    usage = payload["usage"]
    assert isinstance(usage, dict)
    usage["total_units"] = 99

    with pytest.raises(ValidationError):
        ProviderExecutionResult.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("provider-execution-result.v1", payload)


@pytest.mark.parametrize("missing_field", ["replay_of_result_id", "replay_of_result_sha256"])
def test_replay_identity_and_digest_are_required_together_by_model_and_draft(missing_field: str) -> None:
    payload = _result()
    payload["replay_of_result_id"] = "result-prior"
    payload["replay_of_result_sha256"] = "9" * 64
    payload.pop(missing_field)

    with pytest.raises(ValidationError, match="supplied together"):
        ProviderExecutionResult.model_validate(payload)
    schema = SchemaRegistry().load("provider-execution-result.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


@pytest.mark.parametrize("mismatch", [None, "result_id", "result_digest"])
def test_replay_provenance_must_bind_the_supplied_prior_result(mismatch: str | None) -> None:
    prior_payload = _result()
    if mismatch is None:
        _use_noncanonical_result(prior_payload)
    prior = ProviderExecutionResult.model_validate(prior_payload)
    payload = _bound_replay(prior)
    if mismatch is None:
        _assert_valid_replay_binding(prior, prior_payload, payload)
        return
    if mismatch == "result_id":
        payload["replay_of_result_id"] = "result-other"
    else:
        payload["replay_of_result_sha256"] = "9" * 64
    _assert_invalid_replay_binding(prior, prior_payload, payload)


def _use_noncanonical_result(payload: dict[str, object]) -> None:
    """Omit nullable fields and offset timestamps before canonically hashing a result."""
    payload.pop("usage")
    payload.pop("replay_of_result_id")
    payload.pop("replay_of_result_sha256")
    payload["started_at"] = "2026-08-29T15:01:00+01:00"
    payload["finished_at"] = "2026-08-29T15:01:01+01:00"


def _bound_replay(prior: ProviderExecutionResult) -> dict[str, object]:
    """Bind a different result ID to a canonical replay digest."""
    payload = _result()
    payload["result_id"] = "result-current"
    payload["replay_of_result_id"] = prior.result_id
    payload["replay_of_result_sha256"] = canonical_json_sha256(prior.model_dump(mode="json"))
    return payload


def _assert_valid_replay_binding(
    prior: ProviderExecutionResult, prior_payload: dict[str, object], payload: dict[str, object]
) -> None:
    """Require both binding entrances to use canonical replay evidence."""
    result = ProviderExecutionResult.model_validate(payload)
    assert payload["replay_of_result_sha256"] != canonical_json_sha256(prior_payload)
    assert result.validate_against_replayed_result(prior) is result
    SchemaRegistry().validate_provider_execution_replay_against_prior_result(payload, prior_payload)


def _assert_invalid_replay_binding(
    prior: ProviderExecutionResult, prior_payload: dict[str, object], payload: dict[str, object]
) -> None:
    """Require rejection of incorrect prior result IDs and digests."""
    result = ProviderExecutionResult.model_validate(payload)
    with pytest.raises(ValueError, match=r"replay result (?:id|digest)"):
        result.validate_against_replayed_result(prior)
    with pytest.raises(ContractError, match="replay provenance binding"):
        SchemaRegistry().validate_provider_execution_replay_against_prior_result(payload, prior_payload)


@pytest.mark.parametrize("retained_null", ["replay_of_result_id", "replay_of_result_sha256"])
def test_explicit_null_replay_field_matches_omitted_counterpart(retained_null: str) -> None:
    payload = _result()
    omitted = {"replay_of_result_id", "replay_of_result_sha256"} - {retained_null}
    payload.pop(omitted.pop())

    assert ProviderExecutionResult.model_validate(payload).replay_of_result_id is None
    SchemaRegistry().validate("provider-execution-result.v1", payload)
    schema = SchemaRegistry().load("provider-execution-result.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload)) == []


def test_replay_cannot_reference_the_current_result() -> None:
    payload = _result()
    payload["replay_of_result_id"] = payload["result_id"]
    payload["replay_of_result_sha256"] = "9" * 64

    with pytest.raises(ValidationError, match="cannot replay itself"):
        ProviderExecutionResult.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("provider-execution-result.v1", payload)
