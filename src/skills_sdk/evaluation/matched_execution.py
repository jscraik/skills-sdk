"""Observed two-variant execution through the existing bounded provider lifecycle."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Literal, cast

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.live_selected_case import (
    SelectedCaseJudgeAdapter,
    _execute_selected_case_with_judge,
)
from skills_sdk.evaluation.matched_admission import (
    MatchedCaseExecution,
    MatchedTrialAdapters,
    MatchedVariantExecution,
    _VariantName,
    preflight_matched_lane,
)
from skills_sdk.evaluation.matched_runtime import _MatchedJudge, _MatchedProvider, _PluginGuard
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedLaneSpec, MatchedVariantJudgment
from skills_sdk.models.matched_execution import MatchedExecutedPair, MatchedExecutionReceipt
from skills_sdk.models.matched_plugin_calibration import MatchedVariantCalibrationBundle
from skills_sdk.models.matched_policy import MatchedRunBudget
from skills_sdk.models.matched_trial import matched_trial_identity
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.providers.types import TextProviderAdapter
from skills_sdk.validation.yaml_cache import yaml_parse_scope


@dataclass(slots=True)
class _RuntimeBudget:
    """Track actual callback attempts and elapsed monotonic execution time."""

    limits: MatchedRunBudget
    started_at: float
    provider_invocations: int = 0
    judge_invocations: int = 0
    blocker_code: str | None = None

    def elapsed(self) -> float:
        """Return nonnegative elapsed monotonic time for the receipt."""
        return max(0.0, time.monotonic() - self.started_at)

    def _block(self, code: str) -> None:
        """Retain the first runtime exhaustion reason and stop the callback."""
        self.blocker_code = self.blocker_code or code
        raise ContractError(code=code, message="matched execution callback budget is exhausted")

    def begin(self, kind: Literal["provider", "judge"]) -> None:
        """Gate one future callback and count only the delegate call being attempted."""
        if self.elapsed() >= self.limits.maximum_elapsed_seconds:
            self._block("matched_time_budget_exhausted")
        if kind == "provider":
            if self.provider_invocations >= self.limits.maximum_provider_invocations:
                self._block("matched_provider_budget_exhausted")
            self.provider_invocations += 1
        else:
            if self.judge_invocations >= self.limits.maximum_judge_invocations:
                self._block("matched_judge_budget_exhausted")
            self.judge_invocations += 1

    def finish(self) -> float:
        """Reject a callback that completed after the elapsed-time boundary."""
        elapsed = self.elapsed()
        if elapsed >= self.limits.maximum_elapsed_seconds:
            self._block("matched_time_budget_exhausted")
        return elapsed


type _Lane = Literal["local", "cloud"]


@dataclass(frozen=True, slots=True)
class _RunBinding:
    plan: MatchedComparisonPlan | None = None
    lane: _Lane | None = None
    calibrations: tuple[MatchedVariantCalibrationBundle, ...] = ()


@dataclass(frozen=True, slots=True)
class _RunObservations:
    pairs: tuple[MatchedExecutedPair, ...] = ()
    provider_count: int = 0
    judge_count: int = 0
    elapsed: float = 0.0


def _receipt(binding: _RunBinding, observed: _RunObservations, code: str | None) -> MatchedExecutionReceipt:
    blocker = _execution_blocker(code) if code is not None else None
    return MatchedExecutionReceipt(
        plan=binding.plan,
        lane=binding.lane,
        calibrations=binding.calibrations,
        pairs=observed.pairs,
        provider_invocation_count=observed.provider_count,
        judge_invocation_count=observed.judge_count,
        elapsed_seconds=observed.elapsed,
        status="completed" if code is None else "blocked",
        blocker=blocker,
    )


def _execution_blocker(code: str) -> PackageSafetyBlocker:
    return PackageSafetyBlocker(code=code, message="Matched execution requires complete bound observations.")


def _snapshot_executions(executions: tuple[MatchedCaseExecution, ...]) -> tuple[MatchedCaseExecution, ...]:
    """Retain admitted adapter references before any host callback can replace them."""

    def snapshot(item: MatchedVariantExecution) -> MatchedVariantExecution:
        return replace(
            item,
            additional_trials=tuple(
                MatchedTrialAdapters(trial.provider, trial.judge) for trial in item.additional_trials
            ),
        )

    return tuple(MatchedCaseExecution(snapshot(pair.baseline), snapshot(pair.candidate)) for pair in executions)


async def execute_matched_lane(
    plan: object, lane: str, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
) -> MatchedExecutionReceipt:
    """Preflight the complete ten-case batch, then observe bounded paired callbacks.

    This route observes one model lane. It does not grant cloud handoff, registry
    admission or promotion; the local-before-cloud feedback route is separate.
    """
    with yaml_parse_scope():
        return await _execute_matched_lane(plan, lane, calibrations, executions)


@dataclass(frozen=True, slots=True)
class _AdmittedBatch:
    plan: MatchedComparisonPlan
    lane: _Lane
    calibrations: tuple[MatchedVariantCalibrationBundle, ...]
    executions: tuple[MatchedCaseExecution, ...]


@dataclass(frozen=True, slots=True)
class _RunContext:
    batch: _AdmittedBatch
    specification: MatchedLaneSpec
    budget: _RuntimeBudget
    plan_digest: str

    def receipt(self, pairs: list[MatchedExecutedPair], code: str | None, elapsed: float) -> MatchedExecutionReceipt:
        binding = _RunBinding(self.batch.plan, self.batch.lane, self.batch.calibrations)
        observed = _RunObservations(
            tuple(pairs), self.budget.provider_invocations, self.budget.judge_invocations, elapsed
        )
        return _receipt(binding, observed, code)


async def _execute_matched_lane(
    plan: object, lane: str, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
) -> MatchedExecutionReceipt:
    admitted = _admit_execution(plan, lane, calibrations, executions)
    if isinstance(admitted, MatchedExecutionReceipt):
        return admitted
    specification = next(item for item in admitted.plan.lanes if item.lane == admitted.lane)
    budget = _RuntimeBudget(specification.budget, time.monotonic())
    return await _run_admitted_batch(_RunContext(admitted, specification, budget, admitted.plan.digest))


def _admit_execution(
    plan: object, lane: str, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
) -> _AdmittedBatch | MatchedExecutionReceipt:
    try:
        parsed = MatchedComparisonPlan.model_validate(plan)
        if lane not in ("local", "cloud"):
            raise ValueError("matched lane is undeclared")
        selected: _Lane = "local" if lane == "local" else "cloud"
        problem = preflight_matched_lane(parsed, selected, calibrations, executions)
        if problem is not None:
            return _receipt(_RunBinding(parsed, selected), _RunObservations(), problem.code)
        return _snapshot_admitted_batch(parsed, selected, executions, calibrations)
    except (TypeError, ValueError, ContractError):
        return _receipt(_RunBinding(), _RunObservations(), "invalid_matched_execution")


def _snapshot_admitted_batch(
    plan: MatchedComparisonPlan,
    lane: _Lane,
    executions: tuple[MatchedCaseExecution, ...],
    calibrations: tuple[object, object],
) -> _AdmittedBatch:
    retained = _snapshot_executions(executions)
    bundles = tuple(MatchedVariantCalibrationBundle.model_validate(item) for item in calibrations)
    return _AdmittedBatch(plan, lane, bundles, retained)


async def _run_admitted_batch(run: _RunContext) -> MatchedExecutionReceipt:
    pairs: list[MatchedExecutedPair] = []
    elapsed = 0.0
    for pair, index in _scheduled_trials(run):
        result = await _observe_pair(run, pair, index)
        if result.pair is None:
            return run.receipt(pairs, result.blocker, run.budget.elapsed())
        pairs.append(result.pair)
        elapsed = result.elapsed
    return run.receipt(pairs, None, elapsed)


def _scheduled_trials(run: _RunContext) -> Iterator[tuple[MatchedCaseExecution, int]]:
    for pair in run.batch.executions:
        for trial in range(run.specification.generator_parameters.trial_count):
            yield pair, trial


@dataclass(frozen=True, slots=True)
class _ObservedPair:
    pair: MatchedExecutedPair | None = None
    blocker: str | None = None
    elapsed: float = 0.0


@dataclass(frozen=True, slots=True)
class _ObservedVariant:
    request: ProviderExecutionRequest
    judgment: MatchedVariantJudgment
    result: EvaluationReceiptV2


async def _observe_pair(run: _RunContext, pair: MatchedCaseExecution, trial: int) -> _ObservedPair:
    left = await _observe_variant(run, pair.baseline, "baseline", trial)
    if isinstance(left, str):
        return _ObservedPair(blocker=left)
    right = await _observe_variant(run, pair.candidate, "candidate", trial)
    if isinstance(right, str):
        return _ObservedPair(blocker=right)
    settled = _settle_pair(run, pair)
    if isinstance(settled, str):
        return _ObservedPair(blocker=settled)
    return _ObservedPair(_paired_evidence(left, right, trial), elapsed=settled)


def _settle_pair(run: _RunContext, pair: MatchedCaseExecution) -> float | str:
    guard = _PluginGuard(pair.baseline)
    try:
        guard.check()
        guard = _PluginGuard(pair.candidate)
        guard.check()
        return run.budget.finish()
    except (AttributeError, TypeError, ValueError, ContractError):
        return _incomplete_code(run.budget, guard)


def _paired_evidence(left: _ObservedVariant, right: _ObservedVariant, trial: int) -> MatchedExecutedPair:
    return MatchedExecutedPair(
        case_id=left.request.case_id,
        trial_index=trial,
        baseline=left.judgment,
        candidate=right.judgment,
        baseline_evaluation=left.result,
        candidate_evaluation=right.result,
        baseline_input_sha256=left.request.input_sha256,
        candidate_input_sha256=right.request.input_sha256,
        baseline_request=left.request,
        candidate_request=right.request,
    )


async def _observe_variant(
    run: _RunContext, supplied: MatchedVariantExecution, variant: _VariantName, trial: int
) -> _ObservedVariant | str:
    item = _trial_item(run, supplied, variant, trial)
    guard = _PluginGuard(item)
    adapters = _wrap_trial_adapters(run, item, guard)
    result = await _evaluate_guarded_trial(run.budget, item, adapters, guard)
    judge = adapters[1]
    if result is None or result.status == "blocked" or not judge.dimensions.judgments:
        return _incomplete_code(run.budget, guard)
    return _ObservedVariant(item.request, judge.dimensions.judgments[0], result)


def _trial_item(
    run: _RunContext, supplied: MatchedVariantExecution, variant: _VariantName, trial: int
) -> MatchedVariantExecution:
    request_id, idempotency = matched_trial_identity(
        run.plan_digest, run.batch.lane, supplied.request.case_id, variant, trial
    )
    request_data = supplied.request.model_dump(mode="json")
    request_data.update(request_id=request_id, idempotency_key_sha256=idempotency)
    item = replace(supplied, request=ProviderExecutionRequest.model_validate(request_data))
    if trial:
        adapters = supplied.additional_trials[trial - 1]
        return replace(item, provider=adapters.provider, judge=adapters.judge)
    return item


type _TrialAdapters = tuple[_MatchedProvider, _MatchedJudge]


def _wrap_trial_adapters(run: _RunContext, item: MatchedVariantExecution, guard: _PluginGuard) -> _TrialAdapters:
    return (
        _MatchedProvider(item.provider, run.specification, run.budget, guard),
        _MatchedJudge(item.judge, run.batch.plan, run.specification, run.budget, guard),
    )


async def _evaluate_guarded_trial(
    budget: _RuntimeBudget, item: MatchedVariantExecution, adapters: _TrialAdapters, guard: _PluginGuard
) -> EvaluationReceiptV2 | None:
    try:
        guard.check()
        result = await _invoke_trial(item, adapters, guard)
        guard.check()
        budget.finish()
        return result
    except (AttributeError, TypeError, ValueError, ContractError):
        return None


async def _invoke_trial(
    item: MatchedVariantExecution, adapters: _TrialAdapters, guard: _PluginGuard
) -> EvaluationReceiptV2:
    provider, judge = adapters
    return await _execute_selected_case_with_judge(
        item.definition,
        item.request,
        item.inputs,
        cast(TextProviderAdapter, provider),
        cast(SelectedCaseJudgeAdapter, judge),
        guard.matches,
    )


def _incomplete_code(budget: _RuntimeBudget, guard: _PluginGuard) -> str:
    return budget.blocker_code or guard.blocker_code or "matched_execution_incomplete"
