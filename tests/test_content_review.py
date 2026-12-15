"""Supplied review evidence: accepted, rejected and corrected package inputs."""

from __future__ import annotations

import json
from collections import UserDict, deque
from collections.abc import Callable, Iterable
from copy import deepcopy
from pathlib import Path
from types import MappingProxyType
from typing import Any, ClassVar

import pytest
from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping, _fixture_text
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.content_review import (
    ContentReviewAssessment,
    ContentReviewExecutionResult,
    ContentReviewItem,
    ContentReviewResult,
)
from skills_sdk.models.safety import PackageSafetyReviewer
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation.content_review import assess_content_review
from skills_sdk.validation.skill_package import validate_skill_package

REVISION = "1" * 40

_DISPOSITIONS = (
    ("description", "SKILL.md"),
    ("progressive_disclosure", "SKILL.md"),
    ("reference", "references/guide.md"),
)

_PUBLIC_ITEM = {
    "dimension": "reference",
    "path": "references/guide.md",
    "status": "clear",
    "rationale": "client-keyboard package reviewed",
    "evidence_ids": ["entry"],
    "owner": None,
}


@pytest.mark.parametrize(
    "schema_key",
    [
        "content-review.v1",
        "content-review-assessment.v1",
        "content-review-execution.v1",
        "plugin-quality.v1",
        "plugin-quality.v2",
        "plugin-quality.v3",
        "local-check.v2",
        "local-check.v3",
        "local-check.v4",
    ],
)
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("rationale", "dbPassword=opaque-value"),
        ("rationale", "client_secret2 opaque-value"),
        ("owner", "source]/etc/company/config.json"),
        ("path", "references/source]/etc/company/config.json"),
        ("evidence_ids", ["ghp_private"]),
    ],
)
def test_content_review_public_fields_agree_in_nested_schemas(schema_key: str, field: str, value: object) -> None:
    schema = SchemaRegistry().load(schema_key)
    validator = Draft202012Validator({"$ref": "#/$defs/ContentReviewItem", "$defs": schema["$defs"]})
    valid = deepcopy(_PUBLIC_ITEM)
    ContentReviewItem.model_validate(valid)
    assert validator.is_valid(valid)
    invalid = {**valid, field: value}
    with pytest.raises(ValidationError):
        ContentReviewItem.model_validate(invalid)
    assert not validator.is_valid(invalid)


class NestedSerializerFailure(PackageSafetyReviewer):
    def model_dump(self, **kwargs: object) -> dict[str, object]:
        raise OSError("private nested serializer diagnostic")


@pytest.mark.parametrize("field", ["reviewer", "candidate", "evidence", "items"])
def test_nested_serializer_is_rejected_before_execution_and_recovers(tmp_path: Path, field: str) -> None:
    root, data = _fixture(tmp_path)
    malformed = _nested_serializer_assessment(data, field)
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate(malformed)
    rejected = _assess(root, malformed)
    assert rejected.findings[0].code == "invalid_content_review"
    assert "private nested serializer" not in rejected.model_dump_json()
    assert _assess(root, data).status == "pass"


@pytest.mark.parametrize("container", [UserDict, MappingProxyType])
@pytest.mark.parametrize(
    "section,field", [("candidate", "package_id"), ("reviewer", "adapter_id"), ("evidence", "ref")]
)
def test_mapping_byte_text_rejects_and_recovers(tmp_path: Path, container: Callable, section: str, field: str) -> None:
    root, data = _fixture(tmp_path)
    malformed = _wrap_assessment_member(data, container, section, field=field)
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate(malformed)
    rejected = _assess(root, malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    corrected = _wrap_assessment_member(data, container, section)
    assert _assess(root, corrected).status == "pass"


@pytest.mark.parametrize("model", [ContentReviewResult, ContentReviewExecutionResult])
@pytest.mark.parametrize("update", [{"code": "INVALID"}, {"evidence_refs": ("../escape",)}])
def test_forged_finding_rejects_and_recovers(model: type[ContentReviewResult], update: dict[str, object]) -> None:
    finding = SkillPackageFinding(
        code="fixture_blocked", severity=ValidationSeverity.BLOCKER, message="Blocked fixture"
    )
    payload = {"candidate": None, "status": "blocked", "findings": (finding.model_copy(update=update),)}
    with pytest.raises(ValidationError):
        model.model_validate(payload)
    assert model.model_validate({**payload, "findings": (finding,)}).status == "blocked"


def _fixture(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    root = _write_review_fixture(tmp_path)
    validation = validate_skill_package(root, source_revision=REVISION)
    assert validation.candidate is not None
    data: dict[str, object] = {
        "candidate": validation.candidate.model_dump(mode="json"),
        "reviewer": {"adapter_id": "fixture-review", "adapter_version_or_digest": "1", "method": "manual_review"},
        "evidence": [_file_evidence(item.path, item.sha256) for item in validation.files],
        "items": [_fixture_disposition(dimension, path) for dimension, path in _DISPOSITIONS],
    }
    return root, data


@pytest.mark.parametrize("field", ["rationale", "owner", "path"])
def test_byte_string_review_input_rejects_and_recovers(tmp_path: Path, field: str) -> None:
    root, data = _fixture(tmp_path)
    malformed = deepcopy(data)
    item = _fixture_mapping(_fixture_list(malformed["items"])[0])
    item[field] = _fixture_text(item.get(field) or "fixture-owner").encode()
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate(malformed)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("content-review-assessment.v1", malformed)
    rejected = assess_content_review(root, source_revision=REVISION, assessment=malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    assert assess_content_review(root, source_revision=REVISION, assessment=data).status == "pass"


@pytest.mark.parametrize(
    "section,field", [("candidate", "package_id"), ("reviewer", "adapter_id"), ("evidence", "ref")]
)
def test_nested_byte_text_rejects_before_coercion(tmp_path: Path, section: str, field: str) -> None:
    root, data = _fixture(tmp_path)
    malformed = deepcopy(data)
    target = _fixture_list(malformed[section])[0] if section == "evidence" else malformed[section]
    mapping = _fixture_mapping(target)
    mapping[field] = _fixture_text(mapping[field]).encode()
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate(malformed)
    assert assess_content_review(root, source_revision=REVISION, assessment=malformed).status == "blocked"
    assert assess_content_review(root, source_revision=REVISION, assessment=data).status == "pass"


def test_forged_typed_byte_text_is_not_laundered_by_service(tmp_path: Path) -> None:
    root, data = _fixture(tmp_path)
    assessment = ContentReviewAssessment.model_validate(data)
    forged_item = assessment.items[0].model_copy(update={"rationale": b"Fixture review recorded."})
    forged = assessment.model_copy(update={"items": (forged_item, *assessment.items[1:])})
    assert assess_content_review(root, source_revision=REVISION, assessment=forged).status == "blocked"
    assert assess_content_review(root, source_revision=REVISION, assessment=assessment).status == "pass"


def test_generator_evidence_rejects_forged_instances_and_recovers(tmp_path: Path) -> None:
    root, data = _fixture(tmp_path)
    assessment = ContentReviewAssessment.model_validate(data)
    forged = assessment.evidence[0].model_copy(update={"sha256": "invalid"})
    malformed = {**data, "evidence": (item for item in (forged, *assessment.evidence[1:]))}
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate(malformed)
    malformed["evidence"] = (item for item in (forged, *assessment.evidence[1:]))
    rejected = assess_content_review(root, source_revision=REVISION, assessment=malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    for evidence in (list(assessment.evidence), assessment.evidence):
        assert (
            assess_content_review(root, source_revision=REVISION, assessment={**data, "evidence": evidence}).status
            == "pass"
        )


@pytest.mark.parametrize("item_index", [0, 1, 2])
def test_completed_disposition_requires_its_own_source_evidence(tmp_path: Path, item_index: int) -> None:
    root, data = _fixture(tmp_path)
    malformed = deepcopy(data)
    _fixture_mapping(_fixture_list(malformed["items"])[item_index])["evidence_ids"] = [
        "guide" if item_index < 2 else "entry"
    ]
    if item_index == 2:
        malformed["evidence"] = _fixture_list(malformed["evidence"])[:1]
    _reject_unbound_assessment(malformed)
    rejected = _assess(root, malformed)
    assert rejected.status == "blocked"
    assert rejected.findings[0].code == "invalid_content_review"
    SchemaRegistry().validate("content-review-assessment.v1", data)
    assert _assess(root, data).status == "pass"


def test_forged_disposition_cannot_borrow_other_file_evidence(tmp_path: Path) -> None:
    root, data = _fixture(tmp_path)
    review = ContentReviewAssessment.model_validate(data)
    forged_reference = review.items[2].model_copy(update={"evidence_ids": ("entry",)})
    forged = review.model_copy(update={"items": (*review.items[:2], forged_reference), "evidence": review.evidence[:1]})
    rejected = assess_content_review(root, source_revision=REVISION, assessment=forged)
    assert rejected.status == "blocked"
    assert rejected.findings[0].code == "invalid_content_review"
    assert assess_content_review(root, source_revision=REVISION, assessment=review).status == "pass"


def test_review_missing_reference_then_corrected_input(tmp_path: Path) -> None:
    root, data = _fixture(tmp_path)
    review = ContentReviewAssessment.model_validate(data)
    missing = review.model_copy(update={"items": review.items[:2], "evidence": review.evidence[:1]})
    before = (root / "SKILL.md").read_bytes()
    rejected = assess_content_review(root, source_revision=REVISION, assessment=missing)
    assert rejected.status == "blocked"
    assert rejected.findings[0].code == "content_review_coverage_gap"
    accepted = assess_content_review(root, source_revision=REVISION, assessment=review)
    assert accepted.status == "pass"
    assert accepted.semantic_review_executed is False
    assert accepted.promotion_authorized is False
    SchemaRegistry().validate("content-review.v1", accepted.model_dump(mode="json"))
    SchemaRegistry().validate("content-review-assessment.v1", review.model_dump(mode="json"))
    assert (root / "SKILL.md").read_bytes() == before


@pytest.mark.parametrize("field,value", [("status", "finding"), ("status", "gap")])
def test_unresolved_review_blocks_until_disposition_is_corrected(tmp_path: Path, field: str, value: str) -> None:
    root, data = _fixture(tmp_path)
    review = ContentReviewAssessment.model_validate(data)
    item = review.items[0].model_copy(update={field: value, "owner": "fixture-owner"})
    changed = review.model_copy(update={"items": (item, *review.items[1:])})
    rejected = assess_content_review(root, source_revision=REVISION, assessment=changed)
    assert rejected.status == "blocked"
    assert any(finding.code == "content_review_unresolved" for finding in rejected.findings)
    assert assess_content_review(root, source_revision=REVISION, assessment=review).status == "pass"


def test_stale_candidate_and_wrong_evidence_digest_block(tmp_path: Path) -> None:
    root, data = _fixture(tmp_path)
    review = ContentReviewAssessment.model_validate(data)
    wrong = review.evidence[0].model_copy(update={"sha256": "0" * 64})
    result = assess_content_review(
        root, source_revision=REVISION, assessment=review.model_copy(update={"evidence": (wrong, *review.evidence[1:])})
    )
    assert result.findings[0].code == "content_review_evidence_mismatch"
    (root / "references/guide.md").write_text("# Changed guide\n")
    stale = assess_content_review(root, source_revision=REVISION, assessment=review)
    assert any(item.code == "content_review_candidate_mismatch" for item in stale.findings)


@pytest.mark.parametrize("assessment", [None, {}, {"unexpected": True}])
def test_malformed_review_is_a_typed_blocker(tmp_path: Path, assessment: object) -> None:
    root, _data = _fixture(tmp_path)
    result = assess_content_review(root, source_revision=REVISION, assessment=assessment)
    assert result.status == "blocked"
    assert result.findings[0].code == "invalid_content_review"


@pytest.mark.parametrize(
    ("field", "value"),
    [("path", "../private"), ("status", "approved"), ("evidence_ids", ("unknown",)), ("rationale", "")],
)
def test_forged_nested_review_blocks_then_recovers(tmp_path: Path, field: str, value: object) -> None:
    root, data = _fixture(tmp_path)
    review = ContentReviewAssessment.model_validate(data)
    forged_item = review.items[0].model_copy(update={field: value})
    forged = review.model_copy(update={"items": (forged_item, *review.items[1:])})
    rejected = assess_content_review(root, source_revision=REVISION, assessment=forged)
    assert rejected.status == "blocked"
    assert rejected.findings[0].code == "invalid_content_review"
    assert assess_content_review(root, source_revision=REVISION, assessment=review).status == "pass"


@pytest.mark.parametrize(
    ("field", "update"),
    [
        ("reviewer", {"method": "invalid"}),
        ("reviewer", {"adapter_id": "api_key=private"}),
        ("evidence", {"sha256": "invalid"}),
        ("evidence", {"ref": "../escape"}),
    ],
)
def test_nested_forged_models_reject_and_recover(tmp_path: Path, field: str, update: dict[str, str]) -> None:
    root, data = _fixture(tmp_path)
    original = ContentReviewAssessment.model_validate(data)
    malformed = dict(data)
    if field == "reviewer":
        malformed[field] = original.reviewer.model_copy(update=update)
    else:
        malformed[field] = (original.evidence[0].model_copy(update=update), *original.evidence[1:])
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate(malformed)
    rejected = assess_content_review(root, source_revision=REVISION, assessment=malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    assert assess_content_review(root, source_revision=REVISION, assessment=original).status == "pass"


@pytest.mark.parametrize("container", [iter, deque, set, frozenset])
def test_evidence_rejects_other_iterables_before_consuming_them(
    tmp_path: Path, container: Callable[[Iterable[object]], Iterable[object]]
) -> None:
    _root, data = _fixture(tmp_path)
    original = ContentReviewAssessment.model_validate(data)
    evidence = container(original.evidence)
    with pytest.raises(ValidationError, match="review evidence must be a list or tuple"):
        ContentReviewAssessment.model_validate({**data, "evidence": evidence})
    assert set(evidence) == set(original.evidence)


@pytest.mark.parametrize("container", [list, tuple])
def test_evidence_sequences_preserve_conversion_and_revalidation(
    tmp_path: Path, container: Callable[[Iterable[object]], Iterable[object]]
) -> None:
    _root, data = _fixture(tmp_path)
    original = ContentReviewAssessment.model_validate(data)
    for evidence in (_fixture_list(data["evidence"]), original.evidence):
        assert ContentReviewAssessment.model_validate({**data, "evidence": container(evidence)}) == original
    for digest in ("invalid", 123):
        forged = original.evidence[0].model_copy(update={"sha256": digest})
        with pytest.raises(ValidationError):
            ContentReviewAssessment.model_validate({**data, "evidence": container((forged, *original.evidence[1:]))})


def test_streaming_items_are_rejected_without_consumption(tmp_path: Path) -> None:
    root, data = _fixture(tmp_path)
    items = iter(_fixture_list(data["items"]))
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate({**data, "items": items})
    assert list(items) == data["items"]
    items = iter(_fixture_list(data["items"]))
    rejected = assess_content_review(root, source_revision=REVISION, assessment={**data, "items": items})
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    assert list(items) == data["items"]
    assert assess_content_review(root, source_revision=REVISION, assessment=data).status == "pass"


class FailingAssessmentSerializer(ContentReviewAssessment):
    dump_error: ClassVar[type[Exception]] = RuntimeError
    dump_calls: ClassVar[int] = 0

    def model_dump(self, **kwargs: object) -> dict[str, object]:
        type(self).dump_calls += 1
        raise self.dump_error("private serializer diagnostic")


class OrdinarySerializerError(Exception):
    """Caller-defined failure outside built-in exception families."""


@pytest.mark.parametrize("error", [RuntimeError, KeyError, OSError, OrdinarySerializerError])
def test_typed_serializer_failure_is_redacted_and_recovers(tmp_path: Path, error: type[Exception]) -> None:
    root, data = _fixture(tmp_path)
    FailingAssessmentSerializer.dump_error = error
    malformed = FailingAssessmentSerializer.model_validate(data)
    rejected = assess_content_review(root, source_revision=REVISION, assessment=malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    assert "private serializer" not in rejected.model_dump_json()
    assert FailingAssessmentSerializer.dump_calls == 0
    assert (
        assess_content_review(
            root, source_revision=REVISION, assessment=ContentReviewAssessment.model_validate(data)
        ).status
        == "pass"
    )
    assert assess_content_review(root, source_revision=REVISION, assessment=data).status == "pass"


def _nested_serializer_assessment(data: dict[str, Any], field: str) -> dict[str, Any]:
    canonical = ContentReviewAssessment.model_validate(data)
    typed = getattr(canonical, field)
    sequence = field in {"evidence", "items"}
    if sequence:
        typed = typed[0]
    subclass = type("CustomNestedSerializer", (type(typed),), {"model_dump": NestedSerializerFailure.model_dump})
    assert issubclass(subclass, BaseModel)
    forged = subclass.model_validate(typed.model_dump(mode="python"))
    malformed = deepcopy(data)
    if sequence:
        malformed[field][0] = forged
    else:
        malformed[field] = forged
    return malformed


def _wrap_assessment_member(
    data: dict[str, Any], container: Callable, section: str, *, field: str | None = None
) -> dict[str, Any]:
    payload = deepcopy(data)
    values = payload[section][0] if section == "evidence" else payload[section]
    wrapped = container({**values, field: values[field].encode()} if field is not None else values)
    if section == "evidence":
        payload[section][0] = wrapped
    else:
        payload[section] = wrapped
    return payload


def _write_review_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "review-fixture"
    root.mkdir()
    (root / "SKILL.md").write_text("---\nname: review-fixture\ndescription: Review supplied examples.\n---\n# Review\n")
    (root / "references").mkdir()
    (root / "references/guide.md").write_text("# Supplied example review\nUse the supplied fixture only.\n")
    return root


def _file_evidence(path: str, digest: str) -> dict[str, str]:
    return {
        "evidence_id": "entry" if path == "SKILL.md" else "guide",
        "kind": "manual_review",
        "ref": path,
        "sha256": digest,
    }


def _fixture_disposition(dimension: str, path: str) -> dict[str, Any]:
    return {
        "dimension": dimension,
        "path": path,
        "status": "clear",
        "rationale": "Fixture review recorded.",
        "evidence_ids": ["entry" if path == "SKILL.md" else "guide"],
    }


def _assess(root: Path, data: object) -> ContentReviewResult:
    return assess_content_review(root, source_revision=REVISION, assessment=data)


def _reject_unbound_assessment(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate(payload)
    with pytest.raises(ValidationError):
        ContentReviewAssessment.model_validate_json(json.dumps(payload))
    with pytest.raises(ContractError):
        SchemaRegistry().validate("content-review-assessment.v1", payload)
