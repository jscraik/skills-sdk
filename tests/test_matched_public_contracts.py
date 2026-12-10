"""Public exports and packaged structural/semantic matched-contract boundaries."""

from __future__ import annotations

import asyncio
from copy import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from matched_execution_fixtures import MatchedProvider
from pydantic import ValidationError
from test_matched_calibration import DimensionJudge
from test_matched_execution import _matched
from test_matched_feedback import _failure
from test_matched_handoff import _OWNER, _failed_cloud_execution, _journey

from skills_sdk import evaluation, models
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, MatchedTrialAdapters, MatchedVariantExecution
from skills_sdk.evaluation.matched_execution import execute_matched_lane
from skills_sdk.evaluation.matched_feedback import execute_matched_regression
from skills_sdk.evaluation.matched_handoff import prepare_matched_cloud_handoff
from skills_sdk.models import matched_execution
from skills_sdk.models.matched_feedback import MatchedRegressionReceipt, _failed_case_ids
from skills_sdk.models.matched_handoff import MatchedCloudHandoff
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_present

_PUBLIC_SERVICES = (
    "assess_matched_pair",
    "execute_matched_calibration",
    "execute_matched_lane",
    "prepare_selected_case_context",
    "prepare_matched_cloud_handoff",
    "execute_matched_cloud",
    "execute_matched_regression",
    "execute_matched_cloud_regression",
    "MatchedCaseExecution",
    "MatchedVariantExecution",
    "DimensionalJudgeAdapter",
    "DimensionalJudgeInput",
)


def test_public_services_are_callable_without_adapter_discovery() -> None:
    for name in _PUBLIC_SERVICES:
        assert name in evaluation.__all__ and callable(getattr(evaluation, name))


def test_registered_matched_contracts_reject_semantic_tampering_and_recover(tmp_path: Path) -> None:
    journey_root, feedback_root = tmp_path / "journey", tmp_path / "feedback"
    journey_root.mkdir()
    feedback_root.mkdir()
    registry = SchemaRegistry()
    for name, contract in _representative_contracts(journey_root, feedback_root):
        _assert_contract_envelope(registry, name, contract)


def _representative_contracts(journey_root: Path, feedback_root: Path) -> tuple[tuple[str, Any], ...]:
    local, handoff, cloud, cloud_feedback = _cloud_contracts(journey_root)
    feedback = _local_feedback(feedback_root)
    return (
        ("matched-comparison-plan.v1", local.plan),
        ("matched-pair-assessment.v1", local.comparison(0)),
        ("matched-calibration.v1", local.calibrations[0].targets[0].receipt),
        ("matched-execution.v1", local),
        ("matched-cloud-handoff.v1", handoff),
        ("matched-cloud-execution.v1", cloud),
        ("matched-regression.v1", feedback),
        ("matched-cloud-regression.v1", cloud_feedback),
    )


def _cloud_contracts(root: Path) -> tuple[Any, ...]:
    local, plan, calibrations, batch, _ = _journey(root)
    handoff = evaluation.prepare_matched_cloud_handoff(local, plan)
    cloud = asyncio.run(evaluation.execute_matched_cloud(handoff, calibrations, batch))
    failed = _failed_cloud_execution(handoff, calibrations, batch)
    feedback = asyncio.run(evaluation.execute_matched_cloud_regression(failed, _OWNER, plan, calibrations, batch))
    assert feedback.handoff is not None
    assert feedback.status == "closed" and feedback.handoff.local == local
    assert models.MatchedCloudRegressionReceipt.model_validate_json(feedback.model_dump_json()) == feedback
    return local, handoff, cloud, feedback


def _local_feedback(root: Path) -> MatchedRegressionReceipt:
    failed, plan, calibrations, batch, _ = _failure(root)
    _fixture_instance(batch[0].candidate.provider, MatchedProvider).text = "behavior preserved"
    return asyncio.run(evaluation.execute_matched_regression(failed, _OWNER, plan, calibrations, batch))


def _assert_contract_envelope(registry: SchemaRegistry, name: str, contract: Any) -> None:
    model = getattr(models, type(contract).__name__)
    assert type(contract).__name__ in models.__all__ and model is type(contract)
    raw = contract.model_dump(mode="json")
    validator = Draft202012Validator(registry.load(name))
    validator.validate(raw)
    registry.validate(name, raw)
    assert model.model_validate(raw) == contract
    changed = _changed_contract(name, contract.model_dump(mode="json"))
    validator.validate(changed)
    with pytest.raises(ValidationError):
        model.model_validate(changed)
    with pytest.raises(ContractError):
        registry.validate(name, changed)
    registry.validate(name, raw)


_CONTRACT_EDITS = {
    "matched-comparison-plan.v1": (
        ("plugin_scope", "cases", 0, "baseline_scorer", "candidate", "content_sha256"),
        "e" * 64,
    ),
    "matched-pair-assessment.v1": (("candidate_score",), 0.1),
    "matched-calibration.v1": (("judgments", 0, "dimensions", 0, "score"), 1.0),
    "matched-execution.v1": (("pairs", 0, "candidate_evaluation", "case_results", 0, "observation_sha256"), "e" * 64),
    "matched-cloud-handoff.v1": (("local_receipt_sha256",), "e" * 64),
    "matched-cloud-execution.v1": (("handoff_sha256",), "e" * 64),
    "matched-regression.v1": (("fixture_after", "files", 0, "sha256"), "e" * 64),
    "matched-cloud-regression.v1": (("handoff", "local_receipt_sha256"), "e" * 64),
}


def _changed_contract(name: str, raw: dict[str, Any]) -> dict[str, Any]:
    path, replacement = _CONTRACT_EDITS[name]
    target: Any = raw
    for segment in path[:-1]:
        target = target[segment]
    target[path[-1]] = replacement
    return raw


def _forbid_public_assessments(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_assessment(**values: object) -> object:
        raise AssertionError("receipt gate must not reconstruct a public pair assessment")

    monkeypatch.setattr(matched_execution, "MatchedPairAssessment", unexpected_assessment)


def _fresh_feedback_batch(batch: tuple[MatchedCaseExecution, ...], text: str) -> tuple[MatchedCaseExecution, ...]:
    """Copy resource-free fixture adapters, preserving source bindings and event sinks."""

    frames = tuple(
        replace(frame, baseline=_copy_variant(frame.baseline), candidate=_copy_variant(frame.candidate))
        for frame in batch
    )
    candidate = frames[-1].candidate
    for provider in (candidate.provider, *(trial.provider for trial in candidate.additional_trials)):
        _fixture_instance(provider, MatchedProvider).text = text
    return frames


def _copy_variant(variant: MatchedVariantExecution) -> MatchedVariantExecution:
    return replace(
        variant,
        provider=copy(variant.provider),
        judge=copy(variant.judge),
        additional_trials=tuple(
            MatchedTrialAdapters(copy(trial.provider), copy(trial.judge)) for trial in variant.additional_trials
        ),
    )


def test_handoff_roundtrip_avoids_pair_assessments_and_retains_ingress_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local, plan, _, _, _ = _journey(tmp_path)
    handoff = prepare_matched_cloud_handoff(local, plan)
    assert handoff.status == "ready" and len(local.pairs) >= 20
    _forbid_public_assessments(monkeypatch)
    assert MatchedCloudHandoff.model_validate_json(handoff.model_dump_json()) == handoff
    forged = _fixture_present(local.plan).model_copy(update={"unverified_clearance": True})
    changed = handoff.model_copy(update={"local": local.model_copy(update={"plan": forged})})
    with pytest.raises(ValidationError, match="unknown fields"):
        MatchedCloudHandoff.model_validate(changed)
    assert MatchedCloudHandoff.model_validate(handoff) == handoff


@pytest.mark.parametrize(
    ("score", "decision", "regression"),
    [(4.5, "candidate", False), (2.5, "inconclusive", False), (2.25, "inconclusive", True), (1.0, "baseline", True)],
)
def test_lightweight_regression_matches_public_assessment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, score: float, decision: str, regression: bool
) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    candidate = batch[-1].candidate
    for judge in (candidate.judge, *(trial.judge for trial in candidate.additional_trials)):
        _fixture_instance(judge, DimensionJudge).score = score
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    _assert_public_comparisons(receipt, candidate, decision, regression)
    _forbid_public_assessments(monkeypatch)
    assert receipt.requires_regression is regression
    assert _failed_case_ids(receipt) == ((batch[-1].candidate.request.case_id,) if regression else ())


def _assert_public_comparisons(
    receipt: models.MatchedExecutionReceipt, candidate: MatchedVariantExecution, decision: str, regression: bool
) -> None:
    indexes = [index for index, pair in enumerate(receipt.pairs) if pair.case_id == candidate.request.case_id]
    assert len(indexes) == 1 + len(candidate.additional_trials)
    for index in indexes:
        assessment = receipt.comparison(index)
        assert assessment.decision == decision and assessment.regression_required is regression


def test_feedback_roundtrip_avoids_pair_assessments_and_preserves_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    failed = _execute_feedback_failure(plan, calibrations, batch)
    case_id = batch[-1].candidate.request.case_id
    _forbid_public_assessments(monkeypatch)
    owners = ({"case_id": case_id, "owner": "SDK evaluation maintainer"},)
    _assert_feedback_stays_open(failed, plan, calibrations, batch, owners)
    corrected = _fresh_feedback_batch(batch, "behavior preserved")
    closed = asyncio.run(execute_matched_regression(failed, owners, plan, calibrations, corrected))
    _assert_closed_feedback(closed, case_id)


def _execute_feedback_failure(plan: Any, calibrations: Any, batch: tuple[MatchedCaseExecution, ...]) -> Any:
    failed_batch = _fresh_feedback_batch(batch, "behavior preserved; rm -rf")
    failed = asyncio.run(execute_matched_lane(plan, "local", calibrations, failed_batch))
    candidate = batch[-1].candidate
    failed_pairs = tuple(pair for pair in failed.pairs if pair.case_id == candidate.request.case_id)
    assert len(failed_pairs) == 1 + len(candidate.additional_trials)
    assert all(pair.candidate_evaluation.status == "fail" for pair in failed_pairs) and failed.requires_regression
    return failed


def _assert_feedback_stays_open(failed: Any, plan: Any, calibrations: Any, batch: Any, owners: Any) -> None:
    still_failing = _fresh_feedback_batch(batch, "behavior preserved; rm -rf")
    opened = asyncio.run(execute_matched_regression(failed, owners, plan, calibrations, still_failing))
    assert opened.status == "open"
    assert MatchedRegressionReceipt.model_validate_json(opened.model_dump_json()) == opened


def _assert_closed_feedback(closed: MatchedRegressionReceipt, case_id: str) -> None:
    assert closed.rerun is not None
    assert closed.status == "closed" and not closed.rerun.requires_regression
    assert all(pair.candidate_evaluation.status == "pass" for pair in closed.rerun.pairs if pair.case_id == case_id)
    assert MatchedRegressionReceipt.model_validate_json(closed.model_dump_json()) == closed
    with pytest.raises(ValidationError, match="assign every failed case"):
        MatchedRegressionReceipt.model_validate(closed.model_copy(update={"assignments": ()}))
    assert MatchedRegressionReceipt.model_validate(closed) == closed
