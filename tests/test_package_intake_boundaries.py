"""Exercise intake model, registry and inspection boundaries."""

from __future__ import annotations

import json
from collections import UserDict, deque
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_package_intake import FIXTURE_ROOT, _context

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import MAX_JSON_NESTING_DEPTH, SchemaRegistry
from skills_sdk.intake import intake_skill_package
from skills_sdk.models.intake import SkillPackageIntakeContext, SkillPackageIntakeReceipt
from skills_sdk.models.inventory import SourceProvenance
from skills_sdk.models.package import IntakeChecks, IntakeDecisionStatus
from skills_sdk.models.packaging import PackageManifestFile
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_present


@pytest.mark.parametrize("attack", ("order", "dependencies", "decision"))
def test_intake_rejects_unproved_serialized_metadata(attack: str) -> None:
    root = Path("pyproject.toml") if attack == "decision" else FIXTURE_ROOT
    payload = intake_skill_package(root, _context()).model_dump(mode="json")
    payload, message = _unproved_receipt_metadata(payload, attack)
    _assert_invalid_intake(payload, message)


def test_blocked_validation_identity_is_candidate_bound() -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context(), policy=SkillValidationPolicy(max_entrypoint_lines=1))
    payload = receipt.model_dump(mode="json")
    assert receipt.status == "blocked" and receipt.candidate is not None
    assert SkillPackageIntakeReceipt.model_validate(payload) == receipt
    SchemaRegistry().validate("skill-package-intake.v1", payload)
    payload["validation"]["identity"].update(package_id="different-package", name="different-package")
    with pytest.raises(ValidationError, match="validation identity must match"):
        SkillPackageIntakeReceipt.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake.v1", payload)


def test_blocked_intake_cannot_erase_resolved_candidate(tmp_path: Path) -> None:
    root = tmp_path / "missing"
    receipt = intake_skill_package(root, _context())
    assert receipt.status == "blocked" and receipt.candidate is not None and receipt.decision is not None
    payload = receipt.model_dump(mode="json")
    assert SkillPackageIntakeReceipt.model_validate(payload) == receipt
    SchemaRegistry().validate("skill-package-intake.v1", payload)
    payload["candidate"] = payload["validation"]["candidate"] = payload["decision"] = None
    with pytest.raises(ValidationError, match="must retain its resolved candidate"):
        SkillPackageIntakeReceipt.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake.v1", payload)
    _assert_invalid_revision(root)


def _malformed_evidence(kind: str) -> object:
    if kind == "cycle":
        mapping: dict[str, object] = {}
        mapping["loop"] = mapping
        return mapping
    if kind == "list_cycle":
        sequence: list[object] = []
        sequence.append(sequence)
        return sequence
    nested: object = "leaf"
    for _ in range(MAX_JSON_NESTING_DEPTH + 2):
        nested = {"child": nested}
    return nested


@pytest.mark.parametrize(
    "field", ["context", "candidate", "validation", "source", "decision", "normalized_package", "blocker"]
)
@pytest.mark.parametrize("kind", ["cycle", "list_cycle", "deep"])
@pytest.mark.parametrize("ingress", ["mapping", "instance"])
def test_intake_receipt_bounds_nested_evidence(field: str, kind: str, ingress: str) -> None:
    payload = intake_skill_package(FIXTURE_ROOT, _context()).model_dump(mode="python")
    payload[field] = _malformed_evidence(kind)
    message = "nesting depth" if kind == "deep" else "cyclic containers"
    with pytest.raises(ValidationError, match=message):
        SkillPackageIntakeReceipt.model_validate(
            payload if ingress == "mapping" else SkillPackageIntakeReceipt.model_construct(**payload)
        )
    with pytest.raises(ContractError) as error:
        SchemaRegistry().validate("skill-package-intake.v1", payload)
    assert error.value.code == "invalid_json_value"


@pytest.mark.parametrize("kind", ["cycle", "list_cycle", "deep"])
def test_intake_service_bounds_forged_typed_context(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _context()
    owner = context.owner.model_copy(update={"owner": _malformed_evidence(kind)})
    payload = {**context.model_dump(mode="python"), "owner": owner}
    message = "nesting depth" if kind == "deep" else "cyclic containers"
    with pytest.raises(ValidationError, match=message):
        SkillPackageIntakeContext.model_validate(payload)
    _forbid_inspection(monkeypatch, "malformed evidence")
    forged = context.model_copy(update={"owner": owner})
    with pytest.raises(ValidationError, match=message):
        SkillPackageIntakeContext.model_validate(forged)
    with pytest.raises(ValidationError, match=message):
        intake_skill_package(FIXTURE_ROOT, forged)


def test_intake_allows_shared_evidence_without_cycles() -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    payload = receipt.model_dump(mode="python")
    payload["normalized_package"]["source"] = payload["source"]
    assert SkillPackageIntakeReceipt.model_validate(payload) == receipt
    SchemaRegistry().validate("skill-package-intake.v1", payload)


@pytest.mark.parametrize("overflow", [False, True])
def test_intake_depth_boundary_matches_registry(overflow: bool) -> None:
    nested: object = "leaf"
    for _ in range(MAX_JSON_NESTING_DEPTH - 1 + int(overflow)):
        nested = {"child": nested}
    payload = intake_skill_package(FIXTURE_ROOT, _context()).model_dump(mode="python")
    payload["validation"] = nested
    with pytest.raises(ValidationError) as model_error:
        SkillPackageIntakeReceipt.model_validate(payload)
    assert ("nesting depth" in str(model_error.value)) is overflow
    with pytest.raises(ContractError) as registry_error:
        SchemaRegistry().validate("skill-package-intake.v1", payload)
    assert registry_error.value.code == ("invalid_json_value" if overflow else "contract_validation_failed")


@pytest.mark.parametrize("wrapper", ["typed", "mapping"])
@pytest.mark.parametrize("path", ["SKILL.md", "/example/private/evidence"])
def test_intake_revalidates_typed_validation_findings(wrapper: str, path: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    finding = SkillPackageFinding(code="synthetic_warning", severity=ValidationSeverity.WARNING, message="Synthetic")
    finding = finding.model_copy(update={"evidence_refs": (path,)})
    validation = receipt.validation.model_copy(update={"findings": (finding,)})
    selected = validation if wrapper == "typed" else UserDict({**dict(validation), "findings": (finding,)})
    payload = {**dict(receipt), "validation": selected}
    raw = {**receipt.model_dump(mode="json"), "validation": validation.model_dump(mode="json")}
    if path == "SKILL.md":
        assert SkillPackageIntakeReceipt.model_validate(payload).validation.findings == (finding,)
        SkillPackageIntakeReceipt.model_validate(raw)
        SchemaRegistry().validate("skill-package-intake.v1", raw)
    else:
        _assert_intake_boundaries_reject(payload, raw)


@pytest.mark.parametrize(
    "field", ["context", "candidate", "validation", "source", "decision", "normalized_package", "blocker"]
)
@pytest.mark.parametrize("ingress", ["mapping", "instance"])
def test_intake_revalidates_each_typed_receipt_field(field: str, ingress: str) -> None:
    policy = SkillValidationPolicy(max_entrypoint_lines=1) if field == "blocker" else None
    receipt = intake_skill_package(FIXTURE_ROOT, _context(), policy=policy)
    assert SkillPackageIntakeReceipt.model_validate(dict(receipt)) == receipt
    payload = _invalid_typed_receipt_field(receipt, field)
    selected = payload if ingress == "mapping" else SkillPackageIntakeReceipt.model_construct(**payload)
    raw = {
        key: value.model_dump(mode="json") if hasattr(value, "model_dump") else value for key, value in payload.items()
    }
    _assert_intake_boundaries_reject(selected, raw)


@pytest.mark.parametrize("container", ["deque", "iterator"])
@pytest.mark.parametrize("path", ["SKILL.md", "/example/private/evidence"])
def test_intake_rejects_noncanonical_evidence_sequences(container: str, path: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    finding = SkillPackageFinding(code="synthetic_warning", severity=ValidationSeverity.WARNING, message="Synthetic")
    finding = finding.model_copy(update={"evidence_refs": (path,)})
    findings = deque([finding]) if container == "deque" else iter([finding])
    payload = dict(receipt)
    payload["validation"] = {**dict(receipt.validation), "findings": findings}
    with pytest.raises(ValidationError, match="sequences must be lists or tuples"):
        SkillPackageIntakeReceipt.model_validate(payload)


@pytest.mark.parametrize("value", [1, 0, "yes", "false", None])
@pytest.mark.parametrize("field", ["identity", "provenance", "rights", "owner_unchanged"])
def test_intake_checks_reject_coercion(value: object, field: str, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _context()
    payload = context.model_dump(mode="json")
    payload["checks"][field] = value
    with pytest.raises(ValidationError, match="actual booleans"):
        SkillPackageIntakeContext.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake-context.v1", payload)
    _forbid_inspection(monkeypatch, "invalid checks")
    forged = context.model_copy(update={"checks": IntakeChecks.model_construct(**payload["checks"])})
    with pytest.raises(ValidationError, match="actual booleans"):
        intake_skill_package(FIXTURE_ROOT, forged)


@pytest.mark.parametrize("location", ["context", "decision"])
def test_serialized_intake_receipt_checks_reject_coercion(location: str) -> None:
    payload = intake_skill_package(FIXTURE_ROOT, _context()).model_dump(mode="json")
    payload[location]["checks"]["rights"] = "yes"
    with pytest.raises(ValidationError, match="actual booleans"):
        SkillPackageIntakeReceipt.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake.v1", payload)


@pytest.mark.parametrize("field", ["source_repository", "checks"])
def test_blocked_receipt_revalidates_forged_typed_context(field: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context(), policy=SkillValidationPolicy(max_entrypoint_lines=1))
    payload = receipt.model_dump(mode="python")
    values = {
        "source_repository": "https://example-user:FAKE_TOKEN@example.invalid/repo",
        "checks": {"identity": True, "provenance": True, "rights": "yes", "owner_unchanged": True},
    }
    payload["context"] = receipt.context.model_copy(update={field: values[field]})
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceipt.model_validate(payload)


@pytest.mark.parametrize("location", ["context", "decision"])
def test_intake_checks_reject_mapping_coercion(location: str) -> None:
    payload = intake_skill_package(FIXTURE_ROOT, _context()).model_dump(mode="python")
    payload[location]["checks"] = UserDict({**payload[location]["checks"], "rights": "yes"})
    payload[location] = UserDict(payload[location])
    with pytest.raises(ValidationError, match="actual booleans"):
        SkillPackageIntakeReceipt.model_validate(payload)
    if location == "context":
        with pytest.raises(ValidationError, match="actual booleans"):
            SkillPackageIntakeContext.model_validate(payload[location])


def test_prevalidated_shared_checks_preserve_their_current_values() -> None:
    checks = IntakeChecks.model_validate({"identity": 1, "provenance": "yes", "rights": True, "owner_unchanged": False})
    receipt = intake_skill_package(FIXTURE_ROOT, _context(checks=checks))
    assert receipt.context.checks == checks
    assert receipt.decision is not None
    assert receipt.decision.decision is IntakeDecisionStatus.NEEDS_OWNER_DECISION
    SchemaRegistry().validate("skill-package-intake.v1", receipt.model_dump(mode="json"))


@pytest.mark.parametrize(
    "locator",
    [
        "https://example-user:FAKE_TOKEN@example.invalid/repo",
        "/example/local/checkout",
        "C:\\example\\checkout",
        "../checkout",
        "owner/repo?token=FAKE_TOKEN",
        "owner/repo#fragment",
    ],
)
def test_intake_repository_rejects_sensitive_locators(locator: str, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _context()
    _assert_locator_rejected_at_boundaries(context, locator)
    _forbid_inspection(monkeypatch, "invalid locator")
    with pytest.raises(ValidationError, match="owner/repository slug"):
        intake_skill_package(FIXTURE_ROOT, context.model_copy(update={"source_repository": locator}))


@pytest.mark.parametrize("locator", ["jscraik/skills-sdk", "Example-Team/repo.name_2"])
def test_intake_repository_preserves_portable_slug(locator: str) -> None:
    payload = _context().model_dump(mode="json")
    payload["source_repository"] = locator
    receipt = intake_skill_package(FIXTURE_ROOT, SkillPackageIntakeContext.model_validate(payload))
    assert receipt.source is not None
    assert _fixture_instance(receipt.source.provenance, SourceProvenance).repository == locator
    SchemaRegistry().validate("skill-package-intake.v1", receipt.model_dump(mode="json"))


@pytest.mark.parametrize("boundary", ("model", "registry"))
@pytest.mark.parametrize("forgery", ("digest", "lifecycle"))
def test_intake_rejects_forged_content_and_lifecycle(boundary: str, forgery: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    payload, message = _changed_content_or_lifecycle(receipt.model_dump(mode="json"), forgery)
    if boundary == "model":
        with pytest.raises(ValidationError, match=message):
            SkillPackageIntakeReceipt.model_validate(payload)
    else:
        with pytest.raises(ContractError, match="contract_validation_failed") as error:
            SchemaRegistry().validate("skill-package-intake.v1", payload)
        assert message in str(error.value.details)


@pytest.mark.parametrize("construction", ["copy", "construct"])
@pytest.mark.parametrize("field", ["source_kind", "source_revision", "source_path"])
def test_forged_context_is_rejected_before_source_inspection(
    monkeypatch: pytest.MonkeyPatch,
    construction: str,
    field: str,
) -> None:
    value = {"source_kind": "archive", "source_revision": "invalid", "source_path": "../escape"}[field]
    context = _context()
    forged = (
        context.model_copy(update={field: value})
        if construction == "copy"
        else SkillPackageIntakeContext.model_construct(None, **{**context.__dict__, field: value})
    )
    _forbid_inspection(monkeypatch, "invalid context")
    with pytest.raises(ValidationError):
        intake_skill_package(FIXTURE_ROOT, forged)


def _unproved_receipt_metadata(payload: dict[str, Any], attack: str) -> tuple[dict[str, Any], str]:
    if attack == "order":
        return _unsorted_receipt_files(payload), "intake validation files must be sorted by path"
    if attack == "dependencies":
        payload["normalized_package"]["dependencies"] = ["unproved-package"]
        return payload, "normalized intake cannot assert dependency metadata"
    assert payload["candidate"] is not None
    payload["decision"] = None
    return payload, "resolved intake candidate requires a decision"


def _unsorted_receipt_files(payload: dict[str, Any]) -> dict[str, Any]:
    files = payload["validation"]["files"]
    files.append({**files[0], "path": "z-extra.md", "role": "asset"})
    files.reverse()
    digest = candidate_content_sha256(PackageManifestFile.model_validate(item) for item in files)
    return json.loads(json.dumps(payload).replace(payload["candidate"]["content_sha256"], digest))


def _assert_invalid_intake(payload: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        SkillPackageIntakeReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="contract_validation_failed") as error:
        SchemaRegistry().validate("skill-package-intake.v1", payload)
    assert message in str(error.value.details)


def _assert_invalid_revision(root: Path) -> None:
    unresolved = validate_skill_package(root, source_revision="invalid")
    assert unresolved.candidate is None
    SchemaRegistry().validate("skill-package-validation.v1", unresolved.model_dump(mode="json"))
    with pytest.raises(ValidationError):
        intake_skill_package(root, _context().model_copy(update={"source_revision": "invalid"}))


def _forbid_inspection(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    from skills_sdk.intake import normalization

    def unexpected_inspection(*args: object, **kwargs: object) -> None:
        pytest.fail(f"{reason} reached package inspection")

    monkeypatch.setattr(normalization, "validate_skill_package", unexpected_inspection)


def _assert_intake_boundaries_reject(payload: Any, raw: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceipt.model_validate(payload)
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceipt.model_validate(raw)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake.v1", raw)


def _invalid_typed_receipt_field(receipt: SkillPackageIntakeReceipt, field: str) -> dict[str, Any]:
    if field == "blocker":
        return _invalid_intake_blocker(receipt)
    payload = dict(receipt)
    payload[field] = payload[field].model_copy(update={"schema_version": "invalid"})
    if field == "candidate":
        payload["validation"] = receipt.validation.model_copy(update={"candidate": payload[field]})
        payload["decision"] = _fixture_present(receipt.decision).model_copy(update={"candidate": payload[field]})
    elif field == "source":
        normalized = _fixture_present(receipt.normalized_package)
        payload["normalized_package"] = normalized.model_copy(update={"source": payload[field]})
    return payload


def _invalid_intake_blocker(receipt: SkillPackageIntakeReceipt) -> dict[str, Any]:
    update = {"evidence_refs": ("/example/private/evidence",)}
    blocker = _fixture_present(receipt.blocker).model_copy(update=update)
    finding = receipt.validation.findings[0].model_copy(update=update)
    validation = receipt.validation.model_copy(update={"findings": (finding,)})
    return dict(receipt, blocker=blocker, validation=validation)


def _assert_locator_rejected_at_boundaries(context: SkillPackageIntakeContext, locator: str) -> None:
    payload = context.model_dump(mode="json")
    payload["source_repository"] = locator
    with pytest.raises(ValidationError, match="owner/repository slug"):
        SkillPackageIntakeContext.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake-context.v1", payload)
    receipt_payload = intake_skill_package(FIXTURE_ROOT, context).model_dump(mode="json")
    receipt_payload["context"]["source_repository"] = locator
    with pytest.raises(ValidationError, match="owner/repository slug"):
        SkillPackageIntakeReceipt.model_validate(receipt_payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake.v1", receipt_payload)


def _changed_content_or_lifecycle(payload: dict[str, Any], forgery: str) -> tuple[dict[str, Any], str]:
    if forgery == "digest":
        digest = payload["candidate"]["content_sha256"]
        raw = json.loads(json.dumps(payload).replace(digest, "f" * 64))
        return raw, "intake candidate digest must match validation files"
    payload["normalized_package"]["lifecycle"] = "admitted"
    return payload, "normalized intake requires the normalized package lifecycle"
