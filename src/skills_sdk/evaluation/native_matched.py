"""Observe native dimensional callbacks and assess already supplied matched pairs."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, cast

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.live_selected_case import _judge_bindings
from skills_sdk.evaluation.matched_calibration import DimensionalJudgeAdapter, _DimensionalCalibrationJudge
from skills_sdk.evaluation.observed_calibration import (
    CalibrationProbeExecution,
    _CalibrationJudge,
    _preflight,
    execute_native_calibration,
)
from skills_sdk.models.matched_comparison import (
    MatchedComparisonRubric,
    _assessed_pair_evidence,
    _require_comparison_lane,
)
from skills_sdk.models.native_matched import (
    NativeMatchedCalibrationReceipt,
    NativeMatchedComparisonPlan,
    NativeMatchedPairAssessment,
    NativeMatchedVariantCalibrationBundle,
)
from skills_sdk.models.observed_calibration import NativeCalibrationPlan, NativeCalibrationReceipt
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.providers.call import _read_adapter
from skills_sdk.providers.codex_judge import CodexCalibrationJudgeAdapter, CodexJudgeAdapter


async def _admit_native_dimensions(
    plan: NativeCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]
) -> None:
    """Admit every original source and capability before wrappers hide ownership."""
    if _preflight(plan, executions) is not None:
        raise ValueError("native dimensional calibration requires a safe complete batch")
    for probe, item in zip(plan.probes, executions, strict=True):
        await _read_adapter(item.provider, item.request)
        await _admit_dimensional_judge(item)
        if await _judge_bindings(_CalibrationJudge(item.judge, plan, probe, 0)) is None:
            raise ValueError("native dimensional judge identity or settings drifted")


async def _admit_dimensional_judge(item: CalibrationProbeExecution) -> None:
    if isinstance(item.judge, (CodexJudgeAdapter, CodexCalibrationJudgeAdapter)):
        raise ValueError("native scalar adapters cannot supply dimensional judgments")
    if await _judge_bindings(item.judge) is None:
        raise ValueError("native dimensional callback is unavailable")


@dataclass(frozen=True, slots=True)
class _NativeMatchedBatch:
    plan: NativeCalibrationPlan
    rubric: MatchedComparisonRubric
    executions: tuple[CalibrationProbeExecution, ...]
    judges: tuple[_DimensionalCalibrationJudge, ...]


async def _prepare_native_matched_batch(
    plan: object, rubric: object, executions: tuple[CalibrationProbeExecution, ...]
) -> _NativeMatchedBatch:
    parsed = NativeCalibrationPlan.model_validate(plan)
    scoring = MatchedComparisonRubric.model_validate(rubric)
    if parsed.rubric_sha256 != canonical_json_sha256(scoring.model_dump(mode="json")):
        raise ValueError("native dimensional rubric differs from the frozen identity")
    await _admit_native_dimensions(parsed, executions)
    wrappers = tuple(
        _DimensionalCalibrationJudge(cast(DimensionalJudgeAdapter, item.judge), scoring) for item in executions
    )
    batch = tuple(replace(item, judge=wrapper) for item, wrapper in zip(executions, wrappers, strict=True))
    return _NativeMatchedBatch(parsed, scoring, batch, wrappers)


async def execute_native_matched_calibration(
    plan: object, rubric: object, executions: tuple[CalibrationProbeExecution, ...]
) -> NativeMatchedCalibrationReceipt:
    """Retain native dimensional observations through existing guarded execution."""
    try:
        batch = await _prepare_native_matched_batch(plan, rubric, executions)
    except (AttributeError, TypeError, ValueError, ContractError):
        return _blocked_native_matched_calibration()
    observed = await execute_native_calibration(batch.plan, batch.executions)
    return _retain_native_dimensions(batch, observed)


def _blocked_native_matched_calibration() -> NativeMatchedCalibrationReceipt:
    return NativeMatchedCalibrationReceipt(
        status="blocked",
        blocker=PackageSafetyBlocker(
            code="invalid_matched_calibration", message="Native calibration requires bound dimensional inputs."
        ),
    )


def _retain_native_dimensions(
    batch: _NativeMatchedBatch, receipt: NativeCalibrationReceipt
) -> NativeMatchedCalibrationReceipt:
    observed = _retain_judge_invocation_count(receipt, batch.judges)
    judgments = tuple(judgment for wrapper in batch.judges for judgment in wrapper.judgments)
    return NativeMatchedCalibrationReceipt(
        rubric=batch.rubric,
        calibration=observed,
        judgments=judgments[: len(observed.results)],
        status=observed.status,
        blocker=observed.blocker,
    )


def _retain_judge_invocation_count(
    observed: NativeCalibrationReceipt, wrappers: tuple[_DimensionalCalibrationJudge, ...]
) -> NativeCalibrationReceipt:
    invocation_count = sum(wrapper.invocations for wrapper in wrappers)
    return NativeCalibrationReceipt.model_validate(
        observed.model_copy(
            update={
                "judge_invocation_count": invocation_count,
                "judge_execution_performed": invocation_count > 0,
            }
        )
    )


def assess_native_matched_pair(
    plan: object,
    lane: Literal["local", "cloud"],
    calibrations: tuple[object, object],
    baseline: object,
    candidate: object,
) -> NativeMatchedPairAssessment:
    parsed, selected_lane = None, None
    try:
        selected_lane = _require_comparison_lane(lane)
        parsed = NativeMatchedComparisonPlan.model_validate(plan)
        return _assessed_native_pair(parsed, selected_lane, calibrations, (baseline, candidate))
    except (TypeError, ValueError):
        return _blocked_native_matched_pair(parsed, selected_lane)


def _blocked_native_matched_pair(
    plan: NativeMatchedComparisonPlan | None, lane: Literal["local", "cloud"] | None
) -> NativeMatchedPairAssessment:
    return NativeMatchedPairAssessment(
        plan=plan,
        lane=lane,
        status="blocked",
        blocker=PackageSafetyBlocker(
            code="invalid_matched_judgments", message="Native comparison requires complete bound evidence."
        ),
    )


def _assessed_native_pair(
    plan: NativeMatchedComparisonPlan,
    lane: Literal["local", "cloud"],
    calibrations: tuple[object, object],
    judgments: tuple[object, object],
) -> NativeMatchedPairAssessment:
    bundles = cast(tuple[NativeMatchedVariantCalibrationBundle, ...], calibrations)
    evidence = _assessed_pair_evidence(plan, lane, judgments)
    return NativeMatchedPairAssessment(plan=plan, lane=lane, status="assessed", calibrations=bundles, **evidence)
