"""Offline adapters that supply compiled profile settings with drift guards."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable
from dataclasses import replace
from typing import Literal, Protocol, cast

from skills_sdk.core.errors import ContractError
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_ingress import _canonical_matched_input
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers._codex_profile_binding import _CodexProfileSource
from skills_sdk.providers._codex_profile_invocation import _CodexProfileInvocation, _compile_codex_profile
from skills_sdk.providers.types import JsonValue, ProviderAdapterComplete, ProviderAdapterStreamItem


class _ProfiledDriver(Protocol):
    async def cleanup(self) -> None: ...


class _ProfiledCompleteDriver(_ProfiledDriver, Protocol):
    async def complete(
        self, invocation: _CodexProfileInvocation, request: ProviderExecutionRequest, payload: JsonValue
    ) -> ProviderAdapterComplete: ...


class _ProfiledStreamingDriver(_ProfiledDriver, Protocol):
    async def stream(
        self, invocation: _CodexProfileInvocation, request: ProviderExecutionRequest, payload: JsonValue
    ) -> AsyncIterator[ProviderAdapterStreamItem]: ...


class _ProfiledJudgeDriver(_ProfiledDriver, Protocol):
    async def judge(self, invocation: _CodexProfileInvocation, inputs: object) -> object: ...


class _CodexProfiledAdapterBase:
    """Apply an explicit invocation to an injected driver, with drift checks.

    This implements the existing offline adapter contract, not a live Codex client.
    The surrounding SDK execution route owns source safety, budgets and cleanup.
    """

    _mode: Literal["complete", "stream"] = "complete"
    _role: Literal["generator", "judge"] = "generator"

    def __init__(self, plan: object, source: _CodexProfileSource, driver: _ProfiledDriver) -> None:
        self.plan = MatchedComparisonPlan.model_validate(plan)
        self.source, self.driver = source, driver
        self._invocation = _compile_codex_profile(self.plan, source, self._role)
        self._lane = self.plan.lanes[0 if source.name == "oss-local.config.toml" else 1]
        self._source_snapshot = self._source_values()
        self._plan_snapshot = self.plan.model_dump_json()
        self._lane_snapshot = self._lane.model_dump_json()
        self._role_snapshot = self._role
        self._invocation_snapshot = replace(self._invocation, binding=replace(self._invocation.binding))
        self._stream_iterator: AsyncIterator[ProviderAdapterStreamItem] | None = None
        if self._role == "generator" and self._lane.generator_mode != self._mode:
            raise ContractError("model_profile_mode_unsupported", "adapter mode must match the frozen lane")

    def _check(self) -> _CodexProfileInvocation:
        # Immutable bytes compare by identity in the unchanged case. No catalogue
        # parsing, hashing or configuration serialisation belongs in stream pulls.
        if self._source_values() != self._source_snapshot or not self._plan_matches_snapshot():
            raise _profile_changed()
        if not self._invocation_matches_snapshot():
            raise _profile_changed()
        return self._invocation

    def _plan_matches_snapshot(self) -> bool:
        return (
            type(self.plan) is MatchedComparisonPlan
            and self.plan.model_dump_json() == self._plan_snapshot
            and self._lane.model_dump_json() == self._lane_snapshot
        )

    def _invocation_matches_snapshot(self) -> bool:
        return self._role == self._role_snapshot and self._invocation == self._invocation_snapshot

    def _source_values(self) -> tuple[object, ...]:
        source = self.source
        if type(source) is not _CodexProfileSource or type(source.name) is not str:
            raise _profile_changed()
        dependencies = (source.provider_bytes, source.catalogue_bytes, source.defaults_bytes)
        if type(source.profile_bytes) is not bytes or not all(map(_optional_supplied_bytes, dependencies)):
            raise _profile_changed()
        return (source.name, source.profile_bytes, *dependencies)

    @property
    def descriptor(self) -> TextProviderAdapterDescriptor:
        self._check()
        if self._role != "generator":
            raise ContractError("model_profile_role_mismatch", "a judge is not a generation adapter")
        return TextProviderAdapterDescriptor(provider=self._lane.generator, mode=self._mode)

    @property
    def parameters(self) -> ScorerJudgeParameters:
        self._check()
        if self._role == "generator":
            return self._lane.generator_parameters
        return cast(ScorerJudgeParameters, self._lane.judge_parameters)

    def _request(self, request: ProviderExecutionRequest) -> ProviderExecutionRequest:
        current_request = ProviderExecutionRequest.model_validate(_canonical_matched_input(request))
        if current_request.provider != self.descriptor.provider or current_request.status != "prepared":
            raise ContractError("model_profile_request_mismatch", "request must bind the selected prepared model")
        return current_request

    async def cleanup(self) -> None:
        try:
            iterator, self._stream_iterator = self._stream_iterator, None
            close = getattr(iterator, "aclose", None)
            if callable(close):
                await close()
        finally:
            if await cast(Awaitable[object], self.driver.cleanup()) is not None:
                raise ContractError("model_profile_cleanup_invalid", "profile driver cleanup must return None")


def _profile_changed() -> ContractError:
    return ContractError("model_profile_binding_changed", "rebind changed profile inputs before execution")


def _optional_supplied_bytes(value: object) -> bool:
    return value is None or type(value) is bytes


class _CodexProfiledCompleteAdapter(_CodexProfiledAdapterBase):
    driver: _ProfiledCompleteDriver

    async def complete(self, request: ProviderExecutionRequest, input_payload: JsonValue) -> ProviderAdapterComplete:
        invocation = self._check()
        current_request = self._request(request)
        callback = self.driver.complete
        self._check()
        result = await callback(invocation, current_request, input_payload)
        self._check()
        return result


class _CodexProfiledStreamingAdapter(_CodexProfiledAdapterBase):
    driver: _ProfiledStreamingDriver
    _mode: Literal["complete", "stream"] = "stream"

    async def stream(
        self, request: ProviderExecutionRequest, input_payload: JsonValue
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        invocation = self._check()
        current_request = self._request(request)
        callback = self.driver.stream
        self._check()
        iterator = await callback(invocation, current_request, input_payload)
        self._stream_iterator = iterator
        self._check()

        return self._guarded_stream(iterator)

    async def _guarded_stream(
        self, iterator: AsyncIterator[ProviderAdapterStreamItem]
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        while True:
            self._check()
            try:
                value = await anext(iterator)
            except StopAsyncIteration:
                self._check()
                return
            self._check()
            yield value


class _CodexProfiledJudgeAdapter(_CodexProfiledAdapterBase):
    """Pass judge-specific settings without changing dimensional verdict validation."""

    driver: _ProfiledJudgeDriver
    _role: Literal["generator", "judge"] = "judge"

    @property
    def identity(self) -> ProviderIdentityV2:
        self._check()
        return self._lane.judge

    async def judge(self, inputs: object) -> object:
        invocation = self._check()
        callback = self.driver.judge
        self._check()
        result = await callback(invocation, inputs)
        self._check()
        return result
