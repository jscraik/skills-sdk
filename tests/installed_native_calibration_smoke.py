"""Installed native calibration using controlled executables and synthetic source."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping, _fixture_text

import skills_sdk
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import (
    CalibrationProbeExecution,
    SelectedCaseDefinition,
    SuppliedTextProviderAdapter,
    execute_native_calibration,
    load_selected_case,
)
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models import NativeCalibrationPlan, NativeCalibrationReceipt
from skills_sdk.models.pre_execution_safety import PreExecutionSafetyEvidence
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import JsonValue
from skills_sdk.providers.codex_judge import CodexCalibrationJudgeAdapter, CodexJudgeAdapter, CodexJudgeSettings

type RetainResult = Callable[[str, bytes], Awaitable[None]]


def prepare(root: Path) -> None:
    """Serialize fixtures before entering the isolated wheel environment."""
    root = root.resolve()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from test_native_calibration import _native_batch

    root.mkdir()
    plan, executions, _events = _native_batch(root)
    rows = [_serialize_row(root, index, item) for index, item in enumerate(executions)]
    (root / "native.json").write_text(json.dumps({"plan": plan.model_dump(mode="json"), "rows": rows}))


def _serialize_row(root: Path, index: int, item: CalibrationProbeExecution) -> dict[str, object]:
    """Bind captured inputs to one synthetic judge executable under the fixture root."""
    safety = item.inputs.safety_evidence
    text = _fixture_text(getattr(item.provider, "text", None))
    assert isinstance(safety, PreExecutionSafetyEvidence)
    return {
        "request": item.request.model_dump(mode="json"),
        "payload": item.inputs.payload,
        "safety": safety.model_dump(mode="json"),
        "descriptor": item.provider.descriptor.model_dump(mode="json"),
        "text": text,
        "executable": str(root / f"judge{index}" / "codex-fixture"),
    }


def _executions(root: Path, data: dict[str, object], retained: list[str]) -> tuple[CalibrationProbeExecution, ...]:
    """Allocate fresh installed adapters without importing test helpers."""
    plan = NativeCalibrationPlan.model_validate(data["plan"])
    settings = _judge_settings(plan)
    retain = _retention_observer(retained)
    rows = map(_fixture_mapping, _fixture_list(data["rows"]))
    return tuple(_execution_frame(root / "simplify", row, settings, retain) for row in rows)


def _judge_settings(plan: NativeCalibrationPlan) -> CodexJudgeSettings:
    """Derive the installed judge settings from plan controls."""
    controls = plan.parameters
    return CodexJudgeSettings(
        controls.model,
        controls.cli_version,
        controls.disabled_mcp_servers,
        reasoning_effort=controls.reasoning_effort,
        timeout_seconds=controls.timeout_seconds,
    )


def _retention_observer(retained: list[str]) -> RetainResult:
    """Record retained judge outputs only when the references match their digest."""

    async def retain(ref: str, payload: bytes) -> None:
        assert ref == "judge-results/" + hashlib.sha256(payload).hexdigest()
        retained.append(ref)

    return retain


def _execution_frame(
    source: Path, row: dict[str, object], settings: CodexJudgeSettings, retain: RetainResult
) -> CalibrationProbeExecution:
    """Bind one release-mode case to controlled provider and judge adapters."""
    request = ProviderExecutionRequest.model_validate(row["request"])
    selected = _selected_case(source, request)
    provider = _supplied_provider(row)
    judge = _controlled_judge(Path(_fixture_text(row["executable"])), settings, retain)
    return CalibrationProbeExecution(
        selected,
        request,
        SelectedCaseExecutionInput(cast(JsonValue, row["payload"]), row["safety"]),
        provider,
        judge,
    )


def _selected_case(source: Path, request: ProviderExecutionRequest) -> SelectedCaseDefinition:
    """Load the probe at the captured revision and requested case ID."""
    return load_selected_case(
        source,
        source_revision=request.candidate.source_revision,
        case_id=request.case_id,
        mode="release",
    )


def _supplied_provider(row: dict[str, object]) -> SuppliedTextProviderAdapter:
    """Return controlled text and evidence through the installed public adapter."""
    return SuppliedTextProviderAdapter(
        TextProviderAdapterDescriptor.model_validate(row["descriptor"]),
        _fixture_text(row["text"]),
        ("evidence/provider-result.json",),
    )


def _controlled_judge(
    executable: Path, settings: CodexJudgeSettings, retain: RetainResult
) -> CodexCalibrationJudgeAdapter:
    """Use the fixture executable and its local working directory for judging."""
    adapter = CodexJudgeAdapter(executable, executable.parent, settings, "Rubric", retain_result=retain)
    return CodexCalibrationJudgeAdapter(adapter)


def check(root: Path) -> None:
    """Prove installed rejection before dispatch and fresh recovery."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    assert not any(name.startswith("test_") for name in sys.modules)
    data = json.loads((root / "native.json").read_text())
    plan = NativeCalibrationPlan.model_validate(data["plan"])
    registry = SchemaRegistry()
    registry.validate("native-calibration-plan.v1", data["plan"])
    retained: list[str] = []
    _check_parameter_rejection(root, data, plan, retained)
    accepted = asyncio.run(execute_native_calibration(plan, _executions(root, data, retained)))
    _check_recovered_receipt(accepted, retained)
    registry.validate("native-calibration.v1", accepted.model_dump(mode="json"))
    print("installed native calibration acceptance/rejection/fresh recovery: pass (controlled executable)")


def _check_parameter_rejection(
    root: Path, data: dict[str, object], plan: NativeCalibrationPlan, retained: list[str]
) -> None:
    """Verify unsupported temperature is rejected without dispatch or retention."""
    forged = plan.model_copy(update={"parameters": plan.parameters.model_copy(update={"temperature": 0.0})})
    rejected = asyncio.run(execute_native_calibration(forged, _executions(root, data, retained)))
    assert rejected.status == "blocked" and rejected.judge_invocation_count == 0 and retained == []


def _check_recovered_receipt(accepted: NativeCalibrationReceipt, retained: list[str]) -> None:
    """Verify fresh execution retains both expected controlled scores."""
    assert accepted.status == "pass" and accepted.judge_invocation_count == 2 and len(retained) == 2
    assert [item.score for item in accepted.results] == [0.9, 0.1]
    assert not accepted.external_authenticity_verified and not accepted.promotion_authorized


if __name__ == "__main__":
    operation, directory = sys.argv[1:]
    if operation == "--prepare":
        prepare(Path(directory))
    elif operation == "--check":
        # Match prepare's physical fixture root when the host aliases its temporary directory.
        check(Path(directory).resolve(strict=True))
    else:
        raise SystemExit("expected --prepare or --check")
