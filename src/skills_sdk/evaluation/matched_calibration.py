"""Execute dimensional held-out calibration through existing guarded callbacks."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol, cast

from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
from skills_sdk.evaluation.observed_calibration import (
    CalibrationProbeExecution,
    CalibrationTrialAdapters,
    _capability_schedule_problem,
    _trial_schedule,
    execute_scorer_calibration,
)
from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt, _bind_dimension_result, _dimension_score
from skills_sdk.models.matched_comparison import MatchedComparisonRubric, MatchedVariantJudgment
from skills_sdk.models.observed_calibration import (
    CalibrationJudgeVerdict,
    ObservedCalibrationPlan,
    ObservedCalibrationReceipt,
)
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.models.scorer_quality import ScorerJudgeParameters


@dataclass(frozen=True, slots=True)
class DimensionalJudgeInput:
    """Actual provider output plus frozen rubric; held-out labels are never passed."""

    selected: SelectedCaseJudgeInput
    rubric: MatchedComparisonRubric


class DimensionalJudgeAdapter(Protocol):
    if TYPE_CHECKING:

        @property
        def identity(self) -> ProviderIdentityV2: ...

        @property
        def parameters(self) -> ScorerJudgeParameters: ...
    else:
        identity: ProviderIdentityV2
        parameters: ScorerJudgeParameters

    async def judge(self, inputs: DimensionalJudgeInput) -> object: ...

    async def cleanup(self) -> None: ...


class _DimensionalCalibrationJudge:
    def __init__(self, delegate: DimensionalJudgeAdapter, rubric: MatchedComparisonRubric) -> None:
        self.delegate = delegate
        self.rubric = rubric
        self.judgments: list[MatchedVariantJudgment] = []
        self.invocations = 0

    @property
    def identity(self) -> ProviderIdentityV2:
        return self.delegate.identity

    @property
    def parameters(self) -> ScorerJudgeParameters:
        return self.delegate.parameters

    async def judge(self, inputs: SelectedCaseJudgeInput) -> CalibrationJudgeVerdict:
        rubric = MatchedComparisonRubric.model_validate(self.rubric)
        callback = self.delegate.judge
        if not callable(callback):
            raise ValueError("dimensional judge callback is unavailable")
        self.invocations += 1
        raw = await callback(DimensionalJudgeInput(inputs, rubric))
        judgment = MatchedVariantJudgment.model_validate(raw)
        if MatchedComparisonRubric.model_validate(self.rubric) != rubric:
            raise ValueError("dimensional calibration rubric changed during invocation")
        score = _dimension_score(rubric, judgment)
        bound = _bind_dimension_result(rubric, judgment)
        self.judgments.append(bound)
        return CalibrationJudgeVerdict(evidence=bound.evidence, score=score)

    async def cleanup(self) -> None:
        cleanup: Callable[[], Awaitable[object]] = self.delegate.cleanup
        if await cleanup() is not None:
            raise ValueError("dimensional judge cleanup must resolve to None")


@dataclass(frozen=True, slots=True)
class _DimensionalBatch:
    plan: ObservedCalibrationPlan
    rubric: MatchedComparisonRubric
    wrappers: tuple[tuple[_DimensionalCalibrationJudge, ...], ...]
    executions: tuple[CalibrationProbeExecution, ...]


async def execute_matched_calibration(
    plan: object, rubric: object, executions: tuple[CalibrationProbeExecution, ...]
) -> MatchedCalibrationReceipt:
    """Observe dimensional callbacks and retain recomputable calibration evidence."""
    try:
        batch = _prepare_dimensional_batch(plan, rubric, executions)
    except (AttributeError, TypeError, ValueError):
        return _blocked_matched_calibration()
    observed = await execute_scorer_calibration(batch.plan, batch.executions)
    return _matched_calibration_result(batch, observed)


def _prepare_dimensional_batch(
    plan: object, rubric: object, executions: tuple[CalibrationProbeExecution, ...]
) -> _DimensionalBatch:
    parsed = ObservedCalibrationPlan.model_validate(plan)
    scoring = MatchedComparisonRubric.model_validate(rubric)
    if _capability_schedule_problem(parsed, executions) is not None:
        raise ValueError("dimensional calibration requires a bounded explicit batch")
    wrappers = tuple(_wrap_dimensional_trials(item, scoring) for item in executions)
    batch = tuple(_bind_dimensional_trials(item, group) for item, group in zip(executions, wrappers, strict=True))
    return _DimensionalBatch(parsed, scoring, wrappers, batch)


def _wrap_dimensional_trials(
    execution: CalibrationProbeExecution, rubric: MatchedComparisonRubric
) -> tuple[_DimensionalCalibrationJudge, ...]:
    return tuple(
        _DimensionalCalibrationJudge(cast(DimensionalJudgeAdapter, pair.judge), rubric)
        for pair in _trial_schedule(execution)
    )


def _bind_dimensional_trials(
    execution: CalibrationProbeExecution, group: tuple[_DimensionalCalibrationJudge, ...]
) -> CalibrationProbeExecution:
    trials = tuple(
        CalibrationTrialAdapters(pair.provider, wrapper)
        for pair, wrapper in zip(execution.trial_adapters, group[1:], strict=True)
    )
    return replace(execution, judge=group[0], trial_adapters=trials)


def _blocked_matched_calibration() -> MatchedCalibrationReceipt:
    return MatchedCalibrationReceipt(
        status="blocked",
        blocker=PackageSafetyBlocker(
            code="invalid_matched_calibration", message="Matched calibration requires bound dimensional inputs."
        ),
    )


def _matched_calibration_result(
    batch: _DimensionalBatch, observed: ObservedCalibrationReceipt
) -> MatchedCalibrationReceipt:
    judgments = _retained_dimensional_judgments(batch)
    return MatchedCalibrationReceipt(
        rubric=batch.rubric,
        calibration=observed,
        judgments=judgments[: len(observed.results)],
        status=observed.status,
        blocker=observed.blocker,
    )


def _retained_dimensional_judgments(batch: _DimensionalBatch) -> tuple[MatchedVariantJudgment, ...]:
    return tuple(judgment for group in batch.wrappers for wrapper in group for judgment in wrapper.judgments)
