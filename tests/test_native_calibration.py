"""Native calibration results from controlled subprocesses."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from installed_observed_calibration_smoke import _fixture_instance, _invoke_untyped_fixture
from pydantic import ValidationError
from test_codex_judge import _events, _executable
from test_live_selected_case import _Provider
from test_observed_calibration import NumericJudge, _batch

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import CalibrationProbeExecution, execute_native_calibration
from skills_sdk.evaluation.observed_calibration import execute_scorer_calibration
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.observed_calibration import (
    NativeCalibrationPlan,
    NativeCalibrationReceipt,
    ObservedCalibrationPlan,
)
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import JsonValue, ProviderAdapterComplete
from skills_sdk.providers.codex_judge import CodexCalibrationJudgeAdapter, CodexJudgeAdapter, CodexJudgeSettings


async def _retain(ref: str, data: bytes) -> None:
    assert ref.startswith("judge-results/") and data


def _judge_settings(*, timeout_seconds: int = 120) -> CodexJudgeSettings:
    return CodexJudgeSettings("gpt-6.1-sol", "0.153.4", (), timeout_seconds=timeout_seconds)


def _owner_fixture(
    folder: Path,
    *,
    owner_type: type[CodexJudgeAdapter] = CodexJudgeAdapter,
    settings: CodexJudgeSettings | None = None,
    rubric: str = "Rubric",
    retain_result: Callable[[str, bytes], Awaitable[None]] = _retain,
) -> CodexJudgeAdapter:
    return owner_type(
        folder / "codex-fixture", folder, settings or _judge_settings(), rubric, retain_result=retain_result
    )


def _native_plan(original: ObservedCalibrationPlan, settings: CodexJudgeSettings) -> NativeCalibrationPlan:
    raw = original.model_dump(mode="json", exclude={"schema_version"})
    raw["parameters"] = settings.calibration_parameters().model_dump(mode="json")
    raw["rubric_sha256"] = hashlib.sha256(b"Rubric").hexdigest()
    return NativeCalibrationPlan.model_validate(raw)


def _controlled_probe(
    folder: Path, execution: CalibrationProbeExecution, score: float, settings: CodexJudgeSettings
) -> CalibrationProbeExecution:
    folder.mkdir()
    events = _events(score, execution.definition.semantic_signal_ids)
    script = _executable(folder, "print(" + repr(events) + ")")
    owner = CodexJudgeAdapter(script, folder, settings, "Rubric", retain_result=_retain)
    return replace(execution, judge=CodexCalibrationJudgeAdapter(owner))


def _replace_judge(
    executions: tuple[CalibrationProbeExecution, ...], index: int, judge: object
) -> tuple[CalibrationProbeExecution, ...]:
    frames = list(executions)
    frames[index] = _invoke_untyped_fixture(replace, frames[index], judge=judge)
    return tuple(frames)


def _cleanup_result_owner(cleanup_result: object) -> type[CodexJudgeAdapter]:
    async def cleanup(owner: CodexJudgeAdapter) -> object:
        await CodexJudgeAdapter.cleanup(owner)
        return cleanup_result

    return type("CleanupResultOwner", (CodexJudgeAdapter,), {"cleanup": cleanup})


def _failing_cleanup_owner(failure: BaseException) -> type[CodexJudgeAdapter]:
    class FailingCleanupOwner(CodexJudgeAdapter):
        """Close controlled resources before raising the original failure."""

        async def cleanup(self) -> None:
            await super().cleanup()
            raise failure

    return FailingCleanupOwner


def _drift_judge(judge: NumericJudge, plan: NativeCalibrationPlan, change: str) -> None:
    if change == "identity":
        judge.identity = judge.identity.model_copy(update={"model_id": "changed-model"})
    else:
        judge.parameters = plan.parameters.model_copy(update={"timeout_seconds": 60})


def _assert_partial_cleanup_result(result: NativeCalibrationReceipt, index: int, events: list[str]) -> None:
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "calibration_execution_incomplete"
    assert result.judge_execution_performed and result.judge_invocation_count == index + 1
    assert len(result.results) == index and events.count("provider") == index + 1
    assert "synthetic-invalid-cleanup" not in result.model_dump_json()


def _assert_fresh_batch_succeeds(tmp_path: Path) -> None:
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    fresh_plan, fresh, _ = _native_batch(recovery)
    assert asyncio.run(execute_native_calibration(fresh_plan, fresh)).status == "pass"


def _change_judge_after_dispatch(
    first: CalibrationProbeExecution, judge: NumericJudge, plan: NativeCalibrationPlan, change: str
) -> None:
    provider = _fixture_instance(first.provider, _Provider)
    complete = provider.complete

    async def change_after_dispatch(
        request: ProviderExecutionRequest, input_payload: JsonValue
    ) -> ProviderAdapterComplete:
        result = await complete(request, input_payload)
        _drift_judge(judge, plan, change)
        return result

    object.__setattr__(provider, "complete", change_after_dispatch)


def _native_plan_payload(plan: NativeCalibrationPlan, parameters: CodexNativeJudgeParameters) -> dict[str, Any]:
    raw = plan.model_dump(mode="json")
    raw["parameters"] = parameters.model_dump(mode="json")
    raw["judge"]["adapter_version_or_digest"] = canonical_json_sha256(
        {
            "settings": parameters.model_dump(mode="json", exclude={"schema_version"}),
            "rubric_sha256": plan.rubric_sha256,
        }
    )
    return raw


def _plan_with_parameters(
    plan: NativeCalibrationPlan, parameters: CodexNativeJudgeParameters, representation: str
) -> object:
    raw = _native_plan_payload(plan, parameters)
    if representation == "raw":
        return raw
    candidate = plan.model_copy(update={"parameters": parameters, "judge": plan.judge.model_validate(raw["judge"])})
    if representation == "typed":
        with pytest.raises(ValidationError):
            NativeCalibrationPlan.model_validate(candidate)
    return candidate


def _native_batch(root: Path) -> tuple[NativeCalibrationPlan, tuple[CalibrationProbeExecution, ...], list[str]]:
    executable = _executable(root, "print('unused')")
    settings = _judge_settings()
    identity = CodexJudgeAdapter(executable, root, settings, "Rubric", retain_result=_retain).identity
    original, executions, events = _batch(root, identity)
    plan = _native_plan(original, settings)
    controlled = tuple(
        _controlled_probe(root / f"judge{index}", execution, score, settings)
        for index, (execution, score) in enumerate(zip(executions, (0.9, 0.1), strict=True))
    )
    return plan, controlled, events


def test_native_calibration_runs_guarded_subprocesses_without_temperature(tmp_path: Path) -> None:
    plan, executions, events = _native_batch(tmp_path)
    result = asyncio.run(execute_native_calibration(plan, executions))
    assert result.status == "pass" and result.judge_invocation_count == 2
    assert [row.score for row in result.results] == [0.9, 0.1]
    assert plan.parameters.temperature is None
    assert not result.external_authenticity_verified and not result.promotion_authorized
    assert events.count("provider") == 2
    SchemaRegistry().validate("native-calibration-plan.v1", plan.model_dump(mode="json"))
    SchemaRegistry().validate("native-calibration.v1", result.model_dump(mode="json"))
    assert NativeCalibrationReceipt.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError):
        ObservedCalibrationPlan.model_validate(plan.model_dump(mode="json"))


@pytest.mark.parametrize("change", [{"temperature": 0.0}, {"trial_count": True}, {"shell_tool": 0}, {"apps": True}])
def test_native_parameters_reject_invented_or_weakened_controls(tmp_path: Path, change: dict) -> None:
    plan, executions, events = _native_batch(tmp_path)
    raw = plan.model_dump(mode="json")
    raw["parameters"].update(change)
    with pytest.raises(ValidationError):
        NativeCalibrationPlan.model_validate(raw)
    result = asyncio.run(execute_native_calibration(raw, executions))
    assert result.blocker is not None
    assert result.blocker.code == "invalid_calibration_input"
    assert not result.judge_execution_performed and events == []


def test_native_settings_drift_and_reuse_block_before_judgment(tmp_path: Path) -> None:
    plan, executions, events = _native_batch(tmp_path)
    raw = plan.model_dump(mode="json")
    raw["parameters"]["reasoning_effort"] = "high"
    with pytest.raises(ValidationError):
        NativeCalibrationPlan.model_validate(raw)
    aliased = (executions[0], replace(executions[1], judge=executions[0].judge))
    result = asyncio.run(execute_native_calibration(plan, aliased))
    assert result.blocker is not None
    assert result.blocker.code == "calibration_capability_reuse" and events == []
    old = asyncio.run(execute_scorer_calibration(plan, executions))
    assert old.blocker is not None
    assert old.blocker.code == "invalid_calibration_input" and events == []


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("cleanup_result", [None, False, 0, "synthetic-invalid-cleanup"])
def test_native_wrapper_cleanup_result_is_not_discarded(tmp_path: Path, index: int, cleanup_result: object) -> None:
    """Keep runtime cleanup violations visible with honest partial-execution evidence."""
    plan, executions, events = _native_batch(tmp_path)
    owner = _owner_fixture(tmp_path / f"judge{index}", owner_type=_cleanup_result_owner(cleanup_result))
    frames = _replace_judge(executions, index, CodexCalibrationJudgeAdapter(owner))
    result = asyncio.run(execute_native_calibration(plan, frames))

    if cleanup_result is None:
        assert result.status == "pass" and result.judge_invocation_count == 2
        assert events.count("provider") == 2
        return
    _assert_partial_cleanup_result(result, index, events)
    _assert_fresh_batch_succeeds(tmp_path)


@pytest.mark.parametrize("error_type", [RuntimeError, asyncio.CancelledError])
def test_native_wrapper_cleanup_preserves_raised_failure(tmp_path: Path, error_type: type[BaseException]) -> None:
    """Return validation cannot replace an owner's exception or cancellation."""
    _native_batch(tmp_path)
    failure = error_type("synthetic-cleanup-control")
    owner = _owner_fixture(tmp_path / "judge0", owner_type=_failing_cleanup_owner(failure))

    with pytest.raises(error_type) as raised:
        asyncio.run(CodexCalibrationJudgeAdapter(owner).cleanup())
    assert raised.value is failure


@pytest.mark.parametrize("change", ["identity", "parameters"])
def test_native_judge_drift_after_batch_admission_still_blocks(tmp_path: Path, change: str) -> None:
    """Whole-batch admission does not replace the later per-probe drift guard."""
    plan, executions, events = _native_batch(tmp_path)
    first, last = executions
    judge = NumericJudge(last.definition, last.request, 0.1, events)
    judge.parameters = plan.parameters
    _change_judge_after_dispatch(first, judge, plan, change)
    rejected = asyncio.run(execute_native_calibration(plan, (first, replace(last, judge=judge))))

    assert rejected.status == "blocked" and rejected.judge_invocation_count == 1
    assert events.count("provider") == 1 and "numeric_judge" not in events
    _assert_fresh_batch_succeeds(tmp_path)


def test_native_forged_parameters_and_partial_receipt_are_rejected(tmp_path: Path) -> None:
    plan, executions, events = _native_batch(tmp_path)
    forged = plan.model_copy(update={"parameters": plan.parameters.model_copy(update={"temperature": 0.0})})
    result = asyncio.run(execute_native_calibration(forged, executions))
    assert result.blocker is not None
    assert result.blocker.code == "invalid_calibration_input" and events == []
    passed = asyncio.run(execute_native_calibration(plan, executions))
    raw = passed.model_dump(mode="json")
    raw["results"] = raw["results"][:1]
    with pytest.raises(ValidationError):
        NativeCalibrationReceipt.model_validate(raw)


def test_packaged_parameter_schema_is_additive() -> None:
    parameters = CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ()).calibration_parameters()
    # Native settings stay provider-owned; only the calibration families enter the registry.
    assert CodexNativeJudgeParameters.model_validate(parameters.model_dump(mode="json")) == parameters
    raw = json.loads(parameters.model_dump_json())
    raw["temperature"] = 0.0
    with pytest.raises(ValidationError):
        CodexNativeJudgeParameters.model_validate(raw)


def test_native_safety_and_settings_drift_do_not_create_judgments(tmp_path: Path) -> None:
    plan, executions, events = _native_batch(tmp_path)
    bad = replace(executions[0], inputs=replace(executions[0].inputs, safety_evidence=None))
    rejected = asyncio.run(execute_native_calibration(plan, (bad, executions[1])))
    assert rejected.status == "blocked" and rejected.judge_invocation_count == 0 and events == []

    settings = {**plan.parameters.model_dump(mode="json"), "timeout_seconds": 60}
    raw = _native_plan_payload(plan, CodexNativeJudgeParameters.model_validate(settings))
    drifted = asyncio.run(execute_native_calibration(raw, executions))
    assert drifted.status == "blocked" and drifted.judge_invocation_count == 0


def test_native_policy_failure_retains_complete_observed_results(tmp_path: Path) -> None:
    plan, executions, _ = _native_batch(tmp_path)
    _executable(tmp_path / "judge1", "print(" + repr(_events(0.9, executions[1].definition.semantic_signal_ids)) + ")")
    result = asyncio.run(execute_native_calibration(plan, executions))
    assert result.blocker is not None
    assert result.blocker.code == "calibration_policy_failed"
    assert len(result.results) == result.judge_invocation_count == 2
    SchemaRegistry().validate("native-calibration.v1", result.model_dump(mode="json"))


def test_native_retention_failure_cannot_create_calibration(tmp_path: Path) -> None:
    plan, executions, events = _native_batch(tmp_path)

    async def rejected_retention(ref: str, payload: bytes) -> None:
        raise OSError("synthetic retention unavailable")

    delegate = _owner_fixture(tmp_path / "judge0", retain_result=rejected_retention)
    frames = _replace_judge(executions, 0, CodexCalibrationJudgeAdapter(delegate))
    result = asyncio.run(execute_native_calibration(plan, frames))
    assert result.status == "blocked" and result.judge_invocation_count == 1 and result.results == ()
    assert events.count("provider") == 1
