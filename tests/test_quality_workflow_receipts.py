"""Revalidate candidate-bound quality receipts across model and schema ingress."""

from __future__ import annotations

import asyncio
import json
from collections import UserDict
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_quality_workflow import QualityFixtureReviewer, _assessment, _package_path, _request

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.quality_workflow import check_local_quality
from skills_sdk.models.content_review import ContentReviewResult
from skills_sdk.models.packaging import PackageManifestFile
from skills_sdk.models.quality_workflow import LocalCheckResultV2, LocalQualityStage


def test_standalone_stage_and_result_revalidate_forged_receipts(tmp_path: Path) -> None:
    result = _passing_quality(tmp_path)
    validate = result.stages[1]
    forged = validate.model_copy(update={"receipt": validate.receipt.model_copy(update={"status": "blocked"})})
    with pytest.raises(ValidationError):
        LocalQualityStage.model_validate(forged)
    with pytest.raises(ValidationError):
        LocalCheckResultV2.model_validate(result.model_copy(update={"stages": (result.stages[0], forged)}))
    with pytest.raises(ValidationError, match="unchanged final captures"):
        LocalCheckResultV2.model_validate(result.model_copy(update={"final_capture": None}))
    _verify_registry_receipt(result)


def _passing_quality(root: Path, intent: str = "create") -> LocalCheckResultV2:
    payload = _request(root, intent)
    package = _package_path(root)
    if intent == "update":
        payload["update_baseline"] = payload["candidate"]
    baseline = package if intent == "update" else None
    return asyncio.run(check_local_quality(package, payload, baseline_root=baseline, assessment=_assessment(package)))


def _verify_registry_receipt(result: LocalCheckResultV2) -> None:
    SchemaRegistry().validate("local-check.v2", result.model_dump(mode="json"))


def _reject_receipt(payload: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        LocalCheckResultV2.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("local-check.v2", payload)


def test_quality_review_subclass_rejected_before_serializer_and_recovers(tmp_path: Path) -> None:
    result = _passing_quality(tmp_path)
    calls: list[str] = []
    content = result.stages[-1]
    custom = _noncanonical_review_type(calls).model_construct(**dict(content.receipt))
    altered = content.model_copy(update={"receipt": custom})
    forged = result.model_copy(update={"stages": (*result.stages[:-1], altered)})
    with pytest.raises(ValidationError, match="canonical review"):
        LocalCheckResultV2.model_validate(UserDict(dict(forged)))
    assert calls == []
    assert LocalCheckResultV2.model_validate(result).status == "local_checks_passed"


def _noncanonical_review_type(calls: list[str]) -> type[ContentReviewResult]:
    class CustomReview(ContentReviewResult):
        def model_dump(self, **kwargs: Any) -> dict[str, object]:
            calls.append("called")
            raise RuntimeError("private diagnostic")

    return CustomReview


def test_update_rejects_reordered_baseline_identity_and_recovers(tmp_path: Path) -> None:
    result = _passing_quality(tmp_path, "update")
    changed = result.model_dump(mode="json")
    _reorder_baseline(changed)
    _reject_receipt(changed, "sorted")
    _verify_registry_receipt(result)


def _reorder_baseline(changed: dict[str, Any]) -> None:
    baseline = changed["stages"][0]["receipt"]
    baseline["files"].reverse()
    identity = dict(baseline["candidate"])
    identity["content_sha256"] = _manifest_digest(baseline["files"])
    changed["request"]["update_baseline"] = identity
    baseline["candidate"] = identity
    changed["baseline_final_capture"]["candidate"] = identity
    changed["baseline_final_capture"]["files"] = baseline["files"]


def _manifest_digest(raw: list[object]) -> str:
    return candidate_content_sha256(tuple(PackageManifestFile.model_validate(item) for item in raw))


@pytest.mark.parametrize(
    "policy",
    [
        {"required_files": ["missing.md"]},
        {"max_entrypoint_lines": 0},
        {"max_reference_depth": 0},
        {"check_reference_content": False},
    ],
)
def test_quality_result_binds_applied_policy_and_recovers(tmp_path: Path, policy: dict[str, object]) -> None:
    result = _passing_quality(tmp_path)
    changed = result.model_dump(mode="json")
    changed["request"]["policy"].update(policy)
    _reject_receipt(changed, "applied policy")
    _verify_registry_receipt(result)


@pytest.mark.parametrize("stop", ["candidate_changed", "final-capture", "content-review"])
def test_quality_blocker_code_matches_failure_and_recovers(tmp_path: Path, stop: str) -> None:
    valid = _receipt_with_stop(tmp_path, stop)
    LocalCheckResultV2.model_validate(valid)
    changed = json.loads(json.dumps(valid))
    changed["blocker"]["code"] = "contradictory_failure"
    _reject_receipt(changed, "blocker code")
    SchemaRegistry().validate("local-check.v2", valid)


def _receipt_with_stop(root: Path, stop: str) -> dict[str, Any]:
    payload = _request(root)
    package = _package_path(root)
    assessment = {} if stop == "content-review" else _assessment(package)
    result = asyncio.run(check_local_quality(package, payload, assessment=assessment))
    valid = result.model_dump(mode="json")
    if stop == "candidate_changed":
        _stage_candidate_changed(valid)
    elif stop == "final-capture":
        _changed_final_capture(valid)
    return valid


def _stage_candidate_changed(valid: dict[str, Any]) -> None:
    valid["stages"] = valid["stages"][:-1]
    valid["stages"][-1]["receipt"]["candidate"]["source_revision"] = "2" * 40
    valid.update(
        status="blocked",
        blocked_stage="candidate_changed",
        final_capture=None,
        blocker={"code": "quality_candidate_changed", "message": "Fixture."},
    )


def _changed_final_capture(valid: dict[str, Any]) -> None:
    capture = valid["final_capture"]
    capture["files"][0]["sha256"] = "1" * 64
    capture["candidate"]["content_sha256"] = _manifest_digest(capture["files"])
    valid.update(
        status="blocked",
        blocked_stage="final-capture",
        blocker={"code": "quality_final_capture_changed", "message": "Fixture."},
    )


@pytest.mark.parametrize("field", ["scorer_id", "scorer_version_or_digest", "threshold", "parameters"])
def test_quality_calibration_matches_declared_scorer_and_recovers(tmp_path: Path, field: str) -> None:
    result = _passing_quality(tmp_path)
    forged = result.model_dump(mode="json")
    _forge_calibration(forged, field)
    _reject_receipt(forged, "declared scorer")
    assert LocalCheckResultV2.model_validate(result).status == "local_checks_passed"


def _forge_calibration(forged: dict[str, Any], field: str) -> None:
    calibration = _stage_receipt(forged, "scorer-calibration")
    if field == "threshold":
        calibration["effective_policy"][field] = 0.6
    elif field == "parameters":
        declaration = _stage_receipt(forged, "scorer-quality")
        declaration["parameters"] = dict(calibration[field])
        LocalCheckResultV2.model_validate(forged)
        calibration[field]["model"] = "unrelated-judge"
    else:
        calibration[field] = "unrelated-scorer"


def _stage_receipt(payload: dict[str, Any], name: str) -> dict[str, Any]:
    return next(stage["receipt"] for stage in payload["stages"] if stage["name"] == name)


@pytest.mark.parametrize("mode", ["supplied", "observed"])
@pytest.mark.parametrize("defect", ["digest", "reference_coverage"])
def test_quality_review_matches_captured_files_and_recovers(tmp_path: Path, mode: str, defect: str) -> None:
    result = _completed_review(tmp_path, mode)
    forged = result.model_dump(mode="json")
    _forge_content_review(forged, mode, defect)
    _reject_receipt(forged, "captured manifest")
    assert LocalCheckResultV2.model_validate(result).status == "local_checks_passed"


def _completed_review(root: Path, mode: str) -> LocalCheckResultV2:
    payload = _request(root)
    package = _package_path(root)
    payload["content_review_mode"] = mode
    assessment = _assessment(package)
    if mode == "supplied":
        return asyncio.run(check_local_quality(package, payload, assessment=assessment))
    return asyncio.run(check_local_quality(package, payload, adapter=QualityFixtureReviewer(assessment)))


def _forge_content_review(forged: dict[str, Any], mode: str, defect: str) -> None:
    receipt = forged["stages"][-1]["receipt"]
    review = receipt if mode == "supplied" else receipt["review"]
    assessment = review["assessment"]
    if defect == "digest":
        assessment["evidence"][0]["sha256"] = "0" * 64
    else:
        _remove_reference_review(assessment)
    if mode == "observed":
        receipt["assessment_sha256"] = canonical_json_sha256(assessment)


def _remove_reference_review(assessment: dict[str, Any]) -> None:
    removed = next(item for item in assessment["items"] if item["dimension"] == "reference")
    assessment["items"].remove(removed)
    used = _reviewed_evidence_ids(assessment["items"])
    assessment["evidence"] = [item for item in assessment["evidence"] if item["evidence_id"] in used]


def _reviewed_evidence_ids(items: list[dict[str, Any]]) -> set[str]:
    return {key for item in items for key in item["evidence_ids"]}


@pytest.mark.parametrize("stage_name", ["scorer-calibration", "content-review"])
def test_changed_candidate_does_not_join_evidence_from_old_candidate(tmp_path: Path, stage_name: str) -> None:
    result = _passing_quality(tmp_path)
    changed = result.model_dump(mode="json")
    _stop_at_changed_candidate(changed, stage_name)
    blocked = LocalCheckResultV2.model_validate(changed)
    assert blocked.status == "blocked" and blocked.blocked_stage == "candidate_changed"
    SchemaRegistry().validate("local-check.v2", changed)
    assert LocalCheckResultV2.model_validate(result).status == "local_checks_passed"


def _stop_at_changed_candidate(changed: dict[str, Any], stage_name: str) -> None:
    _change_candidate_evidence(changed, stage_name)
    changed.update(
        status="blocked",
        blocked_stage="candidate_changed",
        blocker={"code": "quality_candidate_changed", "message": "Candidate changed between stages."},
        final_capture=None,
        baseline_final_capture=None,
    )


def _change_candidate_evidence(changed: dict[str, Any], stage_name: str) -> None:
    index = next(index for index, stage in enumerate(changed["stages"]) if stage["name"] == stage_name)
    changed["stages"] = changed["stages"][: index + 1]
    receipt = changed["stages"][-1]["receipt"]
    receipt["candidate"]["content_sha256"] = "1" * 64
    if stage_name == "scorer-calibration":
        receipt["scorer_id"] = "changed-scorer"
    else:
        receipt["assessment"]["candidate"] = dict(receipt["candidate"])
        receipt["assessment"]["evidence"][0]["sha256"] = "1" * 64


def test_quality_applied_policy_boundaries_and_recovery(tmp_path: Path) -> None:
    payload = _request(tmp_path)
    package = _package_path(tmp_path)
    result = asyncio.run(check_local_quality(package, payload, assessment=_assessment(package)))
    assert result.request is not None
    assert result.applied_policy == result.request.policy
    _assert_applied_policy_boundary(result)
    required = {**payload, "policy": {"required_files": ["missing.md"]}}
    rejected = asyncio.run(check_local_quality(package, required))
    assert rejected.request is not None
    assert rejected.blocked_stage == "intake" and rejected.applied_policy == rejected.request.policy
    _verify_registry_receipt(rejected)
    _verify_registry_receipt(result)


def _assert_applied_policy_boundary(result: LocalCheckResultV2) -> None:
    forged = result.model_copy(update={"applied_policy": None})
    with pytest.raises(ValidationError, match="applied policy"):
        LocalCheckResultV2.model_validate(forged)
    raw = forged.model_dump(mode="json")
    registry = SchemaRegistry()
    schema = Draft202012Validator(registry.load("local-check.v2"))
    assert schema.is_valid(raw)
    with pytest.raises(ContractError):
        registry.validate("local-check.v2", raw)
    raw["applied_policy"] = "not-a-policy"
    assert not schema.is_valid(raw)


@pytest.mark.parametrize("policy", [{"required_files": ["missing.md"]}, {"max_reference_depth": 0}])
def test_matching_policy_declarations_cannot_contradict_manifest(tmp_path: Path, policy: dict[str, object]) -> None:
    """Even matching policy declarations cannot justify contradictions visible in captured paths."""
    result = _passing_quality(tmp_path)
    changed = result.model_dump(mode="json")
    changed["request"]["policy"].update(policy)
    changed["applied_policy"].update(policy)
    _reject_receipt(changed, "applied policy")
    _verify_registry_receipt(result)
