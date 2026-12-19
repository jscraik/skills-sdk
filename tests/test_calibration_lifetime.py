"""Fresh capabilities per trial, zero-access rejection and corrected-input recovery."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from installed_observed_calibration_smoke import _invoke_untyped_fixture
from observed_calibration_fixtures import NumericJudge
from test_matched_calibration import DimensionJudge, _dimensions
from test_matched_comparison import _plan
from test_observed_calibration import _batch, _repeat_trials

from skills_sdk.evaluation import (
    CalibrationProbeExecution,
    CalibrationTrialAdapters,
    execute_matched_calibration,
    execute_scorer_calibration,
)
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeAdapter
from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt
from skills_sdk.models.observed_calibration import ObservedCalibrationPlan, ObservedCalibrationReceipt
from skills_sdk.providers.types import TextProviderAdapter


@dataclass
class _CapabilityLifetime:
    closed: bool = False


def _tracked_cleanup(
    original: Callable[[], Awaitable[None]], state: _CapabilityLifetime, events: list[str]
) -> Callable[[], Awaitable[None]]:
    async def close() -> None:
        assert not state.closed
        state.closed = True
        events.append("close")
        await original()

    return close


def _calibration_fixture(
    root: Path, dimensional: bool
) -> tuple[ObservedCalibrationPlan, tuple[CalibrationProbeExecution, ...], list[str]]:
    if dimensional:
        return _dimensions(root, trials=2)
    return _numeric(root)


def _run_calibration(
    plan: ObservedCalibrationPlan, batch: tuple[CalibrationProbeExecution, ...], dimensional: bool
) -> MatchedCalibrationReceipt | ObservedCalibrationReceipt:
    if dimensional:
        return asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch))
    return asyncio.run(execute_scorer_calibration(plan, batch))


def _observed_receipt(
    result: MatchedCalibrationReceipt | ObservedCalibrationReceipt, dimensional: bool
) -> ObservedCalibrationReceipt:
    if dimensional:
        assert isinstance(result, MatchedCalibrationReceipt) and isinstance(
            result.calibration, ObservedCalibrationReceipt
        )
        return result.calibration
    assert isinstance(result, ObservedCalibrationReceipt)
    return result


def _record_trial_lifetimes(batch: tuple[CalibrationProbeExecution, ...]) -> list[str]:
    events: list[str] = []
    for item in batch:
        for pair in (CalibrationTrialAdapters(item.provider, item.judge), *item.trial_adapters):
            _close_after_use(pair.provider, "complete", events)
            _close_after_use(pair.judge, "judge", events)
    return events


class _Unreadable:
    """Fail on any capability access to detect premature metadata inspection."""

    def __getattribute__(self, name: str) -> object:
        """Raise whenever admission attempts to read a capability attribute."""
        raise AssertionError(f"unexpected capability access: {name}")


def _defective_trial_schedule(
    batch: tuple[CalibrationProbeExecution, ...], problem: str
) -> tuple[CalibrationProbeExecution, ...]:
    first, last = batch[0], batch[-1]
    changes = _trial_schedule_variants(first, last.trial_adapters[0])
    broken = (*batch[:-1], _invoke_untyped_fixture(replace, last, trial_adapters=changes[problem]))
    # A separate unused capability proves that schedule admission precedes metadata reads.
    return (
        (_invoke_untyped_fixture(replace, broken[0], judge=_Unreadable()), *broken[1:])
        if problem != "judge_alias"
        else broken
    )


def _trial_schedule_variants(first: CalibrationProbeExecution, pair: CalibrationTrialAdapters) -> dict[str, object]:
    return {
        "missing": (),
        "list": [pair],
        "pair_type": (object(),),
        "provider_alias": (replace(pair, provider=first.provider),),
        "judge_alias": (replace(pair, judge=first.judge),),
        "cross_role": (_invoke_untyped_fixture(replace, pair, judge=first.provider),),
        "missing_provider": (_partial_pair("judge", pair.judge),),
        "missing_judge": (_partial_pair("provider", pair.provider),),
    }


def _partial_pair(field: str, capability: object) -> CalibrationTrialAdapters:
    pair = object.__new__(CalibrationTrialAdapters)
    object.__setattr__(pair, field, capability)
    return pair


def _fail_later_trial(patch: pytest.MonkeyPatch, judge: NumericJudge | DimensionJudge, failure: str) -> None:
    if failure == "settings":
        patch.setattr(judge, "parameters", judge.parameters.model_copy(update={"temperature": 0.5}))
    elif failure == "identity":
        patch.setattr(judge, "identity", judge.identity.model_copy(update={"model_id": "different-model"}))
    elif failure == "cancel":
        patch.setattr(judge, "judge", _cancel_invocation)
    else:
        patch.setattr(judge, "cleanup", _malformed_cleanup)


async def _cancel_invocation(inputs: object) -> object:
    """Simulate cancellation during a later judge invocation."""
    raise asyncio.CancelledError()


async def _malformed_cleanup() -> object:
    """Return an invalid cleanup result to exercise incomplete execution."""
    return False


def _assert_retained_prefix(
    result: MatchedCalibrationReceipt | ObservedCalibrationReceipt, dimensional: bool, failure: str
) -> None:
    observed = _observed_receipt(result, dimensional)
    assert result.status == "blocked"
    assert len(observed.results) == 1
    assert observed.judge_invocation_count == (1 if failure in {"settings", "identity"} else 2)
    if dimensional:
        assert isinstance(result, MatchedCalibrationReceipt)
        assert len(result.judgments) == 1


def _close_after_use(adapter: TextProviderAdapter | SelectedCaseJudgeAdapter, method: str, events: list[str]) -> None:
    """Wrap an adapter to reject invocation after cleanup and duplicate cleanup."""
    original = getattr(adapter, method)
    cleanup = adapter.cleanup
    state = _CapabilityLifetime()

    async def invoke(*args: object) -> object:
        if state.closed:
            raise ValueError("capability was already closed")
        events.append(method)
        return await original(*args)

    setattr(adapter, method, invoke)
    object.__setattr__(adapter, "cleanup", _tracked_cleanup(cleanup, state, events))


def _numeric(root: Path) -> tuple[ObservedCalibrationPlan, tuple[CalibrationProbeExecution, ...], list[str]]:
    """Build a two-trial numeric plan with distinct adapters for each trial."""
    plan, batch, events = _batch(root)
    raw = plan.model_dump(mode="json")
    raw["parameters"]["trial_count"] = 2
    plan = ObservedCalibrationPlan.model_validate(raw)
    return plan, _repeat_trials(plan, batch), events


@pytest.mark.parametrize("dimensional", [False, True])
def test_fresh_stateful_trials_close_once(tmp_path: Path, dimensional: bool) -> None:
    """Verify each fresh numeric or dimensional capability runs and closes once."""
    plan, batch, _ = _calibration_fixture(tmp_path, dimensional)
    events = _record_trial_lifetimes(batch)
    result = _run_calibration(plan, batch, dimensional)

    assert result.status == "pass"
    observed = _observed_receipt(result, dimensional)
    assert len(observed.results) == len(batch) * 2
    assert observed.judge_invocation_count == len(batch) * 2
    assert events.count("complete") == events.count("judge") == len(batch) * 2
    assert events.count("close") == len(batch) * 4


@pytest.mark.parametrize("dimensional", [False, True])
@pytest.mark.parametrize(
    "problem",
    [
        "missing",
        "list",
        "pair_type",
        "provider_alias",
        "judge_alias",
        "cross_role",
        "missing_provider",
        "missing_judge",
    ],
)
def test_bad_schedule_rejects_without_capability_access_and_recovers(
    tmp_path: Path, dimensional: bool, problem: str
) -> None:
    """Reject malformed or aliased schedules before access, then accept corrected input."""
    plan, batch, events = _calibration_fixture(tmp_path, dimensional)
    broken = _defective_trial_schedule(batch, problem)
    result = _run_calibration(plan, broken, dimensional)

    assert result.status == "blocked"
    assert events == []
    assert _run_calibration(plan, batch, dimensional).status == "pass"


@pytest.mark.parametrize("dimensional", [False, True])
@pytest.mark.parametrize("failure", ["settings", "identity", "cancel", "cleanup"])
def test_later_trial_failure_retains_prefix_and_recovers(
    tmp_path: Path, dimensional: bool, failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retain completed trials and actual call counts after failure, then recover."""
    plan, batch, _ = _calibration_fixture(tmp_path, dimensional)
    judge = batch[0].trial_adapters[0].judge
    assert isinstance(judge, (NumericJudge, DimensionJudge))
    with monkeypatch.context() as patch:
        _fail_later_trial(patch, judge, failure)
        result = _run_calibration(plan, batch, dimensional)

    _assert_retained_prefix(result, dimensional, failure)
    assert _run_calibration(plan, batch, dimensional).status == "pass"
