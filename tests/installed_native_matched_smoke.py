"""Installed native dimensional and supplied-pair proof with inert callbacks."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import skills_sdk
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import (
    CalibrationProbeExecution,
    DimensionalJudgeInput,
    SuppliedTextProviderAdapter,
    assess_native_matched_pair,
    execute_native_matched_calibration,
    load_selected_case,
)
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models import (
    CodexNativeJudgeParameters,
    MatchedVariantJudgment,
    NativeCalibrationPlan,
    NativeMatchedCalibrationReceipt,
    NativeMatchedComparisonPlan,
    NativeMatchedPairAssessment,
)
from skills_sdk.models.pre_execution_safety import PreExecutionSafetyEvidence
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import JsonValue, ProviderAdapterComplete


def prepare(root: Path) -> None:
    """Prepare synthetic source and public artifacts with the source checkout."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    root.mkdir()
    calibration = root / "calibration"
    calibration.mkdir()
    payload = {**_calibration_payload(calibration), **_pair_payload(root / "pair")}
    (root / "native-matched.json").write_text(json.dumps(payload), encoding="utf-8")


def _calibration_payload(root: Path) -> dict[str, Any]:
    from test_matched_comparison import _plan
    from test_native_matched_calibration import _native_dimensions

    plan, frames, _events = _native_dimensions(root)
    rubric = _plan().rubric
    observed = asyncio.run(execute_native_matched_calibration(plan, rubric, frames))
    assert observed.status == "pass"
    rows = [_calibration_row(frame, judgment) for frame, judgment in zip(frames, observed.judgments, strict=True)]
    return {"plan": plan.model_dump(mode="json"), "rubric": rubric.model_dump(mode="json"), "rows": rows}


def _calibration_row(frame: CalibrationProbeExecution, judgment: MatchedVariantJudgment) -> dict[str, Any]:
    safety = frame.inputs.safety_evidence
    text = getattr(frame.provider, "text", None)
    assert isinstance(safety, PreExecutionSafetyEvidence) and isinstance(text, str)
    return {
        "request": frame.request.model_dump(mode="json"),
        "payload": frame.inputs.payload,
        "safety": safety.model_dump(mode="json"),
        "descriptor": frame.provider.descriptor.model_dump(mode="json"),
        "text": text,
        "judgment": judgment.model_dump(mode="json"),
    }


def _pair_payload(root: Path) -> dict[str, Any]:
    from test_native_matched_calibration import _native_pair, _pair_judgment

    paired, bundles = _native_pair(root)
    return {
        "pair_plan": paired.model_dump(mode="json"),
        "bundles": [bundle.model_dump(mode="json") for bundle in bundles],
        "left": _pair_judgment(paired, "baseline", 2.5).model_dump(mode="json"),
        "right": _pair_judgment(paired, "candidate", 4.0).model_dump(mode="json"),
    }


@dataclass
class FixtureJudge:
    """Supply retained fixture dimensions, never launch a model or tool."""

    identity: ProviderIdentityV2
    parameters: CodexNativeJudgeParameters
    judgment: MatchedVariantJudgment
    events: list[str]

    async def judge(self, inputs: object) -> MatchedVariantJudgment:
        assert isinstance(inputs, DimensionalJudgeInput)
        assert inputs.selected.output_sha256 == self.judgment.evidence.output_sha256
        assert "expected_label" not in {field.name for field in fields(inputs)}
        self.events.append("judge")
        return self.judgment

    async def cleanup(self) -> None:
        self.events.append("cleanup")


@dataclass
class FixtureProvider:
    """Record provider dispatch as well as judge dispatch in installed proof."""

    delegate: SuppliedTextProviderAdapter
    events: list[str]

    @property
    def descriptor(self) -> TextProviderAdapterDescriptor:
        return self.delegate.descriptor

    async def complete(self, request: ProviderExecutionRequest, input_payload: JsonValue) -> ProviderAdapterComplete:
        self.events.append("provider")
        return await self.delegate.complete(request, input_payload)

    async def cleanup(self) -> None:
        self.events.append("provider_cleanup")
        await self.delegate.cleanup()


def _frames(root: Path, data: dict[str, Any], events: list[str]) -> tuple[CalibrationProbeExecution, ...]:
    plan = NativeCalibrationPlan.model_validate(data["plan"])
    return tuple(_probe(root, row, plan, events) for row in data["rows"])


def _probe(
    root: Path, row: dict[str, Any], plan: NativeCalibrationPlan, events: list[str]
) -> CalibrationProbeExecution:
    request = ProviderExecutionRequest.model_validate(row["request"])
    definition = load_selected_case(
        root / "calibration/simplify",
        source_revision=request.candidate.source_revision,
        case_id=request.case_id,
        mode="release",
    )
    provider = _fixture_provider(row, events)
    judge = FixtureJudge(plan.judge, plan.parameters, MatchedVariantJudgment.model_validate(row["judgment"]), events)
    return CalibrationProbeExecution(
        definition, request, SelectedCaseExecutionInput(row["payload"], row["safety"]), provider, judge
    )


def _fixture_provider(row: dict[str, Any], events: list[str]) -> FixtureProvider:
    adapter = SuppliedTextProviderAdapter(
        TextProviderAdapterDescriptor.model_validate(row["descriptor"]),
        row["text"],
        ("evidence/provider-result.json",),
    )
    return FixtureProvider(adapter, events)


def _check_private_mcp_names(data: dict[str, Any]) -> None:
    """Reject correctly bound credential-shaped keys before retaining a plan."""
    name = "sk-fixture-not-a-secret"
    raw = _plan_with_mcp_name(data["pair_plan"], name)
    rejected = assess_native_matched_pair(raw, "local", tuple(data["bundles"]), {}, {})
    assert rejected.status == "blocked" and rejected.plan is None
    assert name not in rejected.model_dump_json()
    _require_plan_schema_rejection(raw)


def _plan_with_mcp_name(pair_plan: dict[str, Any], name: str) -> dict[str, Any]:
    raw = json.loads(json.dumps(pair_plan))
    lane = raw["lanes"][1]
    lane["judge_parameters"]["disabled_mcp_servers"] = [name]
    lane["judge"]["adapter_version_or_digest"] = canonical_json_sha256(
        {
            "settings": {key: value for key, value in lane["judge_parameters"].items() if key != "schema_version"},
            "rubric_sha256": canonical_json_sha256(raw["rubric"]),
        }
    )
    return raw


def _require_plan_schema_rejection(raw: dict[str, Any]) -> None:
    try:
        SchemaRegistry().validate("native-matched-comparison-plan.v1", raw)
    except ContractError:
        pass
    else:
        raise AssertionError("installed schema semantics accepted a non-public MCP identity")


def check(root: Path) -> None:
    """Prove installed API/schema rejection, fresh recovery and consumer joins."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    assert not any(name.startswith("test_") for name in sys.modules)
    data = json.loads((root / "native-matched.json").read_text())
    _check_private_mcp_names(data)
    accepted = _check_producer(root, data)
    plan, result = _check_pair(data)
    for artifact in (accepted, plan, result.calibrations[0], result):
        SchemaRegistry().validate(artifact.schema_version.replace("/", "."), artifact.model_dump(mode="json"))
    print("installed native dimensional producer and supplied-pair consumer: pass; inert callbacks only")


def _check_producer(root: Path, data: dict[str, Any]) -> NativeMatchedCalibrationReceipt:
    events: list[str] = []
    frames = _frames(root, data, events)
    judge = frames[-1].judge
    assert isinstance(judge, FixtureJudge)
    judge.parameters = judge.parameters.model_copy(update={"timeout_seconds": 31})
    rejected = asyncio.run(execute_native_matched_calibration(data["plan"], data["rubric"], frames))
    assert rejected.status == "blocked" and not events
    accepted = asyncio.run(
        execute_native_matched_calibration(data["plan"], data["rubric"], _frames(root, data, events))
    )
    assert accepted.status == "pass" and len(accepted.judgments) == events.count("judge") == 6
    assert events.count("provider") == events.count("provider_cleanup") == events.count("cleanup") == 6
    return accepted


def _check_pair(data: dict[str, Any]) -> tuple[NativeMatchedComparisonPlan, NativeMatchedPairAssessment]:
    plan = NativeMatchedComparisonPlan.model_validate(data["pair_plan"])
    bundles = tuple(data["bundles"])
    assert assess_native_matched_pair(plan, "local", bundles[::-1], data["left"], data["right"]).status == "blocked"
    result = assess_native_matched_pair(plan, "local", bundles, data["left"], data["right"])
    assert result.status == "assessed" and result.decision == "candidate"
    assert not result.execution_performed and not result.promotion_authorized
    return plan, result


if __name__ == "__main__":
    operation, directory = sys.argv[1:]
    if operation == "--prepare":
        prepare(Path(directory).resolve())
    elif operation == "--check":
        check(Path(directory).resolve())
    else:
        raise SystemExit("expected --prepare or --check")
