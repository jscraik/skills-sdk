"""Revalidate typed intake, explicit owner metadata, and public wire contracts."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.intake import intake_skill_package
from skills_sdk.models.intake import SkillPackageIntakeContext, SkillPackageIntakeReceipt, build_intake_decision
from skills_sdk.models.package import (
    IntakeChecks,
    IntakeDecision,
    IntakeDecisionStatus,
    PackageCandidateIdentity,
    PackageOwner,
)
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_present
from tests.test_package_intake import FIXTURE_ROOT, _context


def test_top_level_typed_intake_instances_are_revalidated() -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    assert SkillPackageIntakeReceipt.model_validate(receipt) == receipt
    assert SkillPackageIntakeContext.model_validate(receipt.context) == receipt.context
    forged = _intake_with_forged_repository(receipt)
    with pytest.raises(ValidationError, match="owner/repository slug"):
        SkillPackageIntakeReceipt.model_validate(forged)
    with pytest.raises(ValidationError, match="owner/repository slug"):
        SkillPackageIntakeContext.model_validate(forged.context)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-intake.v1", forged.model_dump(mode="json"))
    with pytest.raises(ValidationError, match="owner/repository slug"):
        intake_skill_package(FIXTURE_ROOT, forged.context)


def _intake_with_forged_repository(receipt: SkillPackageIntakeReceipt) -> SkillPackageIntakeReceipt:
    context = _fixture_instance(receipt.context, SkillPackageIntakeContext).model_copy(
        update={"source_repository": "https://example-user:FAKE_TOKEN@example.invalid/repo"}
    )
    assert receipt.source is not None
    provenance = receipt.source.provenance.model_copy(update={"repository": context.source_repository})
    assert receipt.source is not None
    source = receipt.source.model_copy(update={"provenance": provenance})
    assert receipt.normalized_package is not None
    normalized = receipt.normalized_package.model_copy(update={"source": source})
    return receipt.model_copy(update={"context": context, "source": source, "normalized_package": normalized})


@pytest.mark.parametrize("field", ["mutation_performed", "network_used", "execution_performed"])
def test_top_level_typed_receipt_revalidates_evidence_flags(field: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceipt.model_validate(receipt.model_copy(update={field: True}))


@pytest.mark.parametrize("family", ["context", "receipt"])
@pytest.mark.parametrize(
    "locator", ["https://user:FAKE_TOKEN@example.invalid/repo", "/example/checkout", "owner/repo\n"]
)
def test_direct_intake_schemas_reject_sensitive_locators(family: str, locator: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    payload = (receipt.context if family == "context" else receipt).model_dump(mode="json")
    context = payload if family == "context" else payload["context"]
    context["source_repository"] = locator
    schema = "skill-package-intake-context.v1" if family == "context" else "skill-package-intake.v1"
    validator = Draft202012Validator(SchemaRegistry().load(schema))
    assert not validator.is_valid(payload)
    context["source_repository"] = "Example-Team/repo.name_2"
    assert validator.is_valid(payload)


@pytest.mark.parametrize("field", ["identity", "provenance", "rights", "owner_unchanged"])
@pytest.mark.parametrize("value", ["yes", 1, None])
@pytest.mark.parametrize("construction", ["copy", "construct"])
def test_decision_helper_revalidates_typed_checks(field: str, value: object, construction: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    original = receipt.context.checks
    checks = (
        original.model_copy(update={field: value})
        if construction == "copy"
        else IntakeChecks.model_construct(None, **{**dict(original), field: value})
    )
    with pytest.raises(ValidationError):
        build_intake_decision(_fixture_present(receipt.candidate), checks)


@pytest.mark.parametrize("field", ["package_id", "source_revision", "content_sha256"])
@pytest.mark.parametrize("construction", ["copy", "construct"])
def test_decision_helper_revalidates_typed_candidate(field: str, construction: str) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    original = _fixture_present(receipt.candidate)
    candidate = (
        original.model_copy(update={field: "INVALID"})
        if construction == "copy"
        else PackageCandidateIdentity.model_construct(None, **{**dict(original), field: "INVALID"})
    )
    with pytest.raises(ValidationError):
        build_intake_decision(candidate, receipt.context.checks)


@pytest.mark.parametrize("owner_unchanged", [True, False])
def test_decision_helper_preserves_valid_typed_neighbors(owner_unchanged: bool) -> None:
    receipt = intake_skill_package(FIXTURE_ROOT, _context())
    checks = receipt.context.checks.model_copy(update={"owner_unchanged": owner_unchanged})
    decision = build_intake_decision(_fixture_present(receipt.candidate), checks)
    assert decision.decision is (
        IntakeDecisionStatus.ADMIT if owner_unchanged else IntakeDecisionStatus.NEEDS_OWNER_DECISION
    )
    assert IntakeDecision.model_validate(decision.model_dump(mode="json")) == decision


@pytest.mark.parametrize(
    "locator",
    [
        "owner/repo\n",
        " owner/repo",
        "owner/repo ",
        "owner/repo\t",
        "\towner/repo",
        "owner/repo\r",
        b"owner/repo",
        1,
        None,
    ],
)
def test_repository_raw_values_are_not_normalized(locator: object) -> None:
    context = _context()
    payload = context.model_dump(mode="json")
    payload["source_repository"] = locator
    with pytest.raises(ValidationError):
        SkillPackageIntakeContext.model_validate(payload)
    with pytest.raises(ValidationError):
        intake_skill_package(FIXTURE_ROOT, context.model_copy(update={"source_repository": locator}))


def _replace(owner: dict[str, Any], field: str, value: object) -> None:
    if field == "license":
        owner["rights"]["license"] = value
    else:
        owner[field] = value


@pytest.mark.parametrize("field", ["owner", "maintainer", "license"])
@pytest.mark.parametrize(
    "value",
    [
        "/fixture/private",
        "token=FIXTURE_NOT_REAL",
        "sk-fixture-not-real",
        "Team (/fixture/example)",
        r"C:\Fixture\private",
        r"\\server\private",
        "~/private",
        "$HOME/private",
        "${HOME}/private",
        "%USERPROFILE%/private",
        "file:///example/private",
        "https://user:FIXTURE_NOT_REAL@example.invalid/license",
        "api_key : FIXTURE_NOT_REAL",
        "Bearer FIXTURE_NOT_REAL",
        "prefix ghp_fixture_not_real",
        "AIza" + "0" * 35,
        "AKIA" + "0" * 16,
    ],
)
def test_sensitive_owner_metadata_rejected_by_every_intake_boundary(field: str, value: str) -> None:
    context = _context()
    raw = context.model_dump(mode="json")
    _replace(raw["owner"], field, value)
    legacy_owner = PackageOwner.model_validate(raw["owner"])
    forged = context.model_copy(update={"owner": legacy_owner})
    _assert_owner_context_rejected(raw, forged)
    _assert_owner_receipt_rejected(intake_skill_package(FIXTURE_ROOT, context), forged, raw["owner"])


def _assert_owner_context_rejected(raw: dict[str, Any], forged: SkillPackageIntakeContext) -> None:
    with pytest.raises(ValidationError):
        SkillPackageIntakeContext.model_validate(raw)
    with pytest.raises(ValidationError):
        SkillPackageIntakeContext.model_validate(forged)
    with pytest.raises(ValidationError):
        intake_skill_package(FIXTURE_ROOT, forged)
    _assert_owner_schema_rejection("skill-package-intake-context.v1", raw)


def _assert_owner_receipt_rejected(
    receipt: SkillPackageIntakeReceipt, context: SkillPackageIntakeContext, owner: dict[str, Any]
) -> None:
    payload = receipt.model_dump(mode="json")
    payload["context"]["owner"] = deepcopy(owner)
    payload["normalized_package"]["owner"] = deepcopy(owner)
    assert receipt.normalized_package is not None
    normalized = receipt.normalized_package.model_copy(update={"owner": context.owner})
    forged = receipt.model_copy(update={"context": context, "normalized_package": normalized})
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceipt.model_validate(payload)
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceipt.model_validate(forged)
    _assert_owner_schema_rejection("skill-package-intake.v1", payload)


def _assert_owner_schema_rejection(family: str, payload: dict[str, Any]) -> None:
    assert not Draft202012Validator(SchemaRegistry().load(family)).is_valid(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate(family, payload)


@pytest.mark.parametrize("field", ["owner", "maintainer", "license"])
@pytest.mark.parametrize(
    "value",
    [
        "Example Team",
        "Alice/Bob",
        "Aiza Khan",
        "Aizah Khan",
        "Akia Smith",
        "Akian Team",
        "Bearer",
        "MIT OR Apache-2.0",
        "LicenseRef-company-policy",
        "https://example.invalid/license",
    ],
)
def test_public_owner_metadata_neighbors_remain_valid(field: str, value: str) -> None:
    payload = _context().model_dump(mode="json")
    _replace(payload["owner"], field, value)
    context = SkillPackageIntakeContext.model_validate(payload)
    receipt = intake_skill_package(FIXTURE_ROOT, context)
    assert receipt.status == "normalized"
    assert receipt.normalized_package is not None
    actual = receipt.normalized_package.owner.model_dump(mode="json")
    assert (actual["rights"]["license"] if field == "license" else actual[field]) == value
    for name, model in [("skill-package-intake-context.v1", context), ("skill-package-intake.v1", receipt)]:
        wire = model.model_dump(mode="json")
        Draft202012Validator(SchemaRegistry().load(name)).validate(wire)
        SchemaRegistry().validate(name, wire)


@pytest.mark.parametrize("field", ["owner", "maintainer", "license"])
def test_serialized_normalized_owner_sibling_is_screened(field: str) -> None:
    payload = intake_skill_package(FIXTURE_ROOT, _context()).model_dump(mode="json")
    _replace(payload["normalized_package"]["owner"], field, "/fixture/private")
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceipt.model_validate(payload)
    assert not Draft202012Validator(SchemaRegistry().load("skill-package-intake.v1")).is_valid(payload)


@pytest.mark.parametrize("contradiction", ["admit_check", "admit_blocker", "block_empty", "package_type"])
def test_direct_intake_schema_rejects_contradictions(contradiction: str) -> None:
    payload = intake_skill_package(FIXTURE_ROOT, _context()).model_dump(mode="json")
    validator = Draft202012Validator(SchemaRegistry().load("skill-package-intake.v1"))
    validator.validate(payload)
    invalid = deepcopy(payload)
    if contradiction == "admit_check":
        invalid["decision"]["checks"]["rights"] = False
    elif contradiction == "admit_blocker":
        invalid["decision"]["blocker_codes"] = ["rights_unconfirmed"]
    elif contradiction == "block_empty":
        invalid["decision"]["decision"] = "block"
    else:
        invalid["normalized_package"]["package_type"] = "plugin"
    assert not validator.is_valid(invalid)
