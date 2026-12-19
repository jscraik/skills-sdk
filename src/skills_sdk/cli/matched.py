"""Calibration and matched evidence routes with explicit offline execution."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

if TYPE_CHECKING:
    from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
    from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution
    from skills_sdk.evaluation.selected_case import SelectedCaseDefinition, SuppliedTextProviderAdapter
    from skills_sdk.models.matched_comparison import MatchedPairAssessment
    from skills_sdk.models.matched_handoff import MatchedCloudHandoff
    from skills_sdk.models.observed_calibration import (
        CalibrationJudgeVerdict,
        ObservedCalibrationPlan,
        ObservedCalibrationReceipt,
    )
    from skills_sdk.models.provider import ProviderIdentityV2
    from skills_sdk.models.scorer_quality import ScorerJudgeParameters
    from skills_sdk.providers.types import CompleteTextProviderAdapter

_MAX_MATCHED_CONTEXT_BYTES = 16 * 1_048_576


def add_parsers(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Expose non-executing evidence routes separately from adapter execution."""
    from skills_sdk.cli.matched_offline import add_parsers as add_offline_parsers

    add_observed_calibration_parser(commands)
    add_offline_parsers(commands)
    for name, help_text in (
        ("matched-assessment", "assess supplied paired judgments without model execution"),
        ("matched-handoff", "prepare cloud handoff from qualified local execution evidence"),
    ):
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument("--input", type=Path, required=True)
        parser.add_argument("--json", action="store_true", dest="json_output")
        parser.add_argument("--robot", action="store_true")


def _read(arguments: argparse.Namespace, read_input: Callable[[Path], bytes], pairs: Callable[..., object]) -> object:
    from skills_sdk.core.errors import ContractError

    fields = {"plan", "lane", "baseline", "candidate"}
    if arguments.eval_command == "matched-handoff":
        fields = {"local", "cloud_plan"}
    try:
        raw = json.loads(read_input(arguments.input).decode("utf-8"), object_pairs_hook=pairs)
        if not isinstance(raw, dict) or set(raw) != fields:
            return None
        return raw
    except (ContractError, OSError, RecursionError, TypeError, ValueError):
        return None


def run(arguments: argparse.Namespace, read_input: Callable[[Path], bytes], pairs: Callable[..., object]) -> int:
    """Return versioned evidence or a typed blocker without discovering adapters."""
    raw = _read(arguments, read_input, pairs)
    data = raw if isinstance(raw, dict) else {}
    receipt = _evaluate_supplied_evidence(arguments.eval_command, data)
    if arguments.json_output:
        print(json.dumps(receipt.model_dump(mode="json"), sort_keys=True))
    else:
        _print_matched_evidence(arguments.eval_command, receipt)
    return 0 if receipt.status in ("ready", "assessed") else 2


def _evaluate_supplied_evidence(command: str, data: dict[str, object]) -> MatchedCloudHandoff | MatchedPairAssessment:
    from skills_sdk.evaluation import assess_matched_pair, prepare_matched_cloud_handoff

    if command == "matched-handoff":
        return prepare_matched_cloud_handoff(data.get("local"), data.get("cloud_plan"))
    lane = cast(Literal["local", "cloud"], data.get("lane"))
    return assess_matched_pair(data.get("plan"), lane, data.get("baseline"), data.get("candidate"))


def _print_matched_evidence(command: str, receipt: MatchedCloudHandoff | MatchedPairAssessment) -> None:
    print(f"{command}: {receipt.status} (supplied evidence; no model execution)")
    if receipt.blocker is not None:
        print(f"  {receipt.blocker.code}: {receipt.blocker.message}")
    decision = getattr(receipt, "decision", None)
    if decision is not None:
        print(f"  decision: {decision}")


def run_evidence(arguments: argparse.Namespace, read_input: Callable[..., bytes], pairs: Callable[..., object]) -> int:
    """Dispatch explicit evidence lanes without enlarging the main CLI module."""
    if arguments.eval_command == "observed-calibration":
        return run_observed_calibration(arguments, read_input, pairs)
    read_input = partial(read_input, max_bytes=_MAX_MATCHED_CONTEXT_BYTES)
    if arguments.eval_command not in {"matched-assessment", "matched-handoff"}:
        from skills_sdk.cli.matched_offline import run as run_offline

        return run_offline(arguments, read_input, pairs)
    return run(arguments, read_input, pairs)


@dataclass(frozen=True, slots=True)
class _SuppliedNumericJudge:
    """Invoke a retained fixture verdict; never claim external judge authenticity."""

    identity: ProviderIdentityV2
    parameters: ScorerJudgeParameters
    verdict: CalibrationJudgeVerdict

    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        """Return supplied numeric evidence for the executor's binding checks."""
        del inputs
        return self.verdict

    async def cleanup(self) -> None:
        """The controlled adapter owns no external resources."""


def add_observed_calibration_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register a separate route without changing read-only calibration v1."""
    parser = commands.add_parser("observed-calibration", help="invoke controlled offline calibration adapters")
    parser.add_argument("package_root", type=Path)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--host-input", type=Path, required=True)
    parser.add_argument("--adapter-mode", choices=("supplied-offline",), required=True)
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--robot", action="store_true")


def _calibration_object(value: object, fields: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("invalid offline calibration input")
    return value


_CALIBRATION_PROBE_FIELDS = {"case_id", "mode", "request", "input_payload", "safety_evidence", "provider", "judge"}


def _execution(arguments: argparse.Namespace, raw: object) -> CalibrationProbeExecution:
    from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution
    from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
    from skills_sdk.models.provider_execution import ProviderExecutionRequest
    from skills_sdk.providers import JsonValue

    item = _calibration_object(raw, _CALIBRATION_PROBE_FIELDS)
    definition = _calibration_case(arguments, item)
    provider_fields, judge_fields = _calibration_adapter_fields(item)
    request = ProviderExecutionRequest.model_validate(item["request"])
    inputs = SelectedCaseExecutionInput(cast(JsonValue, item["input_payload"]), item["safety_evidence"])
    provider = _supplied_provider(provider_fields)
    return CalibrationProbeExecution(definition, request, inputs, provider, _supplied_judge(judge_fields))


def _calibration_case(arguments: argparse.Namespace, item: dict[str, object]) -> SelectedCaseDefinition:
    from skills_sdk.evaluation import load_selected_case

    case_id, mode = item["case_id"], item["mode"]
    if not isinstance(case_id, str) or mode not in {"smoke", "release"}:
        raise ValueError("invalid selected calibration case")
    return load_selected_case(
        arguments.package_root,
        source_revision=arguments.source_revision,
        case_id=case_id,
        mode="smoke" if mode == "smoke" else "release",
    )


def _calibration_adapter_fields(item: dict[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    provider = _calibration_object(item["provider"], {"descriptor", "output_text", "evidence_refs"})
    if not isinstance(provider["output_text"], str) or not isinstance(provider["evidence_refs"], list):
        raise ValueError("invalid supplied provider")
    judge = _calibration_object(item["judge"], {"identity", "parameters", "verdict"})
    return provider, judge


def _supplied_provider(data: dict[str, object]) -> CompleteTextProviderAdapter:
    from skills_sdk.evaluation import SuppliedTextProviderAdapter
    from skills_sdk.models.provider_call import TextProviderAdapterDescriptor

    descriptor = TextProviderAdapterDescriptor.model_validate(data["descriptor"])
    adapter = SuppliedTextProviderAdapter(
        descriptor, cast(str, data["output_text"]), tuple(cast(list[str], data["evidence_refs"]))
    )
    return cast("CompleteTextProviderAdapter", adapter)


def _supplied_judge(data: dict[str, object]) -> _SuppliedNumericJudge:
    from skills_sdk.models.observed_calibration import CalibrationJudgeVerdict
    from skills_sdk.models.provider import ProviderIdentityV2
    from skills_sdk.models.scorer_quality import ScorerJudgeParameters

    return _SuppliedNumericJudge(
        ProviderIdentityV2.model_validate(data["identity"]),
        ScorerJudgeParameters.model_validate(data["parameters"]),
        CalibrationJudgeVerdict.model_validate(data["verdict"]),
    )


type _InputReader = Callable[[Path], bytes]
type _PairHook = Callable[..., object]


def run_observed_calibration(arguments: argparse.Namespace, read_input: _InputReader, pairs: _PairHook) -> int:
    """Read bounded no-follow JSON and invoke only controlled supplied adapters."""
    import asyncio

    from skills_sdk.core.errors import ContractError
    from skills_sdk.evaluation.observed_calibration import execute_scorer_calibration

    try:
        plan, executions = _read_calibration_batch(arguments, read_input(arguments.host_input), pairs)
        receipt = asyncio.run(execute_scorer_calibration(plan, executions))
    except (ContractError, OSError, RecursionError, TypeError, ValueError):
        receipt = asyncio.run(execute_scorer_calibration(None, ()))
    _emit_calibration(receipt, arguments.json_output)
    return 0 if receipt.status == "pass" else 2


def _read_calibration_batch(
    arguments: argparse.Namespace, payload: bytes, pairs: Callable[..., object]
) -> tuple[ObservedCalibrationPlan, tuple[CalibrationProbeExecution, ...]]:
    from skills_sdk.models.observed_calibration import ObservedCalibrationPlan

    data = _calibration_object(json.loads(payload.decode("utf-8"), object_pairs_hook=pairs), {"plan", "executions"})
    if not isinstance(data["executions"], list) or not 2 <= len(data["executions"]) <= 64:
        raise ValueError("invalid calibration batch")
    plan = ObservedCalibrationPlan.model_validate(data["plan"])
    executions = tuple(_execution(arguments, item) for item in data["executions"])
    count = plan.parameters.trial_count
    return plan, tuple(_repeat_calibration_probe(item, count) for item in executions)


def _repeat_calibration_probe(item: CalibrationProbeExecution, count: int) -> CalibrationProbeExecution:
    from skills_sdk.evaluation.observed_calibration import CalibrationTrialAdapters

    provider = cast("SuppliedTextProviderAdapter", item.provider)
    judge = cast(_SuppliedNumericJudge, item.judge)
    trials = tuple(
        CalibrationTrialAdapters(cast("CompleteTextProviderAdapter", replace(provider)), replace(judge))
        for _ in range(count - 1)
    )
    return replace(item, trial_adapters=trials)


def _emit_calibration(receipt: ObservedCalibrationReceipt, json_output: bool) -> None:
    if json_output:
        print(json.dumps(receipt.model_dump(mode="json"), sort_keys=True))
        return
    print(f"observed-calibration: {receipt.status} (supplied-offline; no external authenticity)")
    print(f"  observed judge invocations: {receipt.judge_invocation_count}")
    if receipt.blocker is not None:
        print(f"  {receipt.blocker.code}: {receipt.blocker.message}")
