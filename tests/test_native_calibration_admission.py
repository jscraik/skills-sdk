"""Batch admission and capability checks for native calibration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from installed_observed_calibration_smoke import _fixture_instance, _invoke_untyped_fixture
from test_native_calibration import _judge_settings, _native_batch, _owner_fixture, _replace_judge
from test_observed_calibration import NumericJudge

from skills_sdk.evaluation import CalibrationProbeExecution, execute_native_calibration
from skills_sdk.models.observed_calibration import (
    NativeCalibrationPlan,
    NativeCalibrationReceipt,
)
from skills_sdk.providers.codex_judge import CodexCalibrationJudgeAdapter, CodexJudgeAdapter


def _owner_with_metadata_drift(folder: Path, change: str) -> CodexJudgeAdapter:
    settings = _judge_settings(timeout_seconds=60 if change == "settings" else 120)
    rubric = "Changed rubric" if change == "rubric" else "Rubric"
    return _owner_fixture(folder, settings=settings, rubric=rubric)


def _assert_invalid_without_dispatch(result: NativeCalibrationReceipt, events: list[str]) -> None:
    assert result.judge_invocation_count == 0 and events == []
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "invalid_calibration_input"


def _unreadable_capability(events: list[str], event: str) -> object:
    class UnreadableCapability:
        """Observe any attribute access before whole-batch admission."""

        def __getattribute__(self, name: str) -> object:
            events.append(event)
            raise AssertionError(f"unexpected capability attribute access: {name}")

    return UnreadableCapability()


@dataclass
class _FailingMetadataJudge:
    """Raise an inert private exception from the selected metadata property."""

    plan: NativeCalibrationPlan
    field: str
    error_type: type[Exception]

    @property
    def identity(self) -> object:
        if self.field == "identity":
            raise self.error_type("synthetic-private-detail")
        return self.plan.judge

    @property
    def parameters(self) -> object:
        raise self.error_type("synthetic-private-detail")

    async def judge(self, inputs: object) -> object:
        raise AssertionError("metadata rejection must precede judgment")

    async def cleanup(self) -> None:
        raise AssertionError("metadata rejection must precede cleanup")


@dataclass
class _CancellingJudge:
    """Cancel the outer caller without dispatching any provider work."""

    plan: NativeCalibrationPlan
    cancel: Callable[[], bool]

    @property
    def identity(self) -> object:
        self.cancel()
        return self.plan.judge

    @property
    def parameters(self) -> object:
        return self.plan.parameters

    async def judge(self, inputs: object) -> object:
        raise AssertionError("caller cancellation must precede judgment")

    async def cleanup(self) -> None:
        raise AssertionError("caller cancellation must precede cleanup")


async def _cancel_during_admission(
    plan: NativeCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]
) -> None:
    task: asyncio.Task[NativeCalibrationReceipt]
    judge = _CancellingJudge(plan, lambda: task.cancel())
    frames = _replace_judge(executions, 0, judge)
    task = asyncio.create_task(execute_native_calibration(plan, frames))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()


def _direct_callback_judge(
    plan: NativeCalibrationPlan, numeric: NumericJudge, callback: str, fault: str
) -> SimpleNamespace:
    capability = SimpleNamespace(
        identity=plan.judge, parameters=plan.parameters, judge=numeric.judge, cleanup=numeric.cleanup
    )
    if fault == "missing":
        delattr(capability, callback)
    else:
        _make_callback_malformed(capability, callback, fault)
    return capability


def _wrapped_callback_judge(folder: Path, callback: str, fault: str) -> CodexCalibrationJudgeAdapter:
    class CallbackOwner(CodexJudgeAdapter):
        """Represent a supported owner whose selected callback is unavailable."""

        def __getattribute__(self, name: str) -> object:
            if fault == "missing" and name == callback:
                raise AttributeError("synthetic missing callback")
            return super().__getattribute__(name)

    capability = _owner_fixture(folder, owner_type=CallbackOwner)
    judge = CodexCalibrationJudgeAdapter(capability)
    _make_callback_malformed(capability, callback, fault)
    return judge


def _make_callback_malformed(capability: object, callback: str, fault: str) -> None:
    if fault in {"missing", "valid"}:
        return
    malformed = {
        "noncallable": None,
        "synchronous": _synchronous_callback,
        "signature": _wrong_judge if callback == "judge" else _wrong_cleanup,
    }
    setattr(capability, callback, malformed[fault])


def _synchronous_callback(*args: object) -> None:
    """A callable with compatible arguments still lacks asynchronous semantics."""


async def _wrong_judge() -> None:
    """Judges must accept their execution input."""


async def _wrong_cleanup(required: object) -> None:
    """Cleanup must accept no arguments."""


def _assert_callback_outcome(result: NativeCalibrationReceipt, fault: str, events: list[str]) -> None:
    if fault == "valid":
        assert result.status == "pass" and result.judge_invocation_count == 2
        assert events.count("provider") == 2
        return
    _assert_invalid_without_dispatch(result, events)


@pytest.mark.parametrize("drift_index", [0, 1])
@pytest.mark.parametrize("change", ["settings", "rubric"])
def test_native_batch_metadata_rejected_before_dispatch(tmp_path: Path, drift_index: int, change: str) -> None:
    """Reject every pre-existing judge mismatch without consuming an earlier probe."""
    plan, executions, events = _native_batch(tmp_path)
    owner = _owner_with_metadata_drift(tmp_path / f"judge{drift_index}", change)
    frames = _replace_judge(executions, drift_index, CodexCalibrationJudgeAdapter(owner))
    result = asyncio.run(execute_native_calibration(plan, frames))

    _assert_invalid_without_dispatch(result, events)
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


def test_native_batch_parameters_cannot_hide_behind_matching_identity(tmp_path: Path) -> None:
    """Judge identity agreement cannot substitute for matching requested controls."""
    plan, executions, events = _native_batch(tmp_path)
    last = executions[1]
    judge = NumericJudge(last.definition, last.request, 0.1, events)
    judge.parameters = plan.parameters.model_copy(update={"timeout_seconds": 60})
    assert judge.identity == plan.judge
    result = asyncio.run(execute_native_calibration(plan, (executions[0], replace(last, judge=judge))))
    assert result.blocker is not None
    assert result.blocker.code == "invalid_calibration_input"
    assert result.judge_invocation_count == 0 and events == []
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


def test_native_batch_safety_precedes_all_judge_properties(tmp_path: Path) -> None:
    """A later unsafe probe prevents even the first judge's metadata access."""
    plan, executions, events = _native_batch(tmp_path)
    first = _invoke_untyped_fixture(replace, executions[0], judge=_unreadable_capability(events, "judge_attribute"))
    last = replace(executions[1], inputs=replace(executions[1].inputs, safety_evidence=None))
    rejected = asyncio.run(execute_native_calibration(plan, (first, last)))

    assert rejected.blocker is not None
    assert rejected.status == "blocked" and rejected.blocker.code != "invalid_calibration_input"
    assert rejected.judge_invocation_count == 0 and events == []
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


@pytest.mark.parametrize("drift_index", [0, 1])
@pytest.mark.parametrize("field", ["identity", "parameters"])
@pytest.mark.parametrize("error_type", [RuntimeError, AssertionError])
def test_native_batch_metadata_failure_is_a_blocker(
    tmp_path: Path, drift_index: int, field: str, error_type: type[Exception]
) -> None:
    """Host property exceptions stay private and cannot escape a blocked receipt."""
    plan, executions, events = _native_batch(tmp_path)
    judge = _FailingMetadataJudge(plan, field, error_type)
    frames = _replace_judge(executions, drift_index, judge)
    rejected = asyncio.run(execute_native_calibration(plan, frames))

    assert rejected.status == "blocked" and rejected.judge_invocation_count == 0 and events == []
    assert "synthetic-private-detail" not in rejected.model_dump_json()
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


def test_native_batch_admission_preserves_caller_cancellation(tmp_path: Path) -> None:
    """Cancellation of the caller cannot become an ordinary blocked receipt."""
    plan, executions, events = _native_batch(tmp_path)

    asyncio.run(_cancel_during_admission(plan, executions))

    assert events == []
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


@pytest.mark.parametrize("target", ["direct", "owner"])
@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("callback", ["judge", "cleanup"])
@pytest.mark.parametrize("fault", ["missing", "noncallable", "synchronous", "signature", "valid"])
def test_native_batch_rejects_actual_callbacks(
    tmp_path: Path, target: str, index: int, callback: str, fault: str
) -> None:
    """Reject malformed real capabilities, not merely their valid facade methods."""
    plan, executions, events = _native_batch(tmp_path)
    if target == "direct":
        item = executions[index]
        numeric = NumericJudge(item.definition, item.request, (0.9, 0.1)[index], events)
        judge: object = _direct_callback_judge(plan, numeric, callback, fault)
    else:
        judge = _wrapped_callback_judge(tmp_path / f"judge{index}", callback, fault)
    rejected = asyncio.run(execute_native_calibration(plan, _replace_judge(executions, index, judge)))
    _assert_callback_outcome(rejected, fault, events)
    if fault != "valid":
        assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


@pytest.mark.parametrize("bare_delegate", [False, True])
def test_native_wrappers_cannot_hide_single_use_delegate_alias(tmp_path: Path, bare_delegate: bool) -> None:
    """Reject delegate aliases across the whole schedule before any provider work."""
    plan, executions, events = _native_batch(tmp_path)
    delegate = _fixture_instance(executions[0].judge, CodexCalibrationJudgeAdapter).capability_owner()
    alias = delegate if bare_delegate else CodexCalibrationJudgeAdapter(delegate)
    aliased = (executions[0], replace(executions[1], judge=alias))
    result = asyncio.run(execute_native_calibration(plan, aliased))
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "calibration_capability_reuse"
    assert result.judge_invocation_count == 0 and events == []
    # Rejection must leave the original independent schedule usable.
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


@pytest.mark.parametrize("bare_index", [0, 1])
def test_native_bare_judge_rejected_before_dispatch(tmp_path: Path, bare_index: int) -> None:
    """Matching settings cannot admit a judge without numeric calibration verdicts."""
    plan, executions, events = _native_batch(tmp_path)
    delegate = _fixture_instance(executions[bare_index].judge, CodexCalibrationJudgeAdapter).capability_owner()
    assert delegate.identity == plan.judge and delegate.parameters == plan.parameters
    frames = _replace_judge(executions, bare_index, delegate)
    result = asyncio.run(execute_native_calibration(plan, frames))
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "invalid_calibration_execution"
    assert not result.judge_execution_performed and result.judge_invocation_count == 0
    assert events == []
    # Admission leaves every original adapter available for a valid run.
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


@pytest.mark.parametrize("nested_index", [0, 1])
def test_native_nested_wrapper_rejected_before_dispatch(tmp_path: Path, nested_index: int) -> None:
    """Reject unsupported nested delegates before any probe consumes provider work."""
    plan, executions, events = _native_batch(tmp_path)
    nested = _wrapped_invalid_owner(executions[nested_index].judge)
    # The unsupported nesting forwards matching metadata; identity alone cannot reject it.
    assert nested.identity == plan.judge and nested.parameters == plan.parameters
    frames = _replace_judge(executions, nested_index, nested)
    result = asyncio.run(execute_native_calibration(plan, frames))
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "invalid_calibration_execution"
    assert result.judge_invocation_count == 0 and not result.judge_execution_performed
    assert events == []
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


def _wrapped_invalid_owner(owner: object) -> CodexCalibrationJudgeAdapter:
    wrapper = CodexCalibrationJudgeAdapter.__new__(CodexCalibrationJudgeAdapter)
    object.__setattr__(wrapper, "delegate", owner)
    return wrapper


def test_native_wrapper_owner_rejected_without_attribute_access(tmp_path: Path) -> None:
    """Malformed wrapped owners cannot execute attributes during admission."""
    plan, executions, events = _native_batch(tmp_path)
    wrapped = _wrapped_invalid_owner(_unreadable_capability(events, "owner_attribute"))
    result = asyncio.run(execute_native_calibration(plan, _replace_judge(executions, 0, wrapped)))

    assert result.blocker is not None
    assert result.blocker.code == "invalid_calibration_execution" and events == []
    assert result.judge_invocation_count == 0 and not result.judge_execution_performed
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"


def test_native_wrapper_subclass_cannot_invoke_properties_during_admission(tmp_path: Path) -> None:
    """Only the concrete ownership record is inspected before safety admission."""
    plan, executions, events = _native_batch(tmp_path)

    class UnsafeWrapper(CodexCalibrationJudgeAdapter):
        """Fail if admission invokes an overridable ownership callback."""

        def capability_owner(self) -> CodexJudgeAdapter:
            events.append("ownership_callback")
            raise AssertionError("admission must not invoke this callback")

    alias = UnsafeWrapper(_fixture_instance(executions[0].judge, CodexCalibrationJudgeAdapter).capability_owner())
    result = asyncio.run(execute_native_calibration(plan, (replace(executions[0], judge=alias), executions[1])))
    assert result.blocker is not None
    assert result.blocker.code == "invalid_calibration_execution" and events == []


def test_native_wrapper_retains_keyword_construction_and_fixed_owner(tmp_path: Path) -> None:
    """Preserve the delegate keyword while preventing ownership reassignment."""
    _, executions, _ = _native_batch(tmp_path)
    delegate = _fixture_instance(executions[0].judge, CodexCalibrationJudgeAdapter).capability_owner()
    wrapped = CodexCalibrationJudgeAdapter(delegate=delegate)
    assert wrapped.capability_owner() is delegate
    with pytest.raises(AttributeError):
        type(wrapped).__setattr__(
            wrapped, "delegate", _fixture_instance(executions[1].judge, CodexCalibrationJudgeAdapter).capability_owner()
        )


@pytest.mark.parametrize("field", ["rubric_sha256", "assertion_contract_sha256"])
def test_native_rubric_drift_blocks_before_dispatch(tmp_path: Path, field: str) -> None:
    plan, executions, events = _native_batch(tmp_path)
    forged = plan.model_copy(update={field: "0" * 64})
    result = asyncio.run(execute_native_calibration(forged, executions))
    assert result.status == "blocked" and result.judge_invocation_count == 0 and events == []
    assert asyncio.run(execute_native_calibration(plan, executions)).status == "pass"
