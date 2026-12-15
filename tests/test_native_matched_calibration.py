"""Exercise native dimensional calibration and guarded callback execution."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from installed_observed_calibration_smoke import _fixture_instance, _invoke_untyped_fixture
from pydantic import ValidationError
from test_live_selected_case import _Provider
from test_matched_calibration import DimensionJudge, _dimensions
from test_matched_comparison import _judgment, _plan
from test_matched_execution import _matched
from test_selected_case_evaluation import _prepared_request, _safety_for

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.evaluation import execute_native_matched_calibration
from skills_sdk.evaluation.matched_admission import MatchedVariantExecution
from skills_sdk.evaluation.matched_calibration import execute_matched_calibration
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models import (
    CodexNativeJudgeParameters,
    NativeMatchedCalibrationReceipt,
    NativeMatchedCalibrationTarget,
    NativeMatchedComparisonPlan,
    NativeMatchedVariantCalibrationBundle,
)
from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt, _dimension_digest
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedComparisonRubric, MatchedVariantJudgment
from skills_sdk.models.observed_calibration import (
    NativeCalibrationPlan,
    NativeCalibrationReceipt,
    ObservedCalibrationPlan,
    ObservedCalibrationReceipt,
)
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers.types import JsonValue, ProviderAdapterComplete


def _native_identity(rubric: MatchedComparisonRubric) -> tuple[CodexNativeJudgeParameters, ProviderIdentityV2]:
    parameters = CodexNativeJudgeParameters(
        model="native-fixture",
        cli_version="fixture-v1",
        reasoning_effort="medium",
        timeout_seconds=30,
        disabled_mcp_servers=(),
    )
    return parameters, _judge_identity(parameters, rubric)


class NativeDimensionJudge(DimensionJudge[CodexNativeJudgeParameters]):
    """Inert host callback supplies dimensions, not a scalar conversion."""

    async def judge(self, inputs: object) -> MatchedVariantJudgment:
        result = await super().judge(inputs)
        return MatchedVariantJudgment.model_validate(
            result.model_copy(
                update={
                    "evidence": result.evidence.model_copy(update={"judge": self.identity}),
                }
            )
        )


def _native_plan(original: ObservedCalibrationPlan, rubric: MatchedComparisonRubric) -> NativeCalibrationPlan:
    parameters, identity = _native_identity(rubric)
    raw = original.model_dump(mode="json", exclude={"schema_version"})
    raw.update(
        parameters=parameters, judge=identity, rubric_sha256=canonical_json_sha256(rubric.model_dump(mode="json"))
    )
    return NativeCalibrationPlan.model_validate(raw)


def _native_dimensions(root: Path) -> tuple[NativeCalibrationPlan, tuple[CalibrationProbeExecution, ...], list[str]]:
    original, frames, events = _dimensions(root)
    plan = _native_plan(original, _plan().rubric)
    converted = []
    for frame in frames:
        assert isinstance(frame.judge, DimensionJudge)
        judge = NativeDimensionJudge(frame.judge, frame.judge.score, events, plan.parameters)
        judge.identity = plan.judge
        converted.append(replace(frame, judge=judge))
    return plan, tuple(converted), events


def _observe_target(
    original: MatchedCalibrationReceipt, execution: MatchedVariantExecution, rubric: MatchedComparisonRubric
) -> NativeMatchedCalibrationReceipt:
    calibration = original.calibration
    assert isinstance(calibration, ObservedCalibrationReceipt) and calibration.plan is not None
    plan = _native_plan(calibration.plan, rubric)
    definition = execution.definition
    payload: dict[str, JsonValue] = {"prompt": definition.scenario_set.cases[0].prompt}
    request = _prepared_request(definition, payload)
    events: list[str] = []
    host = SimpleNamespace(identity=plan.judge, parameters=plan.parameters, definition=definition, request=request)
    frames = tuple(_calibration_probe(host, payload, index, events) for index in range(6))
    result = asyncio.run(execute_native_matched_calibration(plan, rubric, frames))
    assert result.status == "pass" and events.count("dimensional_judge") == 6, result
    return result


def _native_pair(
    root: Path,
) -> tuple[
    NativeMatchedComparisonPlan, tuple[NativeMatchedVariantCalibrationBundle, NativeMatchedVariantCalibrationBundle]
]:
    numeric, calibrations, pairs, _ = _matched(root, child_count=2)
    baseline, candidate = (
        _native_bundle(numeric.rubric, bundle, [getattr(pair, variant) for pair in pairs])
        for variant, bundle in zip(("baseline", "candidate"), calibrations, strict=True)
    )
    raw = numeric.model_dump(mode="json", exclude={"schema_version"})
    for lane in raw["lanes"]:
        _bind_calibration_bundles(lane, baseline, candidate)
    return NativeMatchedComparisonPlan.model_validate(raw), (baseline, candidate)


def _pair_judgment(plan: MatchedComparisonPlan, variant: str, score: float) -> MatchedVariantJudgment:
    result = _judgment(plan, variant, score)
    result = _updated_judgment(result, assertion_contract_sha256=plan.case_bindings[0].assertion_contract_sha256)
    digest = _dimension_digest(plan.rubric, result)
    return _updated_judgment(
        result, judge_result_sha256=digest, evidence_refs=(*result.evidence.evidence_refs, f"judge-results/{digest}")
    )


def test_native_dimensional_producer_rejects_numeric_consumer_and_recovers(tmp_path: Path) -> None:
    plan, frames, events = _native_dimensions(tmp_path)
    assert asyncio.run(execute_matched_calibration(plan, _plan().rubric, frames)).status == "blocked"
    assert not events
    result = asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames))
    observed = _fixture_instance(result.calibration, NativeCalibrationReceipt)
    assert result.status == "pass" and observed.judge_invocation_count == 6
    assert [row.score for row in observed.results] == [0.9, 0.1] * 3

    assert NativeMatchedCalibrationReceipt.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError):
        MatchedCalibrationReceipt.model_validate(result)


@pytest.mark.parametrize("change", ["score", "reason", "candidate", "assertions", "output", "missing", "confidence"])
def test_native_dimensional_tamper_rejects_and_recovers(tmp_path: Path, change: str) -> None:
    plan, frames, _events = _native_dimensions(tmp_path)
    result = asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames))
    raw = result.model_dump(mode="json")
    _change_judgment(raw["judgments"][0], change)
    with pytest.raises(ValidationError):
        NativeMatchedCalibrationReceipt.model_validate(raw)
    with pytest.raises(ValidationError):
        NativeMatchedCalibrationReceipt.model_validate_json(json.dumps(raw))
    assert NativeMatchedCalibrationReceipt.model_validate(result) == result


@pytest.mark.parametrize("change", ["settings", "identity", "judge_callback", "cleanup_callback", "alias"])
def test_later_invalid_capability_blocks_all_dispatch(tmp_path: Path, change: str) -> None:
    plan, frames, events = _native_dimensions(tmp_path)
    frames = _invalidate_final_judge(frames, change)
    result = asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames))
    assert result.status == "blocked" and result.calibration is None and not events


def test_late_source_mismatch_precedes_capability_access(tmp_path: Path) -> None:
    plan, frames, events = _native_dimensions(tmp_path)

    class Trap:
        def __getattribute__(self, name: str) -> object:
            raise AssertionError(f"premature capability access: {name}")

    guarded = tuple(_invoke_untyped_fixture(replace, frame, provider=Trap(), judge=Trap()) for frame in frames)
    last = guarded[-1]
    guarded = (*guarded[:-1], replace(last, request=last.request.model_copy(update={"case_id": "wrong"})))
    result = asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, guarded))
    assert result.status == "blocked" and not events
    assert asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames)).status == "pass"


@pytest.mark.parametrize("member", ["complete", "cleanup", "descriptor"])
def test_later_invalid_provider_blocks_all_dispatch(tmp_path: Path, member: str) -> None:
    plan, frames, events = _native_dimensions(tmp_path)
    provider = frames[-1].provider
    original = getattr(provider, member)
    setattr(provider, member, None)
    rejected = asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames))
    assert rejected.status == "blocked" and not events and rejected.calibration is None
    setattr(provider, member, original)
    assert asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames)).status == "pass"


def test_callback_invalidated_after_admission_records_no_dispatch(tmp_path: Path) -> None:
    plan, frames, events = _native_dimensions(tmp_path)
    _invalidate_after_completion(frames[0])
    result = asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames))
    assert result.status == "blocked"
    assert result.calibration is not None
    assert result.calibration.blocker is not None
    assert result.calibration.blocker.code == "calibration_execution_incomplete"
    assert result.calibration.judge_invocation_count == 0
    assert result.calibration.judge_execution_performed is False
    assert result.calibration.results == result.judgments == ()
    assert events.count("provider") == 1
    assert events.count("dimensional_judge") == 0
    assert NativeMatchedCalibrationReceipt.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("failure", ["cleanup", "private_error", "cancelled", "scalar", "missing_dimensions"])
def test_failure_retains_honest_partial_counts_then_recovers(tmp_path: Path, failure: str) -> None:
    plan, frames, events = _native_dimensions(tmp_path)
    _break_callback(frames[1].judge, failure)
    result = asyncio.run(execute_native_matched_calibration(plan, _plan().rubric, frames))
    assert (
        result.status == "blocked"
        and _fixture_instance(result.calibration, NativeCalibrationReceipt).judge_invocation_count == 2
    )
    assert len(result.judgments) == len(_fixture_instance(result.calibration, NativeCalibrationReceipt).results) == 1
    assert events.count("provider") == 2
    assert "private-marker" not in result.model_dump_json()


def test_external_caller_cancellation_cleans_started_capabilities(tmp_path: Path) -> None:
    plan, frames, events = _native_dimensions(tmp_path)
    asyncio.run(_cancel_in_judgment(plan, frames))
    assert events.count("provider") == events.count("provider_cleanup") == 1
    assert events.count("dimensional_cleanup") == 1


def _judge_identity(parameters: CodexNativeJudgeParameters, rubric: Any) -> ProviderIdentityV2:
    return ProviderIdentityV2(
        provider_id="codex",
        provider_kind="agent",
        model_id=parameters.model,
        version_or_digest=parameters.cli_version,
        adapter_id="codex-cli-judge",
        adapter_version_or_digest=_judge_identity_digest(parameters, rubric),
    )


def _judge_identity_digest(parameters: CodexNativeJudgeParameters, rubric: Any) -> str:
    return canonical_json_sha256(
        {
            "settings": parameters.model_dump(mode="json", exclude={"schema_version"}),
            "rubric_sha256": canonical_json_sha256(rubric.model_dump(mode="json")),
        }
    )


def _calibration_probe(
    host: SimpleNamespace, payload: dict[str, JsonValue], index: int, events: list[str]
) -> CalibrationProbeExecution:
    return CalibrationProbeExecution(
        host.definition,
        host.request,
        SelectedCaseExecutionInput(payload, _safety_for(host.definition, host.request)),
        _Provider(host.request, events, f"calibration output {index}"),
        NativeDimensionJudge(host, 4.5 if index % 2 == 0 else 0.5, events, host.parameters),
    )


def _native_bundle(rubric: Any, bundle: Any, executions: list[Any]) -> NativeMatchedVariantCalibrationBundle:
    parameters, identity = _native_identity(rubric)
    return NativeMatchedVariantCalibrationBundle(
        plugin_candidate=bundle.plugin_candidate,
        mode_manifest_sha256=bundle.mode_manifest_sha256,
        judge=identity,
        judge_parameters=parameters,
        rubric=rubric,
        targets=tuple(_native_target(target, rubric, executions) for target in bundle.targets),
    )


def _native_target(target: Any, rubric: Any, executions: list[Any]) -> NativeMatchedCalibrationTarget:
    execution = next(
        item
        for item in executions
        if item.definition.scenario_set.candidate == target.child_candidate
        and item.definition.assertion_contract_sha256 == target.assertion_contract_sha256
    )
    return NativeMatchedCalibrationTarget(
        skill_path=target.skill_path,
        child_candidate=target.child_candidate,
        assertion_contract_sha256=target.assertion_contract_sha256,
        scorer=target.scorer,
        receipt=_observe_target(target.receipt, execution, rubric),
    )


def _bind_calibration_bundles(
    lane: dict[str, Any],
    baseline: NativeMatchedVariantCalibrationBundle,
    candidate: NativeMatchedVariantCalibrationBundle,
) -> None:
    lane.update(
        judge=candidate.judge,
        judge_parameters=candidate.judge_parameters,
        baseline_calibration_sha256=canonical_json_sha256(baseline.model_dump(mode="json")),
        candidate_calibration_sha256=canonical_json_sha256(candidate.model_dump(mode="json")),
    )


def _updated_judgment(result: MatchedVariantJudgment, **updates: Any) -> MatchedVariantJudgment:
    evidence = result.evidence.model_copy(update=updates)
    return MatchedVariantJudgment.model_validate(result.model_copy(update={"evidence": evidence}))


def _change_judgment(judgment: dict[str, Any], change: str) -> None:
    edits = {
        "score": (judgment["dimensions"][0], "score", 1.0),
        "reason": (judgment["dimensions"][0], "rationale", "Changed evidence."),
        "candidate": (judgment["evidence"]["candidate"], "content_sha256", "0" * 64),
        "assertions": (judgment["evidence"], "assertion_contract_sha256", "0" * 64),
        "output": (judgment["evidence"], "output_sha256", "0" * 64),
        "confidence": (judgment, "confidence", "low"),
    }
    if change == "missing":
        judgment["dimensions"].pop()
    else:
        target, key, value = edits[change]
        target[key] = value


def _invalidate_final_judge(
    frames: tuple[CalibrationProbeExecution, ...], change: str
) -> tuple[CalibrationProbeExecution, ...]:
    last = _fixture_instance(frames[-1].judge, NativeDimensionJudge)
    if change == "alias":
        return (*frames[:-1], replace(frames[-1], judge=frames[0].judge))
    updates = {
        "settings": ("parameters", last.parameters.model_copy(update={"timeout_seconds": 31})),
        "identity": ("identity", last.identity.model_copy(update={"adapter_version_or_digest": "drift"})),
        "judge_callback": ("judge", None),
        "cleanup_callback": ("cleanup", None),
    }
    member, value = updates[change]
    setattr(last, member, value)
    return frames


def _invalidate_after_completion(first: CalibrationProbeExecution) -> None:
    provider = _fixture_instance(first.provider, _Provider)
    original_complete = provider.complete

    async def invalidate_callback(
        request: ProviderExecutionRequest, input_payload: JsonValue
    ) -> ProviderAdapterComplete:
        result = await original_complete(request, input_payload)
        object.__setattr__(first.judge, "judge", None)
        return result

    object.__setattr__(provider, "complete", invalidate_callback)


def _break_callback(judge: Any, failure: str) -> None:
    original_judge, original_cleanup = judge.judge, judge.cleanup

    async def broken_judge(inputs: object) -> object:
        return await _failed_judgment(original_judge, inputs, failure)

    async def broken_cleanup() -> object:
        await original_cleanup()
        return False

    if failure == "cleanup":
        judge.cleanup = broken_cleanup
    else:
        judge.judge = broken_judge


async def _failed_judgment(callback: Any, inputs: object, failure: str) -> object:
    if failure == "private_error":
        raise RuntimeError("private-marker-must-not-escape")
    if failure == "cancelled":
        raise asyncio.CancelledError
    result = await callback(inputs)
    if failure == "scalar":
        return {"evidence": result.evidence, "score": 0.1}
    return result.model_copy(update={"dimensions": result.dimensions[:1]})


async def _cancel_in_judgment(plan: NativeCalibrationPlan, frames: tuple[CalibrationProbeExecution, ...]) -> None:
    started = asyncio.Event()

    async def wait_for_cancellation(inputs: object) -> object:
        started.set()
        await asyncio.Future()
        raise AssertionError("unexpected wakeup")

    object.__setattr__(frames[0].judge, "judge", wait_for_cancellation)
    task = asyncio.create_task(execute_native_matched_calibration(plan, _plan().rubric, frames))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
