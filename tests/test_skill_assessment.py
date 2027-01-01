"""Preserve every attempt even when two legacy receipts share their key."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_skill_package_validation import REVISION, _write_skill

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import SkillPackageAssessment
from skills_sdk.packaging import assess_skill_package, require_assessed_build
from skills_sdk.validation import SkillValidationPolicy

STRICT = SkillValidationPolicy(required_files=("missing.md",))


def _build(root: Path, policy: SkillValidationPolicy | None = None) -> SkillPackageAssessment:
    return assess_skill_package(root, source_revision=REVISION, operation="build", policy=policy)


def test_policy_outcomes_and_retry_coexist(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    first, blocked, retry = _build(root), _build(root, STRICT), _build(root)
    assert first.receipt and blocked.receipt
    assert first.receipt.receipt_id == blocked.receipt.receipt_id
    assert first.validation.candidate == blocked.validation.candidate == retry.validation.candidate
    assert first.policy == retry.policy != blocked.policy
    assert first.attempt_id != retry.attempt_id
    history = {item.assessment_id: item for item in (first, blocked, retry)}
    assert len(history) == 3
    assert blocked.outstanding == ("validate", "build")
    assert blocked.completed_checks == ("validate",)
    for item in history.values():
        _round_trip(item)


def _round_trip(item: SkillPackageAssessment) -> None:
    raw = item.model_dump_json()
    SchemaRegistry().validate("skill-package-assessment.v1", json.loads(raw))
    assert SkillPackageAssessment.model_validate_json(raw) == item
    if item.receipt:
        SchemaRegistry().validate("package-receipt.v2", item.receipt.model_dump(mode="json"))


def test_pre_identification_blocker(tmp_path: Path) -> None:
    item = assess_skill_package(tmp_path, source_revision="unknown", operation="build")
    assert item.validation.candidate is None and item.receipt is not None
    assert item.outcome == "blocked" and item.validation.findings
    _round_trip(item)


def test_only_current_matching_build_can_supply_receipt(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    built = _build(root)
    validation = assess_skill_package(root, source_revision=REVISION, operation="validate")
    assert validation.receipt is None and validation.completed_checks == ("validate",)
    _round_trip(validation)
    assert _handoff(built, built) == built.receipt
    for invalid in (validation, _build(root, STRICT)):
        with pytest.raises(ValueError):
            _handoff(invalid, invalid)
    with pytest.raises(ValueError):
        _handoff(built, _build(root))
    with pytest.raises(ValueError):
        _handoff(built, built, STRICT)


def _handoff(
    item: SkillPackageAssessment, current: SkillPackageAssessment, policy: SkillValidationPolicy | None = None
) -> object:
    candidate = current.validation.candidate
    assert candidate
    return require_assessed_build(
        item, expected_id=current.assessment_id, candidate=candidate, policy=policy or SkillValidationPolicy()
    )


@pytest.mark.parametrize("key", ["required_checks", "completed_checks", "outstanding"])
def test_rehash_cannot_hide_missing_checks(tmp_path: Path, key: str) -> None:
    item = _build(_write_skill(tmp_path / "fixture-skill"))
    raw = item.model_dump(mode="json", exclude={"assessment_id"})
    raw[key] = ["validate"]
    raw["assessment_id"] = canonical_json_sha256(raw)
    with pytest.raises(ValidationError):
        SkillPackageAssessment.model_validate(raw)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-assessment.v1", raw)


def test_forged_nested_evidence_and_attempt_are_rechecked(tmp_path: Path) -> None:
    item = _build(_write_skill(tmp_path / "fixture-skill"))
    changed = item.validation.model_copy(update={"files": ()})
    with pytest.raises(ValidationError):
        _handoff(item.model_copy(update={"validation": changed}), item)
    with pytest.raises(ValidationError):
        _handoff(item.model_copy(update={"attempt_id": "0" * 32}), item)


@pytest.mark.parametrize("field", ["required_files", "allowed_frontmatter"])
def test_policy_type_cannot_alias_valid_input(tmp_path: Path, field: str) -> None:
    item = _build(_write_skill(tmp_path / "fixture-skill"))
    policy = SkillValidationPolicy()
    object.__setattr__(policy, field, list(getattr(policy, field)))
    with pytest.raises(ValueError):
        _handoff(item, item, policy)


@pytest.mark.parametrize("field", ["schema_version", "policy_id", "version", "sha256"])
def test_missing_identity_never_uses_defaults(tmp_path: Path, field: str) -> None:
    raw = _build(_write_skill(tmp_path / "fixture-skill")).model_dump(mode="json")
    parent = raw if field == "schema_version" else raw["policy"]
    del parent[field]
    with pytest.raises(ValidationError):
        SkillPackageAssessment.model_validate(raw)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-assessment.v1", raw)
