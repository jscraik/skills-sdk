"""Execute held-out numeric calibration through the existing guarded judge lane."""

from __future__ import annotations

from collections.abc import Awaitable, Iterator
from dataclasses import dataclass, field
from typing import cast

from pydantic import ValidationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.live_selected_case import (
    SelectedCaseJudgeAdapter,
    SelectedCaseJudgeInput,
    _judge_bindings,
    execute_selected_case_with_judge,
)
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput, assess_pre_execution_safety
from skills_sdk.evaluation.selected_case import (
    SelectedCaseDefinition,
    _request_matches_definition,
    _revalidate_definition,
)
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.observed_calibration import (
    CalibrationJudgeVerdict,
    HeldOutCalibrationProbe,
    NativeCalibrationPlan,
    NativeCalibrationReceipt,
    ObservedCalibrationPlan,
    ObservedCalibrationProbeResult,
    ObservedCalibrationReceipt,
)
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers.call import TextProviderAdapter
from skills_sdk.providers.codex_judge import CodexCalibrationJudgeAdapter, CodexJudgeAdapter


@dataclass(frozen=True, slots=True)
class CalibrationTrialAdapters:
    """One trial's independently owned provider and judge capabilities."""

    provider: TextProviderAdapter
    judge: SelectedCaseJudgeAdapter


@dataclass(frozen=True, slots=True)
class CalibrationProbeExecution:
    """Private adapter capabilities; none are serialised into calibration receipts."""

    definition: SelectedCaseDefinition
    request: ProviderExecutionRequest
    inputs: SelectedCaseExecutionInput
    provider: TextProviderAdapter
    judge: SelectedCaseJudgeAdapter
    trial_adapters: tuple[CalibrationTrialAdapters, ...] = ()


def _trial_schedule(item: CalibrationProbeExecution) -> tuple[CalibrationTrialAdapters, ...]:
    """Return the initial adapter pair followed by the explicit later-trial pairs."""
    return (CalibrationTrialAdapters(item.provider, item.judge), *item.trial_adapters)


def _capability_schedule_problem(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]
) -> str | None:
    """Reject missing or aliased capabilities without reading adapter properties."""
    if type(executions) is not tuple or len(executions) != len(plan.probes):
        return "calibration_execution_coverage"
    seen: set[int] = set()
    for item in executions:
        problem = _trial_capability_problem(plan, item, seen)
        if problem is not None:
            return problem
    return None


def _trial_capability_problem(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, item: CalibrationProbeExecution, seen: set[int]
) -> str | None:
    if type(item) is not CalibrationProbeExecution:
        return "invalid_calibration_execution"
    trials = item.trial_adapters
    if type(trials) is not tuple or len(trials) != plan.parameters.trial_count - 1:
        return "calibration_trial_coverage"
    if not _has_canonical_trial_pairs(trials):
        return "invalid_calibration_execution"
    return _register_trial_owners(plan, item, seen)


def _has_canonical_trial_pairs(trials: tuple[CalibrationTrialAdapters, ...]) -> bool:
    return all(type(pair) is CalibrationTrialAdapters for pair in trials)


def _register_trial_owners(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, item: CalibrationProbeExecution, seen: set[int]
) -> str | None:
    for pair in _trial_schedule(item):
        problem = _pair_owner_problem(pair, seen, native=type(plan) is NativeCalibrationPlan)
        if problem is not None:
            return problem
    return None


def _pair_owner_problem(pair: CalibrationTrialAdapters, seen: set[int], *, native: bool) -> str | None:
    for capability in (pair.provider, pair.judge):
        problem = _register_capability(capability, seen)
        if problem is not None:
            return problem
    if native and issubclass(type(pair.judge), CodexJudgeAdapter):
        return "invalid_calibration_execution"
    return None


def _register_capability(capability: object, seen: set[int]) -> str | None:
    if issubclass(type(capability), CodexCalibrationJudgeAdapter):
        return _register_codex_owner(capability, seen)
    return _register_owner(capability, seen)


def _register_codex_owner(capability: object, seen: set[int]) -> str | None:
    if type(capability) is not CodexCalibrationJudgeAdapter:
        return "invalid_calibration_execution"
    owner = CodexCalibrationJudgeAdapter.capability_owner(capability)
    if not issubclass(type(owner), CodexJudgeAdapter):
        return "invalid_calibration_execution"
    return _register_owner(owner, seen)


def _register_owner(owner: object, seen: set[int]) -> str | None:
    if owner is None or id(owner) in seen:
        return "calibration_capability_reuse"
    seen.add(id(owner))
    return None


class _CalibrationJudge:
    """Bind one judge invocation to held-out probe evidence and trial settings."""

    def __init__(
        self,
        delegate: SelectedCaseJudgeAdapter,
        plan: ObservedCalibrationPlan | NativeCalibrationPlan,
        probe: HeldOutCalibrationProbe,
        trial: int,
    ) -> None:
        self.delegate = delegate
        self.plan = plan
        self.probe = probe
        self.trial = trial
        self.result: ObservedCalibrationProbeResult | None = None
        self.invoked = False

    @property
    def identity(self) -> ProviderIdentityV2:
        """Check actual adapter identity/settings only after the executor safety gate."""
        identity = ProviderIdentityV2.model_validate(
            ObservedCalibrationPlan.normalize_nested_models(self.delegate.identity)
        )
        raw_parameters = getattr(self.delegate, "parameters", None)
        parameter_model = (
            CodexNativeJudgeParameters if type(self.plan) is NativeCalibrationPlan else ScorerJudgeParameters
        )
        parameters = parameter_model.model_validate(ObservedCalibrationPlan.normalize_nested_models(raw_parameters))
        if identity != self.plan.judge or parameters != self.plan.parameters:
            raise ValueError("calibration judge identity or settings drifted")
        return identity

    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        """Keep labels in this harness; delegate receives only ordinary judge input."""
        if inputs.output_sha256 != self.probe.output_sha256:
            raise ValueError("held-out output drifted")
        callback = self.delegate.judge
        if not callable(callback):
            raise ValueError("calibration judge callback is not callable")
        identity_before = self.identity
        self.invoked = True
        raw = await callback(inputs)
        if self.identity != identity_before:
            raise ValueError("calibration judge identity drifted during invocation")
        verdict = CalibrationJudgeVerdict.model_validate(raw)
        self.result = self._trial_result(inputs, verdict)
        return verdict.evidence

    def _trial_result(
        self, inputs: SelectedCaseJudgeInput, verdict: CalibrationJudgeVerdict
    ) -> ObservedCalibrationProbeResult:
        return ObservedCalibrationProbeResult(
            probe_id=self.probe.probe_id,
            trial_index=self.trial,
            output_sha256=inputs.output_sha256,
            expected_label=self.probe.expected_label,
            predicted_label="pass" if verdict.score >= self.plan.policy.threshold else "fail",
            score=verdict.score,
            judge_result_sha256=canonical_json_sha256(verdict.model_dump(mode="json")),
        )

    async def cleanup(self) -> None:
        """Reuse the executor's bounded cleanup lifecycle."""
        if await cast(Awaitable[object], self.delegate.cleanup()) is not None:
            raise ValueError("calibration judge cleanup must resolve to None")


def _blocked(
    code: str,
    plan: ObservedCalibrationPlan | NativeCalibrationPlan | None,
    results: tuple[ObservedCalibrationProbeResult, ...] = (),
    invocation_count: int = 0,
    native: bool = False,
) -> ObservedCalibrationReceipt | NativeCalibrationReceipt:
    model = _receipt_model(native)
    evidence = _receipt_evidence(plan, results, invocation_count)
    blocker = PackageSafetyBlocker(
        code=code, message="Observed calibration requires complete bound execution evidence."
    )
    return model.model_validate({**evidence, "status": "blocked", "blocker": blocker})


def _receipt_model(native: bool) -> type[ObservedCalibrationReceipt] | type[NativeCalibrationReceipt]:
    return NativeCalibrationReceipt if native else ObservedCalibrationReceipt


def _receipt_evidence(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan | None,
    results: tuple[ObservedCalibrationProbeResult, ...],
    invocation_count: int,
) -> dict[str, object]:
    return {
        "plan": plan,
        "results": results,
        "judge_execution_performed": invocation_count > 0,
        "judge_invocation_count": invocation_count,
    }


def _preflight(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]
) -> str | None:
    """Validate the whole batch before accessing any host capability properties."""
    problem = _capability_schedule_problem(plan, executions)
    if problem is not None:
        return problem
    for item in executions:
        problem = _execution_preflight(plan, item)
        if problem is not None:
            return problem
    return None


def _execution_preflight(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, item: CalibrationProbeExecution
) -> str | None:
    if type(item) is not CalibrationProbeExecution or type(item.inputs) is not SelectedCaseExecutionInput:
        return "invalid_calibration_execution"
    definition = _revalidate_definition(item.definition)
    request = ProviderExecutionRequest.model_validate(ObservedCalibrationPlan.normalize_nested_models(item.request))
    if not _execution_matches_plan(plan, definition, request):
        return "calibration_candidate_or_rubric_mismatch"
    return _preflight_execution_input(item.inputs, definition, request)


def _execution_matches_plan(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan,
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
) -> bool:
    return (
        definition.scenario_set.candidate == plan.candidate
        and request.candidate == plan.candidate
        and definition.assertion_contract_sha256 == plan.assertion_contract_sha256
    )


def _preflight_execution_input(
    inputs: SelectedCaseExecutionInput, definition: SelectedCaseDefinition, request: ProviderExecutionRequest
) -> str | None:
    if canonical_json_sha256(inputs.payload) != request.input_sha256:
        return "calibration_input_mismatch"
    if not _request_matches_definition(definition, request, inputs.payload):
        return "calibration_request_mismatch"
    blocker = assess_pre_execution_safety(request, inputs.safety_evidence, package_root=definition._package_root)
    return blocker.code if blocker is not None else None


async def execute_scorer_calibration(
    plan: object, executions: tuple[CalibrationProbeExecution, ...]
) -> ObservedCalibrationReceipt:
    """Observe numeric judgments, then enforce held-out coverage and error policy.

    Adapters may be controlled offline implementations. Invocation is observed,
    not external authenticity; no receipt from this route authorises promotion.
    """
    result = await _execute_calibration(plan, executions, native=False)
    assert type(result) is ObservedCalibrationReceipt
    return result


async def execute_native_calibration(
    plan: object, executions: tuple[CalibrationProbeExecution, ...]
) -> NativeCalibrationReceipt:
    """Execute explicit native adapters through the same safety and first-stop gates."""
    result = await _execute_calibration(plan, executions, native=True)
    assert type(result) is NativeCalibrationReceipt
    return result


async def _execute_calibration(
    plan: object, executions: tuple[CalibrationProbeExecution, ...], *, native: bool
) -> ObservedCalibrationReceipt | NativeCalibrationReceipt:
    staged = _prepare_calibration(plan, executions, native=native)
    if isinstance(staged, (ObservedCalibrationReceipt, NativeCalibrationReceipt)):
        return staged
    if native and not await _native_adapters_are_bound(staged, executions):
        return _blocked("invalid_calibration_input", staged, native=True)
    return await _run_calibration_trials(staged, executions, native=native)


def _prepare_calibration(
    plan: object, executions: tuple[CalibrationProbeExecution, ...], *, native: bool
) -> ObservedCalibrationPlan | NativeCalibrationPlan | ObservedCalibrationReceipt | NativeCalibrationReceipt:
    parsed: ObservedCalibrationPlan | NativeCalibrationPlan | None = None
    plan_model = NativeCalibrationPlan if native else ObservedCalibrationPlan
    try:
        parsed = plan_model.model_validate(plan)
        problem = _preflight(parsed, executions)
    except (AttributeError, TypeError, ValueError, ContractError):
        return _blocked("invalid_calibration_input", parsed, native=native)
    if problem is not None:
        return _blocked(problem, parsed, native=native)
    return parsed


@dataclass(frozen=True, slots=True)
class _CalibrationTrial:
    probe: HeldOutCalibrationProbe
    execution: CalibrationProbeExecution
    index: int
    adapters: CalibrationTrialAdapters

    def judge(self, plan: ObservedCalibrationPlan | NativeCalibrationPlan) -> _CalibrationJudge:
        return _CalibrationJudge(self.adapters.judge, plan, self.probe, self.index)


def _scheduled_trials(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]
) -> Iterator[_CalibrationTrial]:
    for probe, execution in zip(plan.probes, executions, strict=True):
        for index, adapters in enumerate(_trial_schedule(execution)):
            yield _CalibrationTrial(probe, execution, index, adapters)


async def _native_adapters_are_bound(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]
) -> bool:
    for trial in _scheduled_trials(plan, executions):
        if not await _native_judge_is_bound(trial, plan):
            return False
    return True


async def _native_judge_is_bound(
    trial: _CalibrationTrial, plan: ObservedCalibrationPlan | NativeCalibrationPlan
) -> bool:
    judge = trial.adapters.judge
    if await _judge_bindings(judge) is None:
        return False
    if type(judge) is CodexCalibrationJudgeAdapter:
        owner = CodexCalibrationJudgeAdapter.capability_owner(judge)
        if await _judge_bindings(owner) is None:
            return False
    return await _judge_bindings(trial.judge(plan)) is not None


@dataclass(slots=True)
class _CalibrationProgress:
    results: list[ObservedCalibrationProbeResult] = field(default_factory=list)
    invocation_count: int = 0


async def _run_calibration_trials(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan,
    executions: tuple[CalibrationProbeExecution, ...],
    *,
    native: bool,
) -> ObservedCalibrationReceipt | NativeCalibrationReceipt:
    progress = _CalibrationProgress()
    for trial in list(_scheduled_trials(plan, executions)):
        problem = await _observe_trial(plan, trial, progress)
        if problem is not None:
            return _blocked(problem, plan, tuple(progress.results), progress.invocation_count, native)
    return _finish_calibration(plan, progress, native=native)


async def _observe_trial(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, trial: _CalibrationTrial, progress: _CalibrationProgress
) -> str | None:
    frame = trial.judge(plan)
    try:
        evaluation = await _judge_trial(trial, frame)
    except (AttributeError, TypeError, ValueError, ContractError):
        progress.invocation_count += int(frame.invoked)
        return "calibration_execution_failed"
    progress.invocation_count += int(frame.invoked)
    if evaluation.status == "blocked" or frame.result is None:
        return "calibration_execution_incomplete"
    progress.results.append(frame.result)
    return None


async def _judge_trial(trial: _CalibrationTrial, frame: _CalibrationJudge) -> EvaluationReceiptV2:
    item = trial.execution
    return await execute_selected_case_with_judge(
        item.definition, item.request, item.inputs, trial.adapters.provider, frame
    )


def _finish_calibration(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan, progress: _CalibrationProgress, *, native: bool
) -> ObservedCalibrationReceipt | NativeCalibrationReceipt:
    results = tuple(progress.results)
    evidence = _receipt_evidence(plan, results, progress.invocation_count)
    try:
        model = _receipt_model(native)
        return model.model_validate({**evidence, "status": "pass", "judge_execution_performed": True})
    except ValidationError:
        return _blocked("calibration_policy_failed", plan, results, progress.invocation_count, native)
