"""Repeated trials use fresh capabilities without changing single-call cleanup."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from installed_observed_calibration_smoke import _invoke_untyped_fixture
from matched_execution_fixtures import MatchedProvider
from test_matched_calibration import DimensionJudge
from test_matched_execution import _matched

from skills_sdk.evaluation import (
    DimensionalJudgeInput,
    MatchedCaseExecution,
    MatchedTrialAdapters,
    MatchedVariantExecution,
    execute_matched_lane,
)
from skills_sdk.evaluation.matched_admission import preflight_matched_lane
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import ProviderAdapterComplete


class ClosingProvider:
    """Model a transport whose cleanup permanently closes its session."""

    def __init__(self, delegate: object, *, cleanup_failure: bool = False) -> None:
        assert isinstance(delegate, MatchedProvider)
        self.delegate = delegate
        self.descriptor, self.parameters = delegate.descriptor, delegate.parameters
        self.closed, self.calls, self.cleanups = False, 0, 0
        self.cleanup_failure = cleanup_failure

    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        assert not self.closed, "provider was reused after cleanup"
        self.calls += 1
        return await self.delegate.complete(request, input_payload)

    async def cleanup(self) -> None:
        self.closed = True
        self.cleanups += 1
        if self.cleanup_failure:
            raise RuntimeError("fixture cleanup failure")
        await self.delegate.cleanup()


class ClosingJudge:
    """Model a judge session that must not receive calls after cleanup."""

    def __init__(self, delegate: object) -> None:
        assert isinstance(delegate, DimensionJudge)
        self.judge_delegate = delegate
        self.identity, self.parameters = delegate.identity, delegate.parameters
        self.closed, self.calls, self.cleanups = False, 0, 0

    async def judge(self, inputs: DimensionalJudgeInput) -> object:
        assert not self.closed, "judge was reused after cleanup"
        self.calls += 1
        return await self.judge_delegate.judge(inputs)

    async def cleanup(self) -> None:
        self.closed = True
        self.cleanups += 1
        await self.judge_delegate.cleanup()


@pytest.mark.parametrize("role", ["provider", "judge"])
def test_closing_first_trial_adapter_is_not_reused(tmp_path: Path, role: str) -> None:
    plan, calibrations, batch, _events = _matched(tmp_path)
    adapter_type = ClosingProvider if role == "provider" else ClosingJudge
    adapter = adapter_type(getattr(batch[0].baseline, role))
    first = replace(batch[0], baseline=_invoke_untyped_fixture(replace, batch[0].baseline, **{role: adapter}))
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, (first, *batch[1:])))
    assert receipt.status == "completed"
    assert receipt.provider_invocation_count == receipt.judge_invocation_count == 40
    assert len(receipt.pairs) == 20
    assert adapter.calls == adapter.cleanups == 1 and adapter.closed


def test_every_trial_closes_its_own_provider_and_judge(tmp_path: Path) -> None:
    plan, calibrations, batch, _events = _matched(tmp_path)
    adapters: list[MatchedTrialAdapters] = []
    observed = tuple(_wrap_pair(pair, adapters) for pair in batch)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, observed))
    assert receipt.status == "completed" and len(adapters) == 40
    for trial in adapters:
        _assert_closed_once(trial.provider)
        _assert_closed_once(trial.judge)


def _assert_closed_once(adapter: object) -> None:
    assert isinstance(adapter, (ClosingProvider, ClosingJudge))
    assert adapter.calls == adapter.cleanups == 1
    assert adapter.closed


def _wrap_pair(pair: MatchedCaseExecution, adapters: list[MatchedTrialAdapters]) -> MatchedCaseExecution:
    return replace(
        pair, baseline=_wrap_trials(pair.baseline, adapters), candidate=_wrap_trials(pair.candidate, adapters)
    )


def _wrap_trials(item: MatchedVariantExecution, adapters: list[MatchedTrialAdapters]) -> MatchedVariantExecution:
    first = MatchedTrialAdapters(ClosingProvider(item.provider), ClosingJudge(item.judge))
    additional = tuple(
        MatchedTrialAdapters(ClosingProvider(trial.provider), ClosingJudge(trial.judge))
        for trial in item.additional_trials
    )
    adapters.extend((first, *additional))
    return replace(item, provider=first.provider, judge=first.judge, additional_trials=additional)


@pytest.mark.parametrize("mutation", ["missing", "extra", "list", "mapping", "trial", "case", "role"])
def test_malformed_or_reused_schedule_rejects_without_host_access(tmp_path: Path, mutation: str) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)

    broken = _forged_trial_batch(batch, mutation)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, broken))
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "invalid_matched_execution"
    assert result.provider_invocation_count == result.judge_invocation_count == 0 and not events
    assert preflight_matched_lane(plan, "local", calibrations, batch) is None


class _HostTrap(ClosingProvider, ClosingJudge):
    def __init__(self) -> None:
        pass

    def __getattribute__(self, name: str) -> object:
        raise AssertionError(f"unexpected host access: {name}")


def _forged_trial_batch(batch: tuple[MatchedCaseExecution, ...], mutation: str) -> tuple[MatchedCaseExecution, ...]:
    first = batch[0].baseline
    host = _HostTrap()
    extra = MatchedTrialAdapters(host, _HostTrap())
    options = {
        "missing": (),
        "extra": (extra, extra),
        "list": [extra],
        "mapping": ({"provider": _HostTrap(), "judge": _HostTrap()},),
        "trial": (MatchedTrialAdapters(first.provider, first.judge),),
        "case": (MatchedTrialAdapters(batch[-1].candidate.provider, _HostTrap()),),
        "role": (MatchedTrialAdapters(host, host),),
    }
    changed = _invoke_untyped_fixture(replace, first, additional_trials=options[mutation])
    return (replace(batch[0], baseline=changed), *batch[1:])


def test_cleanup_failure_stops_before_later_trial_and_fresh_schedule_recovers(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    first = batch[0].baseline
    broken_provider = ClosingProvider(first.provider, cleanup_failure=True)
    later = ClosingProvider(first.additional_trials[0].provider)
    broken = _replace_trial_providers(batch, broken_provider, later)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, broken))
    assert receipt.blocker is not None
    assert receipt.status == "blocked" and receipt.blocker.code == "matched_execution_incomplete"
    assert receipt.provider_invocation_count == 1 and receipt.judge_invocation_count == 0 and not receipt.pairs
    assert broken_provider.calls == broken_provider.cleanups == 1
    assert later.calls == later.cleanups == 0 and not later.closed
    events.clear()
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def _replace_trial_providers(
    batch: tuple[MatchedCaseExecution, ...], current: ClosingProvider, later: ClosingProvider
) -> tuple[MatchedCaseExecution, ...]:
    first = batch[0].baseline
    additional = replace(first.additional_trials[0], provider=later)
    changed = replace(first, provider=current, additional_trials=(additional,))
    return (replace(batch[0], baseline=changed), *batch[1:])


@pytest.mark.parametrize("mutation", ["empty", "reuse", "pair"])
def test_callback_cannot_replace_the_admitted_later_capabilities(tmp_path: Path, mutation: str) -> None:
    plan, calibrations, batch, _events = _matched(tmp_path)
    supplied, current, later = _mutating_trial_batch(batch, mutation)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, supplied))
    assert receipt.status == "completed"
    assert current.calls == current.cleanups == later.calls == later.cleanups == 1


def _mutating_trial_batch(
    batch: tuple[MatchedCaseExecution, ...], mutation: str
) -> tuple[tuple[MatchedCaseExecution, ...], ClosingProvider, ClosingProvider]:
    original = batch[0].baseline
    later = ClosingProvider(original.additional_trials[0].provider)
    current = _MutatingProvider(original.provider, mutation, original)
    supplied = _replace_trial_providers(batch, current, later)
    current.supplied_pair = supplied[0]
    return supplied, current, later


class _MutatingProvider(ClosingProvider):
    def __init__(self, delegate: object, mutation: str, original: MatchedVariantExecution) -> None:
        super().__init__(delegate)
        self.mutation = mutation
        self.original = original
        self.supplied_pair: MatchedCaseExecution

    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        result = await super().complete(request, input_payload)
        first = self.supplied_pair.baseline
        if self.mutation == "empty":
            object.__setattr__(first, "additional_trials", ())
        elif self.mutation == "reuse":
            object.__setattr__(first.additional_trials[0], "provider", self)
        else:
            object.__setattr__(self.supplied_pair, "baseline", self.original)
        return result


def test_cancellation_cleans_current_adapter_and_leaves_unused_trials_untouched(tmp_path: Path) -> None:
    plan, calibrations, batch, _events = _matched(tmp_path)

    asyncio.run(_cancel_during_first_trial(plan, calibrations, batch))


class _PendingProvider(ClosingProvider):
    def __init__(self, delegate: object) -> None:
        super().__init__(delegate)
        self.entered = asyncio.Event()

    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        self.calls += 1
        self.entered.set()
        await asyncio.Event().wait()
        raise AssertionError("pending provider unexpectedly resumed")


async def _cancel_during_first_trial(plan: Any, calibrations: Any, batch: tuple[MatchedCaseExecution, ...]) -> None:
    first = batch[0].baseline
    current = _PendingProvider(first.provider)
    later = ClosingProvider(first.additional_trials[0].provider)
    pending = _replace_trial_providers(batch, current, later)
    task = asyncio.create_task(execute_matched_lane(plan, "local", calibrations, pending))
    await asyncio.wait_for(current.entered.wait(), 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    _assert_closed_once(current)
    assert later.calls == later.cleanups == 0 and not later.closed


@pytest.mark.parametrize("role", ["provider", "judge"])
@pytest.mark.parametrize("result", [False, {"not": "a cleanup result"}])
def test_malformed_cleanup_return_blocks_then_valid_adapters_recover(tmp_path: Path, role: str, result: object) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    first = batch[0].baseline
    adapter = _adapter_with_bad_cleanup(getattr(first, role), role, result)
    broken = replace(batch[0], baseline=_invoke_untyped_fixture(replace, first, **{role: adapter}))
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, (broken, *batch[1:])))
    assert receipt.blocker is not None
    assert receipt.status == "blocked" and receipt.blocker.code == "matched_execution_incomplete"
    assert receipt.provider_invocation_count == 1
    assert receipt.judge_invocation_count == (0 if role == "provider" else 1)
    assert not receipt.pairs and adapter.calls == adapter.cleanups == 1
    events.clear()
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def _adapter_with_bad_cleanup(delegate: object, role: str, result: object) -> ClosingProvider | ClosingJudge:
    adapter = ClosingProvider(delegate) if role == "provider" else ClosingJudge(delegate)
    cleanup = adapter.cleanup

    async def bad_cleanup() -> object:
        await cleanup()
        return result

    object.__setattr__(adapter, "cleanup", bad_cleanup)
    return adapter
