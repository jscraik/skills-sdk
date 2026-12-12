"""Frozen private input commitments and sequential first-stop observations."""

from __future__ import annotations

import asyncio
from collections import UserDict
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_matched_calibration import DimensionJudge
from test_matched_comparison import _judgment, _plan
from test_matched_execution import _matched

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import execute_matched_lane, prepare_matched_cloud_handoff
from skills_sdk.models import MatchedCalibrationReceipt, MatchedExecutionReceipt, MatchedVariantJudgment
from skills_sdk.models.matched_calibration import _dimension_digest
from skills_sdk.models.matched_comparison import MatchedComparisonRubric
from skills_sdk.models.matched_execution import _require_selected_result
from tests.installed_observed_calibration_smoke import _fixture_instance


def test_variant_input_digests_reject_tampering_and_recover(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    for field in ("baseline_input_sha256", "candidate_input_sha256"):
        _assert_trial_digest_bound(receipt, field)
        declaration = plan.model_dump(mode="json")
        declaration["case_bindings"][0][field] = "e" * 64
        _assert_preflight_rejects(declaration, calibrations, batch, events)
    SchemaRegistry().validate("matched-execution.v1", receipt.model_dump(mode="json"))
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"
    _assert_partial_calibration_rejected(calibrations[0].targets[0].receipt)


def _assert_trial_digest_bound(receipt: MatchedExecutionReceipt, field: str) -> None:
    changed = receipt.model_dump(mode="json")
    changed["pairs"][0][field] = "e" * 64
    _assert_execution_rejected(changed, match="frozen variant input")
    pair = receipt.pairs[0].model_copy(update={field: "e" * 64})
    forged = receipt.model_copy(update={"pairs": (pair, *receipt.pairs[1:])})
    with pytest.raises(ValidationError):
        MatchedExecutionReceipt.model_validate(forged)


def _assert_execution_rejected(raw: dict, match: str | None = None) -> None:
    with pytest.raises(ValidationError, match=match):
        MatchedExecutionReceipt.model_validate(raw)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("matched-execution.v1", raw)


def _assert_preflight_rejects(declaration: dict, calibrations: tuple, batch: tuple, events: list[str]) -> None:
    events.clear()
    blocked = asyncio.run(execute_matched_lane(declaration, "local", calibrations, batch))
    assert blocked.status == "blocked" and blocked.provider_invocation_count == 0 and not events


def _assert_partial_calibration_rejected(receipt: MatchedCalibrationReceipt) -> None:
    for missing in ("rubric", "calibration"):
        raw = receipt.model_dump(mode="json")
        raw.update(
            status="blocked", judgments=[], blocker={"code": "invalid_matched_calibration", "message": "Blocked."}
        )
        raw[missing] = None
        with pytest.raises(ValidationError, match="partial execution"):
            MatchedCalibrationReceipt.model_validate(raw)
        with pytest.raises(ContractError):
            SchemaRegistry().validate("matched-calibration.v1", raw)
    assert MatchedCalibrationReceipt.model_validate(receipt).status == "pass"


def test_first_stop_requires_baseline_judge_before_candidate_provider(tmp_path: Path) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    raw = receipt.model_dump(mode="json")
    raw.update(
        status="blocked",
        pairs=[],
        provider_invocation_count=2,
        judge_invocation_count=0,
        blocker={"code": "matched_execution_incomplete", "message": "Blocked."},
    )
    _assert_execution_rejected(raw, match="preceding baseline judge")
    _assert_valid_first_stop_counts(raw)
    assert MatchedExecutionReceipt.model_validate(receipt).status == "completed"


def _assert_valid_first_stop_counts(raw: dict) -> None:
    for providers, judges in ((0, 0), (1, 0), (1, 1), (2, 1), (2, 2)):
        neighbour = dict(raw, provider_invocation_count=providers, judge_invocation_count=judges)
        assert MatchedExecutionReceipt.model_validate(neighbour).status == "blocked"


def test_selected_result_metadata_and_semantic_membership_recover(tmp_path: Path) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    _assert_selected_metadata_bound(receipt)
    _assert_undeclared_semantic_rejected(receipt)
    declaration = plan.model_dump(mode="json")
    declaration["case_bindings"][0]["semantic_signal_ids"] = []
    judge = _fixture_instance(batch[0].baseline.judge, DimensionJudge)
    _assert_preflight_rejects(declaration, calibrations, batch, judge.events)
    _assert_distinct_judge_binding(receipt)
    assert MatchedExecutionReceipt.model_validate(receipt).status == "completed"


def _assert_selected_metadata_bound(receipt: MatchedExecutionReceipt) -> None:
    for updates in (
        {"runner_id": "token=private-value"},
        {"runner_version_or_digest": "wrong-version"},
        {"evidence_refs": ["evidence/token=private-value"]},
        {"expected_output_sha256": receipt.pairs[0].candidate.evidence.output_sha256},
        {"output_digest_mismatch": True},
    ):
        raw = receipt.model_dump(mode="json")
        raw["pairs"][0]["candidate_evaluation"]["case_results"][0].update(updates)
        _assert_execution_rejected(raw)
        copied = _copied_selected_metadata(receipt, updates)
        with pytest.raises(ValidationError):
            MatchedExecutionReceipt.model_validate(copied)


def _copied_selected_metadata(receipt: MatchedExecutionReceipt, updates: dict) -> MatchedExecutionReceipt:
    pair = receipt.pairs[0]
    evaluation = pair.candidate_evaluation
    result = evaluation.case_results[0].model_copy(update=updates)
    altered = evaluation.model_copy(update={"case_results": (result,)})
    first = pair.model_copy(update={"candidate_evaluation": altered})
    return receipt.model_copy(update={"pairs": (first, *receipt.pairs[1:])})


def _assert_undeclared_semantic_rejected(receipt: MatchedExecutionReceipt) -> None:
    raw = receipt.model_dump(mode="json")
    judgment = raw["pairs"][0]["candidate"]
    judgment["evidence"]["satisfied_assertion_ids"] = ["undeclared"]
    assert receipt.plan is not None
    _bind_judgment_digest(receipt.plan.rubric, judgment)
    _assert_execution_rejected(raw, match="undeclared semantic")


def _bind_judgment_digest(rubric: MatchedComparisonRubric, judgment: dict) -> None:
    digest = _dimension_digest(rubric, MatchedVariantJudgment.model_validate(judgment))
    evidence = judgment["evidence"]
    evidence["judge_result_sha256"] = digest
    _replace_judge_result_ref(evidence, digest)


def _replace_judge_result_ref(evidence: dict, digest: str) -> None:
    original = [ref for ref in evidence["evidence_refs"] if not ref.startswith("judge-results/")]
    evidence["evidence_refs"] = [*original, f"judge-results/{digest}"]


def _assert_distinct_judge_binding(receipt: MatchedExecutionReceipt) -> None:
    pair = receipt.pairs[0]
    judge = pair.candidate.evidence.judge.model_copy(update={"adapter_id": "separate-judge"})
    distinct = pair.candidate.model_copy(
        update={"evidence": pair.candidate.evidence.model_copy(update={"judge": judge})}
    )
    result = pair.candidate_evaluation.case_results[0].model_copy(update={"runner_id": judge.adapter_id})
    _require_selected_result(distinct, pair.candidate_evaluation.model_copy(update={"case_results": (result,)}))
    with pytest.raises(ValueError, match="actual judge runner"):
        _require_selected_result(distinct, pair.candidate_evaluation)


def test_noncanonical_mapping_cannot_launder_copied_unknown_members() -> None:
    plan = _plan()
    judgment = _judgment(plan, "baseline", 2.5)
    raw = judgment.model_dump(mode="python")
    raw["evidence"] = UserDict(
        dict(judgment.evidence.model_dump(mode="python"), candidate=plan.baseline.model_copy(update={"unknown": "x"}))
    )
    with pytest.raises(ValidationError, match="canonical dictionary"):
        MatchedVariantJudgment.model_validate(raw)
    assert MatchedVariantJudgment.model_validate(judgment) == judgment
    assert MatchedVariantJudgment.model_validate(judgment.model_dump(mode="json")) == judgment


def test_executed_scorer_and_confidence_cannot_be_relabelled(tmp_path: Path) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    _assert_judge_ref_bound(receipt)
    _assert_selected_scorer_bound(receipt)
    unqualified = _lower_trial_confidence(receipt)
    _assert_execution_rejected(unqualified, match="confidence")
    assert prepare_matched_cloud_handoff(unqualified, plan).status == "blocked"
    assert MatchedExecutionReceipt.model_validate(receipt).status == "completed"


def _assert_judge_ref_bound(receipt: MatchedExecutionReceipt) -> None:
    raw = receipt.model_dump(mode="json")
    evidence = raw["pairs"][0]["candidate"]["evidence"]
    _replace_judge_result_ref(evidence, "e" * 64)
    _assert_execution_rejected(raw, match="result reference")


def _assert_selected_scorer_bound(receipt: MatchedExecutionReceipt) -> None:
    for updates in (
        {"scorer_id": "token=private-value"},
        {"version_or_digest": "not-selected-case"},
        {"calibration_required": True, "calibration_probe_ids": ["other-probe"]},
    ):
        raw = receipt.model_dump(mode="json")
        evaluation = raw["pairs"][0]["candidate_evaluation"]
        evaluation["scorer"].update(updates)
        if updates.get("calibration_required"):
            evaluation["completed_calibration_probe_ids"] = ["other-probe"]
        _assert_execution_rejected(raw)


def _lower_trial_confidence(receipt: MatchedExecutionReceipt) -> dict:
    raw = receipt.model_dump(mode="json")
    for pair in raw["pairs"]:
        for variant in ("baseline", "candidate"):
            judgment = pair[variant]
            judgment["confidence"] = "low"
            assert receipt.plan is not None
            _bind_judgment_digest(receipt.plan.rubric, judgment)
    return raw
