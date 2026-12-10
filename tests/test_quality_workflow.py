"""Intent and policy ingress for the additive candidate-bound quality journey."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_local_check_cli import REVISION, _fixture

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import quality_workflow as workflow
from skills_sdk.evaluation.content_review import ContentReviewInput
from skills_sdk.evaluation.quality_workflow import check_local_quality
from skills_sdk.models import (
    ContentReviewExecutionResult,
    ContentReviewResult,
    ScenarioCoverageResult,
    SkillPackageIntakeReceipt,
)
from skills_sdk.models.packaging import PackageManifestFile
from skills_sdk.models.quality_workflow import LocalCheckRequestV2, LocalCheckResultV2
from skills_sdk.models.safety import PackageSafetyReviewer
from skills_sdk.validation import validate_skill_package
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_mapping, _fixture_present


def _request(root: Path, intent: str = "create") -> dict[str, object]:
    """Bind a portable request to the synthetic package's actual captured bytes."""
    package, context = _fixture(root)
    candidate = validate_skill_package(package, source_revision=REVISION).candidate
    assert candidate is not None
    identity = candidate.model_dump(mode="json")
    return {
        "schema_version": "local-check-request/v2",
        "intent": intent,
        "candidate": identity,
        "intake": json.loads(context.read_text(encoding="utf-8")),
        "policy": {"required_files": ["references/evals.yaml"], "check_reference_content": True},
        "coverage_plan": _coverage_plan(identity),
        "content_review_mode": "supplied",
    }


def _coverage_plan(identity: dict[str, object]) -> dict[str, object]:
    return {
        "candidate": identity,
        "scenario_set_id": "active-ten",
        "claims": [{"id": "bounded-output", "statement": "Returns a bounded result."}],
        "mappings": [{"claim_id": "bounded-output", "case_ids": ["case-0"]}],
    }


@pytest.mark.parametrize("intent", ["create", "external-check"])
def test_request_preserves_explicit_intent_and_policy(tmp_path: Path, intent: str) -> None:
    """Verify create and external-check requests retain their selected intent and policy."""
    request = LocalCheckRequestV2.model_validate(_request(tmp_path, intent))
    assert request.intent == intent
    assert request.policy.required_files == ("references/evals.yaml",)
    assert request.policy.check_reference_content is True
    assert request.update_baseline is None


def test_update_requires_same_package_baseline_and_accepts_noop(tmp_path: Path) -> None:
    """Require a same-package baseline only for updates, allowing an unchanged candidate."""
    payload = _request(tmp_path, "update")
    with pytest.raises(ValidationError, match="update baseline"):
        LocalCheckRequestV2.model_validate(payload)
    candidate = dict(_fixture_mapping(payload["candidate"]))
    unchanged = LocalCheckRequestV2.model_validate({**payload, "update_baseline": candidate})
    assert unchanged.update_baseline == unchanged.candidate
    baseline = {**candidate, "source_revision": "2" * 40}
    request = LocalCheckRequestV2.model_validate({**payload, "update_baseline": baseline})
    assert _fixture_present(request.update_baseline).source_revision == "2" * 40
    with pytest.raises(ValidationError, match="same package"):
        LocalCheckRequestV2.model_validate({**payload, "update_baseline": {**baseline, "package_id": "other"}})
    with pytest.raises(ValidationError, match="only update"):
        LocalCheckRequestV2.model_validate({**payload, "intent": "create", "update_baseline": baseline})


@pytest.mark.parametrize("field", ["candidate", "coverage_plan", "intake"])
def test_request_rejects_cross_candidate_context(tmp_path: Path, field: str) -> None:
    """Reject candidate, intake, or coverage bindings with contradictory revisions."""
    payload = _request(tmp_path)
    changed = dict(_fixture_mapping(payload[field]))
    if field == "coverage_plan":
        changed["candidate"] = {**_fixture_mapping(changed["candidate"]), "source_revision": "2" * 40}
    else:
        changed["source_revision"] = "2" * 40
    with pytest.raises(ValidationError):
        LocalCheckRequestV2.model_validate({**payload, field: changed})


@pytest.mark.parametrize(
    "policy",
    [
        {"check_reference_content": 1},
        {"required_files": ["../escape"]},
        {"required_files": ["references/evals.yaml", "references/evals.yaml"]},
        {"max_entrypoint_lines": True},
        {"max_reference_depth": -1},
        {"unknown": True},
    ],
)
def test_request_rejects_malformed_policy(tmp_path: Path, policy: dict[str, object]) -> None:
    """Reject coercible flags, unsafe or duplicate paths, invalid limits, and unknown fields."""
    with pytest.raises(ValidationError):
        LocalCheckRequestV2.model_validate({**_request(tmp_path), "policy": policy})


def test_forged_typed_request_is_revalidated(tmp_path: Path) -> None:
    """Reject a copied update request whose required baseline bypassed initial validation."""
    request = LocalCheckRequestV2.model_validate(_request(tmp_path))
    forged = request.model_copy(update={"intent": "update"})
    with pytest.raises(ValidationError, match="update baseline"):
        LocalCheckRequestV2.model_validate(forged)


def test_registry_and_schema_reject_missing_update_baseline(tmp_path: Path) -> None:
    """Check model-backed registry and JSON Schema rejection, followed by valid recovery."""
    payload = _request(tmp_path)
    registry = SchemaRegistry()
    schema = Draft202012Validator(registry.load("local-check-request.v2"))
    registry.validate("local-check-request.v2", payload)
    assert schema.is_valid(payload)
    rejected = {**payload, "intent": "update"}
    assert not schema.is_valid(rejected)
    with pytest.raises(ContractError):
        registry.validate("local-check-request.v2", rejected)
    registry.validate("local-check-request.v2", payload)


def test_byte_text_and_streaming_policy_fail_before_consumption(tmp_path: Path) -> None:
    """Reject byte text and streaming file selectors without advancing the caller's generator."""
    payload = _request(tmp_path)
    with pytest.raises(ValidationError, match="JSON text"):
        LocalCheckRequestV2.model_validate({**payload, "intent": b"create"})
    consumed: list[str] = []

    def paths() -> object:
        """Record generator consumption before yielding a required-file selector."""
        consumed.append("called")
        yield "references/evals.yaml"

    with pytest.raises(ValidationError):
        LocalCheckRequestV2.model_validate({**payload, "policy": {"required_files": paths()}})
    assert consumed == []


def _assessment(package: Path) -> dict[str, object]:
    """Supply synthetic manual evidence, not an assertion of semantic accuracy."""
    validation = validate_skill_package(package, source_revision=REVISION)
    assert validation.candidate is not None
    ids = {item.path: f"file-{index}" for index, item in enumerate(validation.files)}
    return {
        "candidate": validation.candidate.model_dump(mode="json"),
        "reviewer": QualityFixtureReviewer.reviewer.model_dump(mode="json", exclude_unset=True),
        "evidence": [_file_review_evidence(item, ids[item.path]) for item in validation.files],
        "items": _file_review_items(ids),
    }


def _file_review_evidence(item: PackageManifestFile, identifier: str) -> dict[str, object]:
    return {"evidence_id": identifier, "kind": "manual_review", "ref": item.path, "sha256": item.sha256}


def _file_review_items(ids: dict[str, str]) -> list[dict[str, object]]:
    dimensions = [("description", "SKILL.md"), ("progressive_disclosure", "SKILL.md")]
    dimensions.extend(("reference", path) for path in ids if path.startswith("references/"))
    return [_file_review_item(dimension, path, ids[path]) for dimension, path in dimensions]


def _file_review_item(dimension: str, path: str, identifier: str) -> dict[str, object]:
    return {
        "dimension": dimension,
        "path": path,
        "status": "clear",
        "rationale": "Fixture review recorded.",
        "evidence_ids": [identifier],
    }


def _package_path(tmp_path: Path) -> Path:
    """Locate the synthetic package directory by its SKILL.md entrypoint."""
    return next(path.parent for path in tmp_path.glob("*/SKILL.md"))


@pytest.mark.parametrize("intent", ["create", "external-check", "update"])
def test_quality_workflow_runs_ordered_checks_and_final_captures(tmp_path: Path, intent: str) -> None:
    """Verify stage order, final candidate capture, and evidence limits for every intent."""
    payload = _request(tmp_path, intent)
    package = _package_path(tmp_path)
    baseline = None
    if intent == "update":
        payload["update_baseline"] = payload["candidate"]
        baseline = package
    result = asyncio.run(check_local_quality(package, payload, baseline_root=baseline, assessment=_assessment(package)))
    assert result.status == "local_checks_passed"
    assert [stage.name for stage in result.stages] == _stage_order(baseline is not None)
    _assert_nonexecuting_capture(result)


def _stage_order(has_baseline: bool) -> list[str]:
    return (["baseline"] if has_baseline else []) + [
        "intake",
        "validate",
        "scenario-coverage",
        "scorer-quality",
        "scorer-calibration",
        "content-review",
    ]


def _assert_nonexecuting_capture(result: LocalCheckResultV2) -> None:
    assert result.request is not None
    assert result.final_capture is not None
    assert result.final_capture.candidate == result.request.candidate
    assert result.evaluation_executed is False
    assert result.promotion_authorized is False
    assert _fixture_instance(result.stages[-1].receipt, ContentReviewResult).semantic_review_executed is False
    LocalCheckResultV2.model_validate_json(result.model_dump_json())


def test_quality_workflow_content_rejection_and_recovery(tmp_path: Path) -> None:
    """Recover from invalid content evidence while preserving the passing upstream receipts."""
    payload = _request(tmp_path)
    package = _package_path(tmp_path)
    rejected = asyncio.run(check_local_quality(package, payload, assessment={}))
    assert rejected.status == "blocked" and rejected.blocked_stage == "content-review"
    assert len(rejected.stages) == 6
    recovered = asyncio.run(check_local_quality(package, payload, assessment=_assessment(package)))
    assert recovered.status == "local_checks_passed"
    assert recovered.stages[:-1] == rejected.stages[:-1]


def test_quality_workflow_observes_required_baseline(tmp_path: Path) -> None:
    """Block missing or stale update baselines and accept a matching observed baseline."""
    payload = _request(tmp_path, "update")
    package = _package_path(tmp_path)
    payload["update_baseline"] = payload["candidate"]
    missing = asyncio.run(check_local_quality(package, payload))
    assert missing.blocked_stage == "baseline" and missing.stages == ()
    payload["update_baseline"] = {**_fixture_mapping(payload["candidate"]), "content_sha256": "0" * 64}
    stale = asyncio.run(check_local_quality(package, payload, baseline_root=package))
    assert stale.blocked_stage == "candidate_changed" and len(stale.stages) == 1
    payload["update_baseline"] = payload["candidate"]
    assert _run_supplied_quality(package, payload, baseline=package).status == "local_checks_passed"


def _run_supplied_quality(
    package: Path, request: dict[str, Any], *, baseline: Path | None = None
) -> LocalCheckResultV2:
    return asyncio.run(check_local_quality(package, request, baseline_root=baseline, assessment=_assessment(package)))


def test_quality_result_rejects_forged_stop_and_proof_flags(tmp_path: Path) -> None:
    """Reject a fabricated stopping stage and a numeric substitute for a false proof flag."""
    payload = _request(tmp_path)
    package = _package_path(tmp_path)
    result = asyncio.run(check_local_quality(package, payload, assessment={}))
    with pytest.raises(ValidationError, match="first incomplete"):
        LocalCheckResultV2.model_validate(result.model_copy(update={"blocked_stage": "intake"}))
    with pytest.raises(ValidationError, match="literal false"):
        LocalCheckResultV2.model_validate(result.model_copy(update={"evaluation_executed": 0}))


def test_quality_policy_and_owned_coverage_gaps_stop_before_content(tmp_path: Path) -> None:
    """Stop on required-file or coverage gaps and recover with complete valid inputs."""
    payload = _request(tmp_path)
    package = _package_path(tmp_path)
    selected = {**payload, "policy": {"required_files": ["agents/openai.yaml"]}}
    blocked = asyncio.run(check_local_quality(package, selected))
    assert blocked.blocked_stage == "intake" and len(blocked.stages) == 1
    intake = _fixture_instance(blocked.stages[0].receipt, SkillPackageIntakeReceipt)
    assert intake.validation.findings[0].code == "required_file_missing"
    plan = _uncovered_claim(_fixture_mapping(payload["coverage_plan"]))
    gaps = asyncio.run(check_local_quality(package, {**payload, "coverage_plan": plan}))
    assert gaps.blocked_stage == "scenario-coverage" and len(gaps.stages) == 3
    coverage = _fixture_instance(gaps.stages[-1].receipt, ScenarioCoverageResult)
    assert coverage.status == "pass" and coverage.coverage_complete is False
    assert _run_supplied_quality(package, payload).status == "local_checks_passed"


def _uncovered_claim(plan: dict[str, Any]) -> dict[str, object]:
    return {
        **plan,
        "gaps": [{"id": "missing-case", "reason": "Not yet covered.", "owner": "fixture"}],
        "mappings": [{"claim_id": "bounded-output", "gap_ids": ["missing-case"]}],
    }


def test_quality_final_capture_detects_post_review_source_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _request(tmp_path)
    package = _package_path(tmp_path)
    entrypoint = package / "SKILL.md"
    original = entrypoint.read_bytes()
    mutate = partial(entrypoint.write_bytes, original + b"\nChanged after review.\n")
    with monkeypatch.context() as patch:
        patch.setattr(workflow, "assess_content_review", _changing_review(mutate))
        changed = _run_supplied_quality(package, payload)
    _assert_candidate_capture_drift(changed)
    entrypoint.write_bytes(original)
    assert _run_supplied_quality(package, payload).status == "local_checks_passed"


def _assert_candidate_capture_drift(changed: LocalCheckResultV2) -> None:
    assert changed.blocked_stage == "final-capture"
    assert all(stage.passed() for stage in changed.stages)
    assert changed.request is not None
    assert changed.final_capture is not None
    assert changed.final_capture.candidate != changed.request.candidate


def _changing_review(mutate: Callable[[], object]) -> Callable[..., object]:
    original = workflow.assess_content_review

    def review(root: Path, *, source_revision: str, assessment: object) -> object:
        receipt = original(root, source_revision=source_revision, assessment=assessment)
        mutate()
        return receipt

    return review


class QualityFixtureReviewer:
    """Return fixture-only per-document evidence from an actually observed callback."""

    reviewer = PackageSafetyReviewer(adapter_id="fixture-review", adapter_version_or_digest="1", method="manual_review")

    def __init__(self, assessment: dict[str, object]) -> None:
        """Store the synthetic assessment returned by the review callback."""
        self.assessment = assessment

    async def review(self, inputs: ContentReviewInput) -> object:
        """Return fixture evidence after checking that the callback received its candidate."""
        assert self.assessment["candidate"] == inputs.candidate.model_dump(mode="json")
        return self.assessment


def test_quality_observed_lane_requires_and_records_callback(tmp_path: Path) -> None:
    """Require a trusted callback for observed review and reject simultaneous supplied evidence."""
    payload = {**_request(tmp_path), "content_review_mode": "observed"}
    package = _package_path(tmp_path)
    missing = asyncio.run(check_local_quality(package, payload))
    assert missing.blocked_stage == "content-review" and len(missing.stages) == 5
    adapter = QualityFixtureReviewer(_assessment(package))
    observed = asyncio.run(check_local_quality(package, payload, adapter=adapter))
    assert observed.status == "local_checks_passed", observed.model_dump_json()
    assert _fixture_instance(observed.stages[-1].receipt, ContentReviewExecutionResult).adapter_invoked is True
    assert observed.evaluation_executed is False
    contradicted = asyncio.run(check_local_quality(package, payload, adapter=adapter, assessment={}))
    assert contradicted.blocked_stage == "content-review" and len(contradicted.stages) == 5


def test_update_final_capture_detects_baseline_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload, package, baseline = _copied_update_baseline(tmp_path)
    entrypoint = baseline / "SKILL.md"
    changed_text = "---\nname: synthetic-skill\ndescription: Changed baseline.\n---\n"
    mutate = partial(entrypoint.write_text, changed_text)
    with monkeypatch.context() as patch:
        patch.setattr(workflow, "assess_content_review", _changing_review(mutate))
        changed = _run_supplied_quality(package, payload, baseline=baseline)
    assert changed.blocked_stage == "final-capture"
    assert changed.request is not None
    assert changed.final_capture is not None
    assert changed.final_capture.candidate == changed.request.candidate
    assert _fixture_present(changed.baseline_final_capture).candidate != changed.request.update_baseline
    entrypoint.write_bytes((package / "SKILL.md").read_bytes())
    assert _run_supplied_quality(package, payload, baseline=baseline).status == "local_checks_passed"


def _copied_update_baseline(tmp_path: Path) -> tuple[dict[str, object], Path, Path]:
    payload = _request(tmp_path, "update")
    package = _package_path(tmp_path)
    baseline = tmp_path / "baseline" / "synthetic-skill"
    shutil.copytree(package, baseline)
    payload["update_baseline"] = payload["candidate"]
    return payload, package, baseline
