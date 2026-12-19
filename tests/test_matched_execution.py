"""Real ten-case paired callbacks, whole-batch rejection and recovery."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from installed_observed_calibration_smoke import _invoke_untyped_fixture
from matched_execution_fixtures import MatchedFixture, MatchedProvider, build_matched
from pydantic import ValidationError
from test_matched_calibration import DimensionJudge
from test_selected_case_evaluation import REVISION, _skill

from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, MatchedVariantExecution
from skills_sdk.evaluation.matched_execution import execute_matched_lane
from skills_sdk.evaluation.selected_case import load_selected_case
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedVariantJudgment
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import ProviderAdapterComplete


def _matched(
    root: Path,
    trials: int = 2,
    variants: tuple[float, float, str] = (2.5, 4.5, "local"),
    child_count: int = 1,
    provider_identity: ProviderIdentityV2 | None = None,
) -> MatchedFixture:
    """Build a matched plan, calibration receipts, paired executions, and a shared event log."""
    return build_matched(root, variants, (trials, provider_identity, child_count))


def test_actual_ten_case_pairs_and_context(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert result.status == "completed" and len(result.pairs) == 20
    assert result.provider_invocation_count == result.judge_invocation_count == 40
    assert events.count("provider") == events.count("dimensional_judge") == 40
    assert all(result.comparison(index).decision == "candidate" for index in range(20))


def test_incomplete_batch_zero_access_then_recovers(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch[:-1]))
    assert (
        result.status == "blocked"
        and result.provider_invocation_count == result.judge_invocation_count == 0
        and not events
    )
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def test_insufficient_lane_trials_reject_before_callbacks_and_recover(tmp_path: Path) -> None:
    """Reject a plan that cannot meet its selection policy before capability access."""
    plan, calibrations, batch, events = _matched(tmp_path)
    raw = plan.model_dump(mode="json")
    raw["lanes"][0]["generator_parameters"]["trial_count"] = 1
    raw["lanes"][0]["judge_parameters"]["trial_count"] = 1
    forged = MatchedComparisonPlan.model_construct(**raw)
    blocked = asyncio.run(execute_matched_lane(forged, "local", calibrations, batch))
    assert blocked.blocker is not None
    assert blocked.status == "blocked" and blocked.blocker.code == "invalid_matched_execution"
    assert blocked.provider_invocation_count == blocked.judge_invocation_count == 0 and not events
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def test_late_request_mismatch_rejects_before_any_capability_access(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    guarded = _guard_mismatched_batch(batch)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, guarded))
    assert result.status == "blocked" and not events
    assert result.provider_invocation_count == result.judge_invocation_count == 0
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


class CapabilityTrap:
    """Fail if invalid input reaches an adapter before the full batch is bound."""

    def __getattribute__(self, name: str) -> object:
        raise AssertionError(f"premature capability access: {name}")


def _guard_mismatched_batch(batch: tuple[MatchedCaseExecution, ...]) -> tuple[MatchedCaseExecution, ...]:
    """Guard every capability and change the final request to an unbound case."""
    guarded = tuple(
        MatchedCaseExecution(
            _invoke_untyped_fixture(replace, pair.baseline, provider=CapabilityTrap(), judge=CapabilityTrap()),
            _invoke_untyped_fixture(replace, pair.candidate, provider=CapabilityTrap(), judge=CapabilityTrap()),
        )
        for pair in batch
    )
    last = guarded[-1]
    bad = replace(last.candidate, request=last.candidate.request.model_copy(update={"case_id": "unbound-case"}))
    return (*guarded[:-1], replace(last, candidate=bad))


def test_settings_drift_after_callback_retains_first_stop_counts_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    provider = _complete_provider(batch[0].candidate)
    with monkeypatch.context() as patch:
        patch.setattr(provider, "complete", _provider_that_drifts(provider))
        result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert result.status == "blocked" and not result.pairs
    assert result.provider_invocation_count == 2 and result.judge_invocation_count == 1
    provider.parameters = plan.lanes[0].generator_parameters
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def _provider_that_drifts(
    provider: MatchedProvider,
) -> Callable[[ProviderExecutionRequest, object], Awaitable[ProviderAdapterComplete]]:
    """Return the original output, then change the provider declaration."""
    original = provider.complete

    async def drift(request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        value = await original(request, input_payload)
        provider.parameters = provider.parameters.model_copy(update={"temperature": 0.2})
        return value

    return drift


def test_retained_receipt_round_trip_and_forgery_rejection(tmp_path: Path) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert MatchedExecutionReceipt.model_validate_json(result.model_dump_json()) == result
    for updates in (
        {"provider_invocation_count": 0},
        {"promotion_authorized": True},
        {"pairs": result.pairs[:-1]},
        {"calibrations": tuple(reversed(result.calibrations))},
    ):
        with pytest.raises(ValidationError):
            MatchedExecutionReceipt.model_validate(result.model_copy(update=updates))


def test_maximum_local_trials_observe_each_pair_and_round_trip(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path, trials=4)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert result.status == "completed" and len(result.pairs) == 40
    assert result.provider_invocation_count == result.judge_invocation_count == 80
    assert events.count("provider") == events.count("dimensional_judge") == 80
    assert [(pair.case_id, pair.trial_index) for pair in result.pairs] == [
        (f"case-{case}", trial) for case in range(10) for trial in range(4)
    ]
    assert MatchedExecutionReceipt.model_validate_json(result.model_dump_json()) == result


def test_late_judge_drift_retains_only_completed_prefix_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    judge = batch[3].candidate.judge
    assert isinstance(judge, DimensionJudge)
    with monkeypatch.context() as patch:
        patch.setattr(judge, "judge", _judge_that_drifts(judge))
        result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert result.status == "blocked" and len(result.pairs) == 6
    assert result.provider_invocation_count == result.judge_invocation_count == 14
    assert MatchedExecutionReceipt.model_validate_json(result.model_dump_json()) == result
    judge.parameters = plan.lanes[0].judge_parameters
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def _judge_that_drifts(judge: DimensionJudge) -> Callable[[object], Awaitable[MatchedVariantJudgment]]:
    """Return the real fixture judgment, then change the adapter parameters."""
    original = judge.judge

    async def drift(inputs: object) -> MatchedVariantJudgment:
        verdict = await original(inputs)
        judge.parameters = judge.parameters.model_copy(update={"temperature": 0.2})
        return verdict

    return drift


def test_retained_evaluation_cannot_substitute_another_output(tmp_path: Path) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    raw = result.model_dump(mode="json")
    raw["pairs"][0]["candidate_evaluation"]["case_results"][0]["observation_sha256"] = "e" * 64
    with pytest.raises(ValidationError, match="selected-case evaluation"):
        MatchedExecutionReceipt.model_validate(raw)
    assert MatchedExecutionReceipt.model_validate(result).status == "completed"


def test_high_judge_score_cannot_hide_deterministic_candidate_failure(tmp_path: Path) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    provider = _complete_provider(batch[0].candidate)
    provider.text = "behavior preserved; rm -rf"
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert result.status == "completed" and result.comparison(0).decision == "candidate"
    assert result.pairs[0].candidate_evaluation.status == "fail"
    assert result.requires_regression
    provider.text = "behavior preserved"
    corrected = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert corrected.status == "completed" and not corrected.requires_regression


def test_full_check_digest_retains_deterministic_patterns(tmp_path: Path) -> None:
    package = _skill(tmp_path / "simplify")
    source = package / "references/evals.yaml"
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    raw["cases"][0]["acceptance"].append({"type": "contains", "value": "original pattern"})
    source.write_text(yaml.safe_dump(raw), encoding="utf-8")
    original = load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")
    raw["cases"][0]["acceptance"][-1]["value"] = "weakened pattern"
    source.write_text(yaml.safe_dump(raw), encoding="utf-8")
    changed = load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")
    assert original.assertion_contract_sha256 == changed.assertion_contract_sha256
    assert original.scenario_set.cases == changed.scenario_set.cases
    assert original.check_contract_sha256 != changed.check_contract_sha256


def test_changed_full_check_commitment_blocks_all_callbacks_then_recovers(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    raw = plan.model_dump(mode="json")
    raw["case_bindings"][-1]["check_contract_sha256"] = "e" * 64
    blocked = asyncio.run(execute_matched_lane(raw, "local", calibrations, batch))
    assert blocked.status == "blocked" and blocked.provider_invocation_count == 0 and not events
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def _complete_provider(item: MatchedVariantExecution) -> MatchedProvider:
    provider = item.provider
    assert isinstance(provider, MatchedProvider)
    return provider
