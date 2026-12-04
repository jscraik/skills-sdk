"""Run package-local evaluation lanes with their own evidence contracts."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pydantic import ValidationError

from skills_sdk.cli._quality_commands import _JSONReader, _ReceiptPrinter
from skills_sdk.cli.display import print_human

if TYPE_CHECKING:
    from skills_sdk.evaluation.selected_case import SelectedCaseDefinition
    from skills_sdk.models.advisory import FMAdvisoryRequest, FMAdvisoryResult
    from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
    from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
    from skills_sdk.providers import TextProviderAdapter


def _run_local_evaluation(arguments: argparse.Namespace, read_json: _JSONReader, emit: _ReceiptPrinter) -> int:
    """Dispatch the assessment and selected-case commands."""
    command = arguments.eval_command
    if command == "selected-case":
        return _run_selected_case(arguments, read_json, emit)
    if command == "scenario-coverage":
        result = _scenario_coverage(arguments, read_json)
    elif command == "scenario-quality":
        result = _scenario_quality(arguments)
    else:
        result = _scorer_assessment(arguments)
    emit(command, result, json_output=arguments.json_output)
    return 0 if result.status == "pass" else 2


def _scenario_coverage(arguments: argparse.Namespace, read_json: _JSONReader) -> Any:
    from skills_sdk.evaluation import assess_scenario_coverage

    try:
        plan = read_json(arguments.coverage_plan)
    except (OSError, ValueError, RecursionError):
        plan = None
    return assess_scenario_coverage(
        arguments.package_root,
        source_revision=arguments.source_revision,
        scenario_set_id=arguments.scenario_set,
        coverage_plan=plan,
    )


def _scenario_quality(arguments: argparse.Namespace) -> Any:
    from skills_sdk.evaluation import assess_scenario_quality

    return assess_scenario_quality(
        arguments.package_root,
        source_revision=arguments.source_revision or "",
        scenario_set_id=arguments.scenario_set,
        contract_version=arguments.contract_version,
    )


def _scorer_assessment(arguments: argparse.Namespace) -> Any:
    from skills_sdk.evaluation import assess_scorer_calibration, assess_scorer_quality

    assessor = assess_scorer_quality if arguments.eval_command == "scorer-quality" else assess_scorer_calibration
    return assessor(arguments.package_root, source_revision=arguments.source_revision)


_HOST_FIELDS = frozenset({"request", "input_payload", "adapter", "assertion_evidence", "safety_evidence"})


def _selected_case_host_input(path: Path, read_json: _JSONReader) -> dict[str, object]:
    payload = read_json(path)
    if not isinstance(payload, dict) or set(payload) - _HOST_FIELDS:
        raise ValueError("invalid selected-case host input")
    return payload


def _supplied_adapter(payload: object) -> TextProviderAdapter | None:
    """Construct a supplied text adapter from a closed input object."""
    if payload is None:
        return None
    if not isinstance(payload, dict) or set(payload) != {"descriptor", "evidence_refs", "output_text"}:
        raise ValueError("invalid supplied adapter")
    return _text_adapter(payload)


def _text_adapter(payload: dict[str, Any]) -> TextProviderAdapter:
    from skills_sdk.evaluation import SuppliedTextProviderAdapter
    from skills_sdk.models.provider_call import TextProviderAdapterDescriptor

    output_text, evidence_refs = payload["output_text"], payload["evidence_refs"]
    if not isinstance(output_text, str) or not isinstance(evidence_refs, list):
        raise ValueError("invalid supplied adapter")
    return SuppliedTextProviderAdapter(
        descriptor=TextProviderAdapterDescriptor.model_validate(payload["descriptor"]),
        text=output_text,
        evidence_refs=tuple(evidence_refs),
    )


def _load_target(arguments: argparse.Namespace) -> SelectedCaseDefinition:
    from skills_sdk.evaluation import load_selected_case

    return load_selected_case(
        arguments.package_root,
        source_revision=arguments.source_revision,
        case_id=arguments.case_id,
        mode=arguments.mode,
    )


def _evaluate_selected_case(arguments: argparse.Namespace, read_json: _JSONReader) -> EvaluationReceiptV2:
    from skills_sdk.evaluation import execute_selected_case
    from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
    from skills_sdk.models.provider_execution import ProviderExecutionRequest
    from skills_sdk.providers import JsonValue

    definition = _load_target(arguments)
    payload = _selected_case_host_input(arguments.host_input, read_json)
    request = ProviderExecutionRequest.model_validate(payload.get("request"))
    adapter = _supplied_adapter(payload.get("adapter"))
    evidence = _judge_evidence(payload.get("assertion_evidence"))
    inputs = SelectedCaseExecutionInput(cast(JsonValue, payload.get("input_payload")), payload.get("safety_evidence"))
    return asyncio.run(execute_selected_case(definition, request, inputs, adapter, evidence))


def _judge_evidence(payload: object) -> SelectedCaseJudgeEvidence | None:
    from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence

    return None if payload is None else SelectedCaseJudgeEvidence.model_validate(payload)


def _run_selected_case(arguments: argparse.Namespace, read_json: _JSONReader, emit: _ReceiptPrinter) -> int:
    from pydantic import ValidationError

    from skills_sdk.core.errors import ContractError

    try:
        receipt = _evaluate_selected_case(arguments, read_json)
    except ContractError as exc:
        return _selected_case_blocker(exc.code, exc.message, json_output=arguments.json_output)
    except (OSError, RecursionError, UnicodeDecodeError, ValueError, ValidationError):
        return _invalid_selected_case(arguments.json_output)
    emit("selected-case", receipt, json_output=arguments.json_output)
    return 0 if receipt.status == "pass" else 2


def _invalid_selected_case(json_output: bool) -> int:
    return _selected_case_blocker(
        "invalid_selected_case_input", "selected-case host input failed validation", json_output=json_output
    )


def _selected_case_blocker(code: str, message: str, *, json_output: bool) -> int:
    from skills_sdk.models.packaging import PackageReceiptBlocker

    blocker = PackageReceiptBlocker(code=code, message=message)
    if json_output:
        print(json.dumps(blocker.model_dump(mode="json"), sort_keys=True))
    else:
        print_human("selected-case: blocked")
        print_human(f"  {blocker.code}: {blocker.message}")
    return 2


def add_fm_advisory_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register explicit invocation; no validation or release route enables it."""
    parser = commands.add_parser("advise-fm", help="optional Apple on-device advisory; never SDK acceptance")
    parser.add_argument("--request", type=Path, required=True, help="explicit fm-advisory-request/v1 JSON snapshot")
    parser.add_argument("--timeout-seconds", type=float, default=30.0)
    parser.add_argument("--json", action="store_true", dest="json_output")


def _unique_advisory_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate advisory request member")
        result[key] = value
    return result


def run_fm_advisory(arguments: argparse.Namespace, read_context: Callable[[Path], bytes]) -> int:
    """Run optional advisory independently of validation and acceptance."""
    from skills_sdk.providers.fm_advisory import advise_with_fm

    try:
        request = _advisory_request(read_context(arguments.request))
        result = asyncio.run(advise_with_fm(request, timeout_seconds=arguments.timeout_seconds))
    except (OSError, ValueError, ValidationError, UnicodeError, RecursionError):
        _print_advisory_error(arguments.json_output)
        return 2
    _print_advisory_result(result, arguments.json_output)
    return _advisory_exit_code(result)


def _advisory_request(payload: bytes) -> FMAdvisoryRequest:
    from skills_sdk.models.advisory import FMAdvisoryRequest

    if len(payload) > 16384:
        raise ValueError("advisory input limit")
    return FMAdvisoryRequest.model_validate(json.loads(payload, object_pairs_hook=_unique_advisory_members))


def _advisory_exit_code(result: FMAdvisoryResult) -> int:
    if result.status == "unavailable":
        return 3
    return 2 if result.status == "error" else 0


def _print_advisory_error(json_output: bool) -> None:
    if json_output:
        payload = {"error": "invalid_advisory_request", "advisory_only": True, "acceptance_authorized": False}
        print(json.dumps(payload, sort_keys=True))
    else:
        print("advise-fm: invalid request (no SDK acceptance decision)")


def _print_advisory_result(result: FMAdvisoryResult, json_output: bool) -> None:
    if json_output:
        print(result.model_dump_json())
        return
    detail = result.judgement or result.reason
    print(f"advise-fm: {result.status} ({detail}); advisory only")
    if result.explanation:
        print(f"  {result.explanation}")
    if result.missing_context_ids:
        print(f"  Missing context: {', '.join(result.missing_context_ids)}")
