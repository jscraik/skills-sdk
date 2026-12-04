from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.safety import PackageSafetyEvidenceReceipt
from tests.test_package_safety_evidence import _payload


@pytest.mark.parametrize("delimiter", ["=", "@", "%", "#", "$", ":", "/"])
def test_public_safety_fields_reject_credential_shapes_in_model_and_draft(delimiter: str) -> None:
    payload = _payload()
    evidence = payload["evidence"]
    assert isinstance(evidence, list)
    evidence[0]["ref"] = f"evidence/token{delimiter}sk-live-secret"

    with pytest.raises(ValidationError, match="credential-shaped"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


@pytest.mark.parametrize("credential_shape", ["ghp_secret", "hf_secret"])
def test_finding_evidence_ids_reject_credential_shapes_at_all_boundaries(credential_shape: str) -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["evidence_ids"] = [credential_shape]

    with pytest.raises(ValidationError, match="credential-shaped"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_finding_evidence_ids_reject_generator_input_before_coercion() -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["evidence_ids"] = (value for value in ("ghp_secret",))

    with pytest.raises(ValidationError, match="JSON-compatible containers"):
        PackageSafetyEvidenceReceipt.model_validate(payload)


@pytest.mark.parametrize("target", ["evidence_id", "finding_evidence_id"])
def test_safety_evidence_ids_reject_surrounding_whitespace_at_all_boundaries(target: str) -> None:
    payload = _payload("issue_found")
    evidence = payload["evidence"]
    findings = payload["findings"]
    assert isinstance(evidence, list)
    assert isinstance(findings, list)
    if target == "evidence_id":
        evidence[0]["evidence_id"] = " review-report "
    else:
        findings[0]["evidence_ids"] = [" review-report "]

    _assert_rejected_in_all_lanes(payload, model_match="already be normalized")


@pytest.mark.parametrize("accepted_id", ["ghp-safe", "hf-safe"])
def test_finding_evidence_ids_accept_noncredential_boundaries(accepted_id: str) -> None:
    payload = _payload("issue_found")
    evidence = payload["evidence"]
    findings = payload["findings"]
    assert isinstance(evidence, list)
    assert isinstance(findings, list)
    evidence[0]["evidence_id"] = accepted_id
    findings[0]["evidence_ids"] = [accepted_id]

    PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert not list(Draft202012Validator(schema).iter_errors(payload))
    SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize("credential_shape", ["AIzaSyntheticMarker", "hf_synthetic_marker"])
def test_reviewer_metadata_rejects_established_secret_prefixes_at_all_boundaries(
    credential_shape: str,
) -> None:
    payload = _payload()
    reviewer = payload["reviewer"]
    assert isinstance(reviewer, dict)
    reviewer["adapter_version_or_digest"] = credential_shape

    with pytest.raises(ValidationError, match="credential-shaped"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize(
    "unicode_near_match",
    [
        "\u017fecret=value",
        "ap\u0131_key=value",
        "api_\u212aey=value",
        "\u017fk-live-value",
        "pa\u017f\u017fword=value",
    ],
)
def test_credential_screening_uses_ascii_case_semantics_at_all_boundaries(
    unicode_near_match: str,
) -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["message"] = unicode_near_match

    PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert not list(Draft202012Validator(schema).iter_errors(payload))
    SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("adapter_version_or_digest", "/" + "Users/alice/tool"),
        ("adapter_version_or_digest", "C:" + "\\" + "Users\\alice\\tool"),
        ("message", "source at /" + "home/alice/private/skill.md"),
        ("message", "source at /" + "tmp/private.json"),
        ("message", "source at /" + "workspace/private.json"),
        ("message", "source at /" + "var/folders/cache/private.json"),
        ("message", "file:///" + "Users/alice/private/skill.md"),
        ("message", "source at /" + "etc/hosts"),
        ("message", "file:" + "/" * 3 + "opt/tool/config"),
        ("message", "source:" + "/mnt/ci/result.json"),
        ("message", "path:" + "/srv/private/report"),
        ("message", "source at /" + "users/alice/private/skill.md"),
        ("message", "source at /" + "HOME/alice/private/skill.md"),
        ("message", "password=hunter2"),
        ("message", "api_key: synthetic-value"),
    ],
)
def test_public_safety_fields_reject_machine_paths_and_generic_credentials(field: str, value: str) -> None:
    payload = _payload("issue_found")
    if field == "adapter_version_or_digest":
        reviewer = payload["reviewer"]
        assert isinstance(reviewer, dict)
        reviewer[field] = value
    else:
        findings = payload["findings"]
        assert isinstance(findings, list)
        findings[0][field] = value

    with pytest.raises(ValidationError):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


@pytest.mark.parametrize("target", ["evidence_ref", "blocker_evidence_ref"])
def test_embedded_machine_paths_fail_in_model_draft_and_registry(target: str) -> None:
    payload = _payload("issue_found" if target == "blocker_evidence_ref" else "reviewed_no_issue")
    evidence = payload["evidence"]
    assert isinstance(evidence, list)
    machine_path = "evidence/" + "Users/alice/private.json"
    evidence[0]["ref"] = machine_path
    if target == "blocker_evidence_ref":
        _set_blocker_field(payload, "evidence_refs", [machine_path])

    _assert_rejected_in_all_lanes(payload)


@pytest.mark.parametrize(
    "unsafe_text",
    [
        "source at C:" + "\\" + "workspace\\project\\result.json",
        "source at D:/build/agent/result.json",
        "source at C:relative" + "\\" + "result.json",
        "source at Z:folder/file.txt",
        "source at /" + "root/project/result.json",
        "AWS_" + "SE" + "CRET" + "_ACCESS_KEY=opaque-value",
        *("clientSecret=opaque-value", "accessToken: opaque-value"),
        "token\u00a0=opaque-value",
        "token\u0085=opaque-value",
    ],
)
def test_extended_machine_paths_and_unicode_credential_spacing_fail_at_all_boundaries(
    unsafe_text: str,
) -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["message"] = unsafe_text

    with pytest.raises(ValidationError, match="credential-shaped"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize(
    "unsafe_text",
    [
        "-----BEGIN " + "PRIVATE KEY----- synthetic",
        "source at " + "\\" * 2 + "server" + "\\" + "share" + "\\" + "private" + "\\" + "skill.md",
    ],
)
def test_public_safety_fields_reject_private_key_markers_and_unc_paths(unsafe_text: str) -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["message"] = unsafe_text

    with pytest.raises(ValidationError):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize(
    "unsafe_text",
    [
        "-----" + "BEGIN rsa PRIVATE KEY----- synthetic",
        "SSH_" + "PRIVATE_KEY=opaque-value",
        "private_key=opaque-value",
    ],
)
def test_public_safety_fields_reject_case_insensitive_private_key_values(unsafe_text: str) -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["message"] = unsafe_text

    with pytest.raises(ValidationError, match="credential-shaped"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_safety_receipt_rejects_cyclic_adapter_payloads() -> None:
    payload = _payload()
    evidence = payload["evidence"]
    assert isinstance(evidence, list)
    evidence.append(evidence)

    with pytest.raises(ValidationError, match="cyclic containers"):
        PackageSafetyEvidenceReceipt.model_validate(payload)


@pytest.mark.parametrize(
    "unsafe_text",
    [
        "source at " + "\\" + "server\\share\\private\\skill.md",
        "source at /etc/hosts",
        "source at file:///opt/tool/config",
    ],
)
def test_public_safety_fields_reject_rooted_host_paths_at_all_boundaries(unsafe_text: str) -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["message"] = unsafe_text

    with pytest.raises(ValidationError):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize("target", ["finding", "blocker"])
def test_safety_messages_reject_whitespace_only_at_all_boundaries(target: str) -> None:
    payload = _payload("issue_found")
    _set_finding_or_blocker_field(payload, target, "message", " \t ")
    _assert_rejected_in_all_lanes(payload)


def test_safety_observed_at_requires_datetime_format_at_all_boundaries() -> None:
    payload = _payload()
    payload["observed_at"] = "not-a-datetime"

    with pytest.raises(ValidationError):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


def test_safety_observed_at_rejects_non_string_inputs_at_all_boundaries() -> None:
    payload = _payload()
    payload["observed_at"] = 0

    with pytest.raises(ValidationError, match="observed_at must be an RFC3339 string"):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(payload))
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)


@pytest.mark.parametrize("target", ["finding", "blocker"])
def test_safety_codes_reject_surrounding_whitespace_at_all_boundaries(target: str) -> None:
    payload = _payload("issue_found")
    value = " unsafe_operation " if target == "finding" else " issue_found "
    _set_finding_or_blocker_field(payload, target, "code", value)
    _assert_rejected_in_all_lanes(payload, model_match="code must already be normalized")


@pytest.mark.parametrize("target", ["reviewer", "evidence", "finding", "blocker", "receipt_id"])
def test_public_safety_fields_reject_byte_strings_at_all_boundaries(target: str) -> None:
    payload = _payload("issue_found")
    _inject_byte_string(payload, target)
    _assert_rejected_in_all_lanes(
        payload, model_match="must not coerce byte strings", registry_match="invalid_json_value"
    )


def _inject_byte_string(payload: dict[str, object], target: str) -> None:
    """Place the synthetic value at the targeted public field."""
    value = b"password=synthetic-value"
    if target in {"finding", "blocker"}:
        _set_finding_or_blocker_field(payload, target, "message", value)
    elif target == "evidence":
        evidence = payload["evidence"]
        assert isinstance(evidence, list)
        evidence[0]["evidence_id"] = value
    elif target == "reviewer":
        reviewer = payload["reviewer"]
        assert isinstance(reviewer, dict)
        reviewer["adapter_version_or_digest"] = value
    else:
        payload["receipt_id"] = value


def test_public_safety_fields_accept_non_file_urls_at_all_boundaries() -> None:
    payload = _payload("issue_found")
    findings = payload["findings"]
    assert isinstance(findings, list)
    findings[0]["message"] = "Reference https://example.test/tmp/safety-guidance"

    PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert not list(Draft202012Validator(schema).iter_errors(payload))
    SchemaRegistry().validate("package-safety-evidence.v1", payload)


def _set_finding_or_blocker_field(payload: dict[str, object], target: str, field: str, value: object) -> None:
    """Apply a shared message or code mutation at the selected boundary."""
    if target == "finding":
        findings = payload["findings"]
        assert isinstance(findings, list)
        findings[0][field] = value
    else:
        _set_blocker_field(payload, field, value)


def _set_blocker_field(payload: dict[str, object], field: str, value: object) -> None:
    """Keep references to the primary blocker aligned after the mutation."""
    blocker = payload["blocker"]
    blockers = payload["blockers"]
    assert isinstance(blocker, dict)
    assert isinstance(blockers, list)
    blocker[field] = value
    blockers[0] = blocker


def _assert_rejected_in_all_lanes(
    payload: dict[str, object], *, model_match: str | None = None, registry_match: str = "contract_validation_failed"
) -> None:
    """Require model, Draft 2020-12 schema and registry to reject the fixture."""
    with pytest.raises(ValidationError, match=model_match):
        PackageSafetyEvidenceReceipt.model_validate(payload)
    schema = SchemaRegistry().load("package-safety-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))
    with pytest.raises(ContractError, match=registry_match):
        SchemaRegistry().validate("package-safety-evidence.v1", payload)
