"""Guard matched callback streams, judgments, and current plugin evidence."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any, cast

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
from skills_sdk.evaluation.matched_admission import MatchedVariantExecution, _require_plugin_safety
from skills_sdk.evaluation.matched_calibration import DimensionalJudgeAdapter, _DimensionalCalibrationJudge
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext, _request_matches_plugin_context
from skills_sdk.evaluation.selected_case import SelectedCaseDefinition
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedLaneSpec
from skills_sdk.models.matched_ingress import _canonical_matched_input
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers import JsonValue, ProviderAdapterComplete
from skills_sdk.providers.types import ProviderAdapterStreamItem
from skills_sdk.validation.yaml_cache import yaml_parse_scope

if TYPE_CHECKING:
    from skills_sdk.evaluation.matched_execution import _RuntimeBudget


def _callback_scope[**P, T](call: Callable[P, Awaitable[T]]) -> Callable[P, Coroutine[object, object, T]]:
    """Reuse exact-text parsing between guards in one scheduled callback."""

    @wraps(call)
    async def scoped(*args: P.args, **kwargs: P.kwargs) -> T:
        with yaml_parse_scope(reuse_current=True):
            try:
                return await call(*args, **kwargs)
            except ContractError as error:
                # Propagate frozen errors outside contextlib's traceback handling.
                failure = error
        raise failure

    return scoped


class _MatchedProvider:
    def __init__(
        self, delegate: Any, specification: MatchedLaneSpec, budget: _RuntimeBudget, guard: _PluginGuard
    ) -> None:
        self.delegate, self.specification, self.budget, self.invocations = delegate, specification, budget, 0
        self.guard = guard
        self._stream_iterator: AsyncIterator[ProviderAdapterStreamItem] | None = None

    @property
    def descriptor(self) -> TextProviderAdapterDescriptor:
        # This is also the entry guard for complete and stream, before any delegate access.
        self.guard.check()
        descriptor = TextProviderAdapterDescriptor.model_validate(_canonical_matched_input(self.delegate.descriptor))
        parameters = ScorerJudgeParameters.model_validate(_canonical_matched_input(self.delegate.parameters))
        if (
            descriptor.provider != self.specification.generator
            or descriptor.mode != self.specification.generator_mode
            or parameters != self.specification.generator_parameters
        ):
            raise ValueError("matched generator identity, mode or settings changed")
        return descriptor

    @_callback_scope
    async def complete(self, request: object, input_payload: JsonValue) -> ProviderAdapterComplete:
        before = self.descriptor
        callback = self.delegate.complete
        if not callable(callback):
            raise ValueError("matched generator callback is unavailable")
        self.guard.check()
        self.budget.begin("provider")
        self.invocations += 1
        result = await callback(request, input_payload)
        self.guard.check()
        self.budget.finish()
        if self.descriptor != before:
            raise ValueError("matched generator changed during its callback")
        return result

    async def cleanup(self) -> None:
        try:
            iterator, self._stream_iterator = self._stream_iterator, None
            close = getattr(iterator, "aclose", None)
            if callable(close):
                await close()
        finally:
            if await self.delegate.cleanup() is not None:
                raise ValueError("matched provider cleanup must resolve to None")

    @_callback_scope
    async def stream(self, request: object, input_payload: JsonValue) -> AsyncIterator[ProviderAdapterStreamItem]:
        """Preserve descriptor-selected pull streaming with one counted invocation."""
        before = self.descriptor
        callback = self.delegate.stream
        if not callable(callback):
            raise ValueError("matched generator stream callback is unavailable")
        self.guard.check()
        self.budget.begin("provider")
        self.invocations += 1
        iterator = await callback(request, input_payload)
        self._stream_iterator = iterator
        self._check_stream_binding(before, "matched stream identity changed while opening")
        return self._guarded_pulls(iterator, before)

    async def _guarded_pulls(
        self, iterator: AsyncIterator[ProviderAdapterStreamItem], before: TextProviderAdapterDescriptor
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        while True:
            self._check_stream_binding(before, "matched stream identity changed before a pull")
            try:
                value = await anext(iterator)
            except StopAsyncIteration:
                return
            self._check_stream_binding(before, "matched stream identity changed during a pull")
            yield value

    def _check_stream_binding(self, before: TextProviderAdapterDescriptor, message: str) -> None:
        self.guard.check()
        self.budget.finish()
        if self.descriptor != before:
            raise ValueError(message)


class _BudgetedJudgeDelegate:
    """Place the shared guard immediately around the actual judge delegate call."""

    def __init__(self, delegate: Any, budget: _RuntimeBudget, guard: _PluginGuard) -> None:
        self.delegate, self.budget = delegate, budget
        self.guard = guard

    @property
    def identity(self) -> object:
        return self.delegate.identity

    @property
    def parameters(self) -> object:
        return self.delegate.parameters

    @_callback_scope
    async def judge(self, inputs: object) -> object:
        self.guard.check()
        callback = self.delegate.judge
        if not callable(callback):
            raise ValueError("matched judge callback is unavailable")
        self.guard.check()
        self.budget.begin("judge")
        result = await callback(inputs)
        self.guard.check()
        self.budget.finish()
        return result

    async def cleanup(self) -> None:
        if await self.delegate.cleanup() is not None:
            raise ValueError("matched judge cleanup must resolve to None")


class _MatchedJudge:
    def __init__(
        self,
        delegate: Any,
        plan: MatchedComparisonPlan,
        specification: MatchedLaneSpec,
        budget: _RuntimeBudget,
        guard: _PluginGuard,
    ) -> None:
        self.delegate, self.specification, self.budget = delegate, specification, budget
        self.guard = guard
        self.dimensions = _DimensionalCalibrationJudge(
            cast(DimensionalJudgeAdapter, _BudgetedJudgeDelegate(delegate, budget, guard)), plan.rubric
        )

    @property
    def invocations(self) -> int:
        return self.dimensions.invocations

    @property
    def identity(self) -> ProviderIdentityV2:
        self.guard.check()
        identity = ProviderIdentityV2.model_validate(_canonical_matched_input(self.delegate.identity))
        parameters = ScorerJudgeParameters.model_validate(_canonical_matched_input(self.delegate.parameters))
        if identity != self.specification.judge or parameters != self.specification.judge_parameters:
            raise ValueError("matched judge identity or settings changed")
        return identity

    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        before = self.identity
        verdict = await self.dimensions.judge(inputs)
        if self.identity != before:
            raise ValueError("matched judge changed during its callback")
        return verdict.evidence

    async def cleanup(self) -> None:
        await self.dimensions.cleanup()


@dataclass(slots=True)
class _PluginGuard:
    """Recapture complete plugin source and safety at each private callback boundary."""

    item: MatchedVariantExecution
    blocker_code: str | None = None

    def _fail(self, code: str) -> None:
        self.blocker_code = self.blocker_code or code
        raise ContractError(code, "Matched execution requires unchanged plugin source and safety.")

    def matches(
        self, definition: SelectedCaseDefinition, request: ProviderExecutionRequest, payload: JsonValue
    ) -> bool:
        try:
            context = cast(PluginExecutionContext, self.item.plugin_context)
            matched = _request_matches_plugin_context(definition, request, payload, context)
        except (AttributeError, TypeError, ValueError, ContractError):
            matched = False
        if not matched:
            self._fail("matched_plugin_source_changed")
        return True

    def check(self) -> None:
        # Provider scheduling can enter a different task from the lane owner.
        # Retain parsing only for this synchronous guard, never a source verdict.
        failure: ContractError | None = None
        with yaml_parse_scope(reuse_current=True):
            try:
                self.matches(self.item.definition, self.item.request, self.item.inputs.payload)
                self._require_current_plugin_safety()
            except ContractError as error:
                # contextlib rewrites tracebacks; ContractError is frozen.
                failure = error
        if failure is not None:
            raise failure

    def _require_current_plugin_safety(self) -> None:
        try:
            _require_plugin_safety(self.item)
        except (AttributeError, TypeError, ValueError, ContractError):
            self._fail("matched_plugin_safety_changed")
