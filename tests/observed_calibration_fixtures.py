"""Controlled observed calibration batches, adapters, and host inputs."""

from __future__ import annotations

import hashlib
from collections import UserDict
from dataclasses import fields, replace
from pathlib import Path
from types import new_class
from typing import Never

from pydantic import BaseModel, model_serializer
from test_live_selected_case import _Provider, _setup
from test_selected_case_evaluation import _evidence, _safety_for

from skills_sdk.evaluation import SelectedCaseDefinition
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
from skills_sdk.evaluation.observed_calibration import (
    CalibrationProbeExecution,
    CalibrationTrialAdapters,
)
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.observed_calibration import (
    CalibrationJudgeVerdict,
    ObservedCalibrationPlan,
    ObservedCalibrationReceipt,
)
from skills_sdk.models.pre_execution_safety import PreExecutionSafetyEvidence
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers.types import JsonValue


class NumericJudge:
    """Controlled callback returns a bound verdict, never reads held-out labels."""

    def __init__(
        self, definition: SelectedCaseDefinition, request: ProviderExecutionRequest, score: float, events: list[str]
    ) -> None:
        self.definition = definition
        self.request = request
        self.score = score
        self.events = events
        self.identity = request.provider
        self.parameters: ScorerJudgeParameters | CodexNativeJudgeParameters = ScorerJudgeParameters(
            model=self.identity.model_id, temperature=0.0, trial_count=1
        )

    async def judge(self, inputs: object) -> object:
        return self._verdict(inputs)

    def _verdict(self, inputs: object) -> CalibrationJudgeVerdict:
        assert isinstance(inputs, SelectedCaseJudgeInput)
        self.events.append("numeric_judge")
        assert "expected_label" not in {item.name for item in fields(inputs)}
        assert "expected_label" not in str(inputs.request.model_dump(mode="json"))
        evidence = _evidence(self.definition, self.request, inputs.output_text)
        if self.score < 0.5:
            evidence = evidence.model_copy(update={"satisfied_assertion_ids": ()})
        return CalibrationJudgeVerdict(evidence=evidence, score=self.score)

    async def cleanup(self) -> None:
        self.events.append("numeric_judge_cleanup")


_PROBES = (
    ("held-out-positive", "behavior preserved", "pass", 0.9),
    ("held-out-negative", "incorrect held-out output", "fail", 0.1),
)
_POLICY = {
    "threshold": 0.5,
    "minimum_examples": 2,
    "minimum_true_positives": 1,
    "minimum_true_negatives": 1,
    "max_false_positives": 0,
    "max_false_negatives": 0,
}


def _plan(definition: SelectedCaseDefinition, request: ProviderExecutionRequest) -> ObservedCalibrationPlan:
    candidate = request.candidate.model_dump(mode="json")
    return ObservedCalibrationPlan.model_validate(
        {
            "candidate": candidate,
            "scorer": _scorer(candidate),
            "judge": request.provider.model_dump(mode="json"),
            "parameters": {"model": request.provider.model_id, "temperature": 0.0, "trial_count": 1},
            "assertion_contract_sha256": definition.assertion_contract_sha256,
            "policy": _POLICY,
            "probes": _probe_payloads(),
        }
    )


def _scorer(candidate: dict[str, object]) -> dict[str, object]:
    return {
        "candidate": candidate,
        "scorer_id": "fixture-calibrator",
        "scorer_type": "llm_judge",
        "version_or_digest": "v1",
        "pass_threshold": 0.5,
        "deterministic_checks_first": True,
        "calibration_required": True,
        "calibration_probe_ids": [name for name, _, _, _ in _PROBES],
    }


def _probe_payloads() -> list[dict[str, str]]:
    return [
        {"probe_id": name, "output_sha256": hashlib.sha256(text.encode()).hexdigest(), "expected_label": label}
        for name, text, label, _ in _PROBES
    ]


def _probe_execution(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    inputs: SelectedCaseExecutionInput,
    events: list[str],
    text: str,
    score: float,
) -> CalibrationProbeExecution:
    provider = _Provider(request, events, text)
    judge = NumericJudge(definition, request, score, events)
    return CalibrationProbeExecution(definition, request, inputs, provider, judge)


def _host_execution(item: CalibrationProbeExecution) -> dict[str, object]:
    safety = item.inputs.safety_evidence
    assert isinstance(safety, PreExecutionSafetyEvidence) and isinstance(item.provider, _Provider)
    return {
        "case_id": item.request.case_id,
        "mode": "release",
        "request": item.request.model_dump(mode="json"),
        "input_payload": item.inputs.payload,
        "safety_evidence": safety.model_dump(mode="json"),
        "provider": _host_provider(item.provider),
        "judge": _host_judge(item),
    }


def _host_provider(provider: _Provider) -> dict[str, object]:
    return {
        "descriptor": provider.descriptor.model_dump(mode="json"),
        "output_text": provider.text,
        "evidence_refs": ["evidence/provider-result.json"],
    }


def _host_judge(item: CalibrationProbeExecution) -> dict[str, object]:
    assert isinstance(item.provider, _Provider) and isinstance(item.judge, NumericJudge)
    evidence = _evidence(item.definition, item.request, item.provider.text)
    return {
        "identity": item.judge.identity.model_dump(mode="json"),
        "parameters": item.judge.parameters.model_dump(mode="json"),
        "verdict": {"evidence": evidence.model_dump(mode="json"), "score": item.judge.score},
    }


def _with_trial_adapters(
    item: CalibrationProbeExecution, parameters: ScorerJudgeParameters
) -> CalibrationProbeExecution:
    assert isinstance(item.judge, NumericJudge)
    item.judge.parameters = parameters
    pairs = tuple(_trial_pair(item, parameters) for _ in range(parameters.trial_count - 1))
    return replace(item, trial_adapters=pairs)


def _trial_pair(item: CalibrationProbeExecution, parameters: ScorerJudgeParameters) -> CalibrationTrialAdapters:
    assert isinstance(item.provider, _Provider) and isinstance(item.judge, NumericJudge)
    judge = type(item.judge)(item.definition, item.request, item.judge.score, item.judge.events)
    judge.parameters = parameters
    return CalibrationTrialAdapters(_Provider(item.request, item.provider.events, item.provider.text), judge)


class InvalidCleanupJudge(NumericJudge):
    """Expose a numeric judge whose cleanup violates the adapter contract."""

    def __init__(
        self, definition: SelectedCaseDefinition, request: ProviderExecutionRequest, score: float, events: list[str]
    ) -> None:
        super().__init__(definition, request, score, events)
        object.__setattr__(self, "cleanup", self._invalid_cleanup)

    async def _invalid_cleanup(self) -> bool:
        """Record cleanup and return a non-None result to trigger rejection."""
        self.events.append("invalid_cleanup")
        return False


def _valid_verdict(execution: CalibrationProbeExecution) -> CalibrationJudgeVerdict:
    return CalibrationJudgeVerdict(
        evidence=_evidence(execution.definition, execution.request, "behavior preserved"), score=0.9
    )


def _calibration_models(
    plan: ObservedCalibrationPlan, receipt: ObservedCalibrationReceipt, execution: CalibrationProbeExecution
) -> dict[str, BaseModel]:
    return {
        "plan": plan,
        "probe": plan.probes[0],
        "verdict": _valid_verdict(execution),
        "receipt": receipt,
        "result": receipt.results[0],
    }


def _noncanonical_identity(identity: BaseModel, calls: list[str], mutation: str) -> BaseModel:
    if mutation == "subclass":
        return _masked_model(identity, calls).model_copy(update={"provider_kind": "bogus"})
    return identity.model_copy(update={"provider_id": b"synthetic-provider"})


def _batch(
    root: Path, provider_identity: ProviderIdentityV2 | None = None
) -> tuple[ObservedCalibrationPlan, tuple[CalibrationProbeExecution, ...], list[str]]:
    definition, source_payload, request, events = _setup(root)
    payload: dict[str, JsonValue] = dict(source_payload)
    if provider_identity is not None:
        request = request.model_copy(update={"provider": provider_identity})
    plan = _plan(definition, request)
    inputs = SelectedCaseExecutionInput(payload, _safety_for(definition, request))
    executions = tuple(
        _probe_execution(definition, request, inputs, events, text, score) for _, text, _, score in _PROBES
    )
    return plan, executions, events


def _host_input(plan: ObservedCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]) -> dict[str, object]:
    """Retain controlled fixture inputs for source and installed CLI proof."""
    return {
        "plan": plan.model_dump(mode="json"),
        "executions": [_host_execution(item) for item in executions],
    }


def _repeat_trials(
    plan: ObservedCalibrationPlan, executions: tuple[CalibrationProbeExecution, ...]
) -> tuple[CalibrationProbeExecution, ...]:
    """Align fixture judge settings and allocate distinct adapters for later trials."""
    return tuple(_with_trial_adapters(item, plan.parameters) for item in executions)


class PropertyFailureJudge(NumericJudge):
    """Obtaining a capability is not invoking it."""

    @property
    def judge(self) -> Never:
        self.events.append("judge_property")
        raise ValueError("unavailable callback")


class CallbackFailureJudge(NumericJudge):
    """A failed actual invocation must still be counted."""

    async def judge(self, inputs: object) -> object:
        self.events.append("failed_callback")
        raise ValueError("callback failed")


class SettingsDriftJudge(NumericJudge):
    """A changed parameter cannot retain a previously checked binding."""

    async def judge(self, inputs: object) -> object:
        self.parameters = self.parameters.model_copy(update={"temperature": 1.0})
        return await super().judge(inputs)


class LastTrialFailureJudge(NumericJudge):
    """Retain genuine final-trial failure while rejecting fabricated completion."""

    async def judge(self, inputs: object) -> object:
        previous = self.events.count("last_trial_judge")
        self.events.append("last_trial_judge")
        if previous:
            raise ValueError("last trial failed")
        return await super().judge(inputs)


class BooleanScoreJudge(NumericJudge):
    """A copied callback verdict must retain its invalid boolean provenance."""

    async def judge(self, inputs: object) -> object:
        verdict = self._verdict(inputs)
        return verdict.model_copy(update={"score": True})


def _masked_model(value: BaseModel, calls: list[str]) -> BaseModel:
    """A caller serializer must not replace raw members at a contract boundary."""

    @model_serializer(mode="plain")
    def mask_members(self: BaseModel) -> dict[str, object]:
        calls.append("serializer")
        return value.model_dump(mode="python")

    def populate(namespace: dict[str, object]) -> None:
        namespace.update(__module__=__name__, mask_members=mask_members)

    caller_model: type[BaseModel] = new_class("CallerModel", (type(value),), exec_body=populate)
    return caller_model.model_construct(**value.__dict__)


class NoncanonicalVerdictJudge(NumericJudge):
    """Actual invocation cannot turn a caller subclass into canonical evidence."""

    async def judge(self, inputs: object) -> object:
        verdict = self._verdict(inputs)
        return _masked_model(verdict, self.events)


class MappingVerdictJudge(NumericJudge):
    """A mapping view must not defer hidden model validation to a frozen family."""

    async def judge(self, inputs: object) -> object:
        verdict = self._verdict(inputs)
        hidden = _masked_model(verdict.evidence.provider, self.events)
        view = UserDict({**verdict.evidence.model_dump(mode="json"), "provider": hidden})
        return {"evidence": view, "score": verdict.score}
