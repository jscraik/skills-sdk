"""Explicit profile inputs for the existing supplied-offline matched CLI."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from typing import Any, Literal, cast

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeAdapter
from skills_sdk.evaluation.matched_admission import (
    MatchedCaseExecution,
    MatchedProviderAdapter,
    MatchedTrialAdapters,
    MatchedVariantExecution,
)
from skills_sdk.evaluation.matched_calibration import DimensionalJudgeAdapter
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution, CalibrationTrialAdapters
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.providers import JsonValue, ProviderAdapterComplete, ProviderAdapterStreamItem
from skills_sdk.providers.codex_profiles import (
    CodexProfiledCompleteAdapter,
    CodexProfiledJudgeAdapter,
    CodexProfiledStreamingAdapter,
    CodexProfileInvocation,
    CodexProfileSource,
    compile_codex_profile,
)

_PROFILE_FIELDS = {"name", "profile_toml", "provider_toml", "catalogue_json", "defaults_toml", "configuration_sha256"}


def _source(raw: object) -> tuple[CodexProfileSource, str]:
    from skills_sdk.cli.matched_offline import _object

    data = _object(raw, _PROFILE_FIELDS)
    digest = _configuration_digest(data["configuration_sha256"])
    source = CodexProfileSource(
        cast(str, data["name"]),
        _profile_text(data["profile_toml"]),
        _optional_profile_text(data["provider_toml"]),
        _optional_profile_text(data["catalogue_json"]),
        _optional_profile_text(data["defaults_toml"]),
    )
    return source, digest


def _configuration_digest(value: object) -> str:
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("profile fixture requires its expected configuration digest")
    return value


def _optional_profile_text(value: object) -> bytes | None:
    return None if value is None else _profile_text(value)


def _profile_text(value: object) -> bytes:
    if type(value) is not str or len(value) > 1_048_576:
        raise ValueError("profile fixture inputs must be explicit bounded text or null")
    return value.encode("utf-8")


@dataclass(frozen=True, slots=True)
class _ProfileFixtureDriver:
    delegate: Any
    expected_sha256: str

    def _check(self, invocation: CodexProfileInvocation) -> None:
        if invocation.configuration_sha256 != self.expected_sha256:
            raise ContractError(
                "model_profile_fixture_mismatch", "fixture does not match the compiled profile configuration"
            )

    async def complete(
        self, invocation: CodexProfileInvocation, request: object, payload: JsonValue
    ) -> ProviderAdapterComplete:
        self._check(invocation)
        return await self.delegate.complete(request, payload)

    async def stream(
        self, invocation: CodexProfileInvocation, request: object, payload: JsonValue
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        self._check(invocation)
        return await self.delegate.stream(request, payload)

    async def judge(self, invocation: CodexProfileInvocation, inputs: object) -> object:
        self._check(invocation)
        return await self.delegate.judge(inputs)

    async def cleanup(self) -> None:
        return await self.delegate.cleanup()


@dataclass(frozen=True, slots=True)
class _ProfileSelection:
    plan: MatchedComparisonPlan
    generator: tuple[CodexProfileSource, str]
    judge: tuple[CodexProfileSource, str]

    def trial(self, original: _TrialFixture) -> MatchedTrialAdapters:
        provider = self._provider(original)
        judge = self._judge(original)
        if not _settings_match(original, provider, judge):
            raise ValueError("profile fixture identity or settings do not match the frozen lane")
        return MatchedTrialAdapters(provider, judge)

    def _provider(self, original: _TrialFixture) -> MatchedProviderAdapter:
        source, expected = self.generator
        delegate = original.provider
        factory = (
            CodexProfiledStreamingAdapter if delegate.descriptor.mode == "stream" else CodexProfiledCompleteAdapter
        )
        adapter = factory(self.plan, source, _ProfileFixtureDriver(delegate, expected))
        return cast(MatchedProviderAdapter, adapter)

    def _judge(self, original: _TrialFixture) -> DimensionalJudgeAdapter:
        source, expected = self.judge
        adapter = CodexProfiledJudgeAdapter(self.plan, source, _ProfileFixtureDriver(original.judge, expected))
        return cast(DimensionalJudgeAdapter, adapter)

    def variant(self, item: MatchedVariantExecution) -> MatchedVariantExecution:
        first = self.trial(item)
        return replace(
            item,
            provider=first.provider,
            judge=first.judge,
            additional_trials=tuple(self.trial(trial) for trial in item.additional_trials),
        )


type _TrialFixture = (
    MatchedTrialAdapters | MatchedVariantExecution | CalibrationProbeExecution | CalibrationTrialAdapters
)


def _settings_match(original: _TrialFixture, provider: MatchedProviderAdapter, judge: DimensionalJudgeAdapter) -> bool:
    generator = cast(MatchedProviderAdapter, original.provider)
    configured_judge = cast(DimensionalJudgeAdapter, original.judge)
    return (
        provider.descriptor == generator.descriptor
        and provider.parameters == generator.parameters
        and judge.identity == configured_judge.identity
        and judge.parameters == configured_judge.parameters
    )


def _profile_selection(plan: object, raw: object) -> _ProfileSelection:
    from skills_sdk.cli.matched_offline import _object

    data = _object(raw, {"generator", "judge"})
    generator, judge = _source(data["generator"]), _source(data["judge"])
    if generator[0].name != judge[0].name:
        raise ValueError("generator and judge profiles must select the same lane")
    current = MatchedComparisonPlan.model_validate(plan)
    roles: tuple[Literal["generator", "judge"], ...] = ("generator", "judge")
    for role, (source, expected) in zip(roles, (generator, judge), strict=True):
        if compile_codex_profile(current, source, role).configuration_sha256 != expected:
            raise ContractError(
                "model_profile_fixture_mismatch", "fixture must bind its compiled profile before callbacks"
            )
    return _ProfileSelection(current, generator, judge)


def _profile_batch(
    batch: tuple[MatchedCaseExecution, ...], plan: object, raw: object
) -> tuple[MatchedCaseExecution, ...]:
    selection = _profile_selection(plan, raw)
    return tuple(
        replace(pair, baseline=selection.variant(pair.baseline), candidate=selection.variant(pair.candidate))
        for pair in batch
    )


def _profile_calibration(
    frames: tuple[CalibrationProbeExecution, ...], plan: object, raw: object
) -> tuple[CalibrationProbeExecution, ...]:
    selection = _profile_selection(plan, raw)
    _require_distinct_trial_adapters(frames)
    return tuple(_bind_calibration_frame(frame, selection) for frame in frames)


def _require_distinct_trial_adapters(frames: tuple[CalibrationProbeExecution, ...]) -> None:
    seen: set[int] = set()
    for adapter in _calibration_adapters(frames):
        identity = id(adapter)
        if identity in seen:
            raise ValueError("profile calibration requires independently owned trial capabilities")
        seen.add(identity)


def _calibration_adapters(frames: tuple[CalibrationProbeExecution, ...]) -> Iterator[object]:
    for frame in frames:
        yield from _trial_capabilities(frame)
        for trial in frame.trial_adapters:
            yield from _trial_capabilities(trial)


def _trial_capabilities(trial: CalibrationProbeExecution | CalibrationTrialAdapters) -> tuple[object, object]:
    return trial.provider, trial.judge


def _bind_calibration_frame(
    frame: CalibrationProbeExecution, selection: _ProfileSelection
) -> CalibrationProbeExecution:
    first = selection.trial(frame)
    later = tuple(selection.trial(trial) for trial in frame.trial_adapters)
    return replace(
        frame,
        provider=first.provider,
        judge=cast(SelectedCaseJudgeAdapter, first.judge),
        trial_adapters=tuple(
            CalibrationTrialAdapters(item.provider, cast(SelectedCaseJudgeAdapter, item.judge)) for item in later
        ),
    )
