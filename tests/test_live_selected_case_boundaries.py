"""Cross-boundary provider and judge receipt regressions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from test_live_selected_case import _Judge, _Provider, _setup
from test_selected_case_evaluation import _evidence, _safety_for

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation import execute_selected_case, execute_selected_case_with_judge
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2, ScenarioSetV2
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import PackageSafetyEvidenceReceipt
from skills_sdk.providers import ProviderAdapterComplete
from tests.installed_observed_calibration_smoke import _fixture_present


@dataclass(slots=True)
class _DispatchFixture:
    definition: Any
    payload: dict[str, Any]
    request: ProviderExecutionRequest
    events: list[str]

    @classmethod
    def create(cls, root: Path) -> _DispatchFixture:
        return cls(*_setup(root))

    def selected_input(self, safety: Any) -> SelectedCaseExecutionInput:
        return SelectedCaseExecutionInput(self.payload, safety)

    def live(self, provider: _Provider, judge: _Judge) -> EvaluationReceiptV2:
        inputs = self.selected_input(_safety_for(self.definition, self.request))
        return asyncio.run(execute_selected_case_with_judge(self.definition, self.request, inputs, provider, judge))

    def observed(
        self,
        lane: str,
        request: ProviderExecutionRequest,
        inputs: Any,
        adapters: tuple[_ObservedProvider, _ObservedJudge],
    ) -> EvaluationReceiptV2:
        provider, judge = adapters
        if lane == "supplied":
            evidence = _evidence(self.definition, self.request, "behavior preserved")
            return asyncio.run(execute_selected_case(self.definition, request, inputs, provider, evidence))
        return asyncio.run(execute_selected_case_with_judge(self.definition, request, inputs, provider, judge))


def test_judge_failure_names_bound_judge_runner(tmp_path: Path) -> None:
    fixture = _DispatchFixture.create(tmp_path)
    request = fixture.request
    judge_identity = request.provider.model_copy(update={"adapter_id": "different-judge"})
    receipt = fixture.live(_Provider(request, fixture.events), _Judge(judge_identity, fixture.events, failure=True))
    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "judge_execution_failed"
    assert receipt.case_results[0].runner_id == "different-judge"


class _ValidMutatingProvider(_Provider):
    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        replacement = request.provider.model_copy(update={"model_id": "different-model"})
        object.__setattr__(request, "provider", replacement)
        return await super().complete(request, input_payload)


def test_provider_valid_internal_request_mutation_cannot_pass(tmp_path: Path) -> None:
    fixture = _DispatchFixture.create(tmp_path)
    request, events = fixture.request, fixture.events
    receipt = fixture.live(_ValidMutatingProvider(request, events), _Judge(request.provider, events))
    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "selected_case_request_mutated"
    assert events == ["provider", "provider_cleanup"]


class _UnserializableScenarioSet(ScenarioSetV2):
    def model_dump(self, *args: object, **kwargs: object) -> dict[str, object]:
        raise KeyError("private serializer failure")


def test_definition_serializer_failure_is_typed_before_dispatch(tmp_path: Path) -> None:
    fixture = _DispatchFixture.create(tmp_path)
    definition, request, events = fixture.definition, fixture.request, fixture.events
    forged_set = _UnserializableScenarioSet.model_construct(**definition.scenario_set.model_dump(mode="python"))
    forged_definition = replace(definition, scenario_set=forged_set)
    selected = fixture.selected_input(_safety_for(definition, request))
    with pytest.raises(ContractError, match="invalid_selected_case_definition"):
        asyncio.run(
            execute_selected_case_with_judge(
                forged_definition, request, selected, _Provider(request, events), _Judge(request.provider, events)
            )
        )
    assert events == []


class _MalformedErrorProvider(_Provider):
    def __init__(self, request: ProviderExecutionRequest, events: list[str], code: object) -> None:
        super().__init__(request, events)
        self.code = code

    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        del request, input_payload
        self.events.append("provider")
        raise ContractError(cast(str, self.code), "private host failure")


@pytest.mark.parametrize("malformed_code", ["provider timeout", 42])
def test_host_contract_error_code_is_normalized_after_cleanup(tmp_path: Path, malformed_code: object) -> None:
    fixture = _DispatchFixture.create(tmp_path)
    request, events = fixture.request, fixture.events
    receipt = fixture.live(_MalformedErrorProvider(request, events, malformed_code), _Judge(request.provider, events))
    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "invalid_provider_error_code"
    assert events == ["provider", "provider_cleanup"]


class _ObservedProvider(_Provider):
    @property
    def descriptor(self) -> TextProviderAdapterDescriptor:
        self.events.append("provider_descriptor")
        return self._descriptor

    @descriptor.setter
    def descriptor(self, value: TextProviderAdapterDescriptor) -> None:
        self._descriptor = value


class _ObservedJudge(_Judge):
    @property
    def identity(self) -> ProviderIdentityV2:
        self.events.append("judge_identity")
        return self._identity

    @identity.setter
    def identity(self, value: ProviderIdentityV2) -> None:
        self._identity = value


@pytest.mark.parametrize("lane", ["supplied", "live-judge"])
@pytest.mark.parametrize("mutation", ["missing", "wrong-upstream", "stale", "future", "incomplete-checklist"])
def test_safety_rejections_precede_all_adapter_properties_and_recover(tmp_path: Path, lane: str, mutation: str) -> None:
    fixture = _DispatchFixture.create(tmp_path)
    request, events = fixture.request, fixture.events
    evidence = _safety_for(fixture.definition, request)
    changed, broken = _mutate_safety_binding(request, evidence.model_dump(mode="json"), mutation)
    adapters = _ObservedProvider(request, events), _ObservedJudge(request.provider, events)
    receipt = fixture.observed(lane, changed, fixture.selected_input(broken), adapters)
    assert receipt.status == "blocked"
    assert events == []
    recovered = fixture.observed(lane, request, fixture.selected_input(evidence), adapters)
    assert recovered.status == "pass"
    _assert_adapter_access(events, lane)


def _mutate_safety_binding(
    request: ProviderExecutionRequest, broken: dict[str, Any], mutation: str
) -> tuple[ProviderExecutionRequest, dict[str, Any] | None]:
    if mutation == "missing":
        return request, None
    if mutation == "wrong-upstream":
        broken["safety_receipt"]["input_receipt_id"] = "other-upstream"
    elif mutation in {"stale", "future"}:
        request = _bind_safety_at_other_time(request, broken["safety_receipt"], past=mutation == "stale")
    elif mutation == "incomplete-checklist":
        broken["checklist"].pop()
    return request, broken


def _bind_safety_at_other_time(
    request: ProviderExecutionRequest, safety_receipt: dict[str, Any], *, past: bool
) -> ProviderExecutionRequest:
    offset = timedelta(seconds=-7200 if past else 7200)
    safety_receipt["observed_at"] = (request.prepared_at + offset).isoformat()
    normalized = PackageSafetyEvidenceReceipt.model_validate(safety_receipt).model_dump(mode="json")
    return request.model_copy(update={"package_safety_receipt_sha256": canonical_json_sha256(normalized)})


def _assert_adapter_access(events: list[str], lane: str) -> None:
    assert "provider_descriptor" in events and "provider" in events
    if lane == "live-judge":
        assert "judge_identity" in events and "judge" in events


@pytest.mark.parametrize("lane", ["supplied", "live-judge"])
def test_id_only_old_request_cannot_dispatch(tmp_path: Path, lane: str) -> None:
    fixture = _DispatchFixture.create(tmp_path)
    request, events = fixture.request, fixture.events
    adapters = _ObservedProvider(request, events), _ObservedJudge(request.provider, events)
    receipt = fixture.observed(lane, request, fixture.payload, adapters)
    assert receipt.status == "blocked"
    assert _fixture_present(receipt.case_results[0].blocker).code == "package_safety_evidence_required"
    assert events == []
