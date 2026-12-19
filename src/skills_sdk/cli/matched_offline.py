"""Explicit supplied-offline capabilities for guarded matched execution."""

from __future__ import annotations

import argparse
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from skills_sdk.cli.matched_fixtures import _batch, _object, _variant
from skills_sdk.cli.matched_fixtures import _FixtureJudge as _FixtureJudge
from skills_sdk.cli.matched_fixtures import _FixtureProvider as _FixtureProvider

if TYPE_CHECKING:
    from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeAdapter
    from skills_sdk.evaluation.matched_admission import (
        MatchedCaseExecution,
        MatchedProviderAdapter,
        MatchedVariantExecution,
    )
    from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution, CalibrationTrialAdapters
    from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt
    from skills_sdk.models.matched_execution import MatchedExecutionReceipt
    from skills_sdk.models.matched_feedback import MatchedCloudRegressionReceipt, MatchedRegressionReceipt
    from skills_sdk.models.matched_handoff import MatchedCloudExecutionReceipt
    from skills_sdk.models.safety import PackageSafetyBlocker


type _OfflineReceipt = (
    MatchedCalibrationReceipt
    | MatchedExecutionReceipt
    | MatchedCloudExecutionReceipt
    | MatchedCloudRegressionReceipt
    | MatchedRegressionReceipt
)
type _FeedbackService = Callable[
    [object, tuple[object, ...], object, tuple[object, object], tuple[MatchedCaseExecution, ...]],
    Awaitable[MatchedCloudRegressionReceipt | MatchedRegressionReceipt],
]
_FEEDBACK_COMMANDS = frozenset({"matched-regression", "matched-cloud-regression"})
_NULL_CALIBRATION = None, None


def add_parsers(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Require an explicit offline mode for every callback execution route."""
    for name in (
        "matched-calibration",
        "matched-local",
        "matched-cloud",
        "matched-regression",
        "matched-cloud-regression",
    ):
        parser = commands.add_parser(name, help="execute guarded supplied-offline matched callbacks")
        parser.add_argument("--input", type=Path, required=True)
        parser.add_argument("--adapter-mode", choices=("supplied-offline",), required=True)
        parser.add_argument("--json", action="store_true", dest="json_output")
        parser.add_argument("--robot", action="store_true")


async def _execute(command: str, raw: object) -> _OfflineReceipt:
    """Validate supplied fixtures and dispatch the requested matched evaluation."""
    if command == "matched-calibration":
        return await _execute_calibration(raw)
    data = _execution_mapping(command, raw)
    calibrations = _calibration_pair(data["calibrations"])
    batch = _batch(data["executions"])
    if "profiles" in data:
        batch = _profiled_batch(command, batch, data)
    return await _dispatch_execution(command, data, calibrations, batch)


def _execution_mapping(command: str, raw: object) -> dict[str, object]:
    fields = {"calibrations", "executions", "handoff" if command == "matched-cloud" else "plan"}
    if command in _FEEDBACK_COMMANDS:
        fields.update(("initial", "assignments"))
    if type(raw) is dict and "profiles" in raw:
        fields.add("profiles")
    return _object(raw, fields)


def _calibration_pair(raw: object) -> tuple[object, object]:
    if not isinstance(raw, list) or len(raw) != 2:
        raise ValueError("both offline calibration receipts are required")
    return raw[0], raw[1]


def _profiled_batch(
    command: str, batch: tuple[MatchedCaseExecution, ...], data: dict[str, object]
) -> tuple[MatchedCaseExecution, ...]:
    from skills_sdk.cli.matched_profiles import _profile_batch
    from skills_sdk.models.matched_handoff import MatchedCloudHandoff

    plan = (
        MatchedCloudHandoff.model_validate(data["handoff"]).cloud_plan if command == "matched-cloud" else data["plan"]
    )
    return _profile_batch(batch, plan, data["profiles"])


async def _dispatch_execution(
    command: str, data: dict[str, object], calibrations: tuple[object, object], batch: tuple[MatchedCaseExecution, ...]
) -> _OfflineReceipt:
    from skills_sdk.evaluation import execute_matched_cloud, execute_matched_lane

    if command == "matched-cloud":
        return await execute_matched_cloud(data["handoff"], calibrations, batch)
    if command in _FEEDBACK_COMMANDS:
        assignments = _feedback_assignments(data["assignments"])
        service = _feedback_service(command)
        return await service(data["initial"], assignments, data["plan"], calibrations, batch)
    return await execute_matched_lane(data["plan"], "local", calibrations, batch)


def _feedback_assignments(raw: object) -> tuple[object, ...]:
    if not isinstance(raw, list) or len(raw) > 10:
        raise ValueError("offline feedback ownership is invalid")
    return tuple(raw)


def _feedback_service(command: str) -> _FeedbackService:
    from skills_sdk.evaluation import execute_matched_cloud_regression, execute_matched_regression

    return execute_matched_regression if command == "matched-regression" else execute_matched_cloud_regression


async def _execute_calibration(raw: object) -> MatchedCalibrationReceipt:
    from skills_sdk.evaluation import execute_matched_calibration
    from skills_sdk.models.observed_calibration import ObservedCalibrationPlan

    data = _calibration_mapping(raw)
    plan = ObservedCalibrationPlan.model_validate(data["plan"])
    variants = tuple(_variant(item) for item in cast(list[object], data["executions"]))
    frames = tuple(_calibration_frame(item, plan.parameters.trial_count) for item in variants)
    if "profiles" in data:
        frames = _profiled_calibration(frames, data)
    return await execute_matched_calibration(plan, data["rubric"], frames)


def _calibration_mapping(raw: object) -> dict[str, object]:
    fields = {"plan", "rubric", "executions"}
    if type(raw) is dict and "profiles" in raw:
        fields.update(("profiles", "profile_plan"))
    data = _object(raw, fields)
    executions = data["executions"]
    if not isinstance(executions, list) or not 2 <= len(executions) <= 64:
        raise ValueError("offline matched calibration requires bounded probes")
    return data


def _calibration_frame(item: MatchedVariantExecution, trial_count: int) -> CalibrationProbeExecution:
    from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution

    judge = cast("SelectedCaseJudgeAdapter", item.judge)
    trials = tuple(_fresh_calibration_trial(item) for _ in range(trial_count - 1))
    return CalibrationProbeExecution(item.definition, item.request, item.inputs, item.provider, judge, trials)


def _fresh_calibration_trial(item: MatchedVariantExecution) -> CalibrationTrialAdapters:
    from skills_sdk.evaluation.observed_calibration import CalibrationTrialAdapters

    provider = replace(cast("_FixtureProvider", item.provider))
    judge = replace(cast("_FixtureJudge", item.judge))
    return CalibrationTrialAdapters(cast("MatchedProviderAdapter", provider), cast("SelectedCaseJudgeAdapter", judge))


def _profiled_calibration(
    frames: tuple[CalibrationProbeExecution, ...], data: dict[str, object]
) -> tuple[CalibrationProbeExecution, ...]:
    from skills_sdk.cli.matched_profiles import _profile_calibration

    return _profile_calibration(frames, data["profile_plan"], data["profiles"])


async def _invalid(command: str) -> _OfflineReceipt:
    from skills_sdk.evaluation import execute_matched_calibration, execute_matched_cloud, execute_matched_lane

    if command == "matched-calibration":
        return await execute_matched_calibration(None, None, ())
    if command == "matched-cloud":
        return await execute_matched_cloud(None, _NULL_CALIBRATION, ())
    if command in _FEEDBACK_COMMANDS:
        return await _feedback_service(command)(None, (), None, _NULL_CALIBRATION, ())
    return await execute_matched_lane(None, "local", _NULL_CALIBRATION, ())


def run(arguments: argparse.Namespace, read_input: Callable[[Path], bytes], pairs: Callable[..., object]) -> int:
    """Observe supplied-offline callbacks and emit the service's portable receipt."""
    import asyncio

    from skills_sdk.core.errors import ContractError

    try:
        raw = json.loads(read_input(arguments.input).decode("utf-8"), object_pairs_hook=pairs)
        receipt = asyncio.run(_execute(arguments.eval_command, raw))
    except (ContractError, OSError, RecursionError, TypeError, ValueError):
        receipt = asyncio.run(_invalid(arguments.eval_command))
    _emit(arguments, receipt)
    return 0 if receipt.status in {"pass", "completed", "closed"} else 2


def _emit(arguments: argparse.Namespace, receipt: _OfflineReceipt) -> None:
    if arguments.json_output:
        print(json.dumps(receipt.model_dump(mode="json"), sort_keys=True))
        return
    print(f"{arguments.eval_command}: {receipt.status} (supplied-offline callbacks; no external authenticity)")
    blocker = _receipt_blocker(receipt)
    if blocker is not None:
        print(f"  {blocker.code}: {blocker.message}")


def _receipt_blocker(receipt: _OfflineReceipt) -> PackageSafetyBlocker | None:
    blocker = getattr(receipt, "blocker", None)
    if blocker is None:
        blocker = getattr(getattr(receipt, "execution", None), "blocker", None)
    if blocker is None:
        blocker = getattr(getattr(receipt, "feedback", None), "blocker", None)
    return blocker
