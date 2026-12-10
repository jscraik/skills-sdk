"""Exercise profile drift during streaming through the public provider call."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from unittest.mock import Mock

import pytest
from test_codex_profile_binding import _profile_plan
from test_codex_profile_invocation import _CONFIGURED, _catalogue_bytes, _request_for

from skills_sdk.core.errors import ContractError
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.providers import (
    ProviderAdapterChunk,
    ProviderAdapterStreamItem,
    ProviderAdapterTerminal,
    _codex_profile_adapter,
    execute_provider_call,
)
from skills_sdk.providers._codex_profile_adapter import _CodexProfiledStreamingAdapter
from skills_sdk.providers._codex_profile_compilation import _CodexProfileInvocation
from skills_sdk.providers.codex_profiles import CodexProfileSource


def _stream_plan(source: CodexProfileSource = _CONFIGURED) -> MatchedComparisonPlan:
    data = _profile_plan(source).model_dump(mode="json")
    data["lanes"][0]["generator_mode"] = "stream"
    return MatchedComparisonPlan.model_validate(data)


class _StreamDriver:
    def __init__(self) -> None:
        self.opens = self.pulls = self.closes = self.cleanups = 0
        self.mutate: Callable[[], None] | None = None
        self.invocation: _CodexProfileInvocation | None = None

    async def stream(
        self, invocation: _CodexProfileInvocation, request: object, payload: object
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        self.opens += 1
        self.invocation = invocation
        return self._values()

    async def _values(self) -> AsyncIterator[ProviderAdapterStreamItem]:
        try:
            self.pulls += 1
            yield ProviderAdapterChunk("controlled answer")
            if self.mutate is not None:
                self.mutate()
            self.pulls += 1
            yield ProviderAdapterTerminal(("evidence/profile-stream.json",))
        finally:
            self.closes += 1

    async def cleanup(self) -> None:
        self.cleanups += 1


def test_profile_stream_completes_with_single_cleanup_through_public_api() -> None:
    driver = _StreamDriver()
    adapter = _CodexProfiledStreamingAdapter(_stream_plan(), _CONFIGURED, driver)
    outcome = asyncio.run(execute_provider_call(_request_for(adapter), None, adapter))
    assert outcome.public_result.status == "completed"
    assert outcome.complete_text == "controlled answer"
    assert (driver.opens, driver.pulls, driver.closes, driver.cleanups) == (1, 2, 1, 1)
    assert driver.invocation is not None
    assert driver.invocation.binding.profile_name == "oss-local.config.toml"


def test_profile_drift_mid_stream_discards_partial_output_and_closes_driver() -> None:
    driver = _StreamDriver()
    adapter = _CodexProfiledStreamingAdapter(_stream_plan(), _CONFIGURED, driver)
    changed = replace(_CONFIGURED, defaults_bytes=b'model_reasoning_effort = "high"')
    driver.mutate = lambda: setattr(adapter, "source", changed)
    with pytest.raises(ContractError, match="model_profile_binding_changed"):
        asyncio.run(execute_provider_call(_request_for(adapter), None, adapter))
    assert driver.cleanups == 1 and driver.closes == 1
    corrected = _CodexProfiledStreamingAdapter(_stream_plan(changed), changed, _StreamDriver())
    recovered = asyncio.run(execute_provider_call(_request_for(corrected), None, corrected))
    assert recovered.public_result.status == "completed"


def test_wrong_mode_blocks_before_stream_driver_access() -> None:
    driver = _StreamDriver()
    with pytest.raises(ContractError, match="model_profile_mode_unsupported"):
        _CodexProfiledStreamingAdapter(_profile_plan(_CONFIGURED), _CONFIGURED, driver)
    assert driver.opens == 0


def test_equal_mutable_source_bytes_do_not_bypass_cached_validation() -> None:
    source = replace(_CONFIGURED)
    driver = _StreamDriver()
    adapter = _CodexProfiledStreamingAdapter(_stream_plan(source), source, driver)
    request = _request_for(adapter)
    object.__setattr__(source, "catalogue_bytes", bytearray(_catalogue_bytes(source)))
    with pytest.raises(ContractError, match="model_profile_binding_changed"):
        adapter._check()
    # The public call translates unreadable adapter properties at admission.
    with pytest.raises(ContractError, match="invalid_provider_adapter"):
        asyncio.run(execute_provider_call(request, None, adapter))
    assert driver.opens == 0
    _assert_corrected_stream_completes()


def test_large_catalogue_stream_compiles_once_and_preserves_public_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _large_catalogue_source()
    compile_spy = Mock(wraps=_codex_profile_adapter._compile_codex_profile)
    monkeypatch.setattr(_codex_profile_adapter, "_compile_codex_profile", compile_spy)
    driver = _LongStreamDriver()
    adapter = _CodexProfiledStreamingAdapter(_stream_plan(source), source, driver)
    outcome = asyncio.run(execute_provider_call(_request_for(adapter), None, adapter))
    assert outcome.public_result.status == "completed" and outcome.complete_text == "x" * 4095
    assert compile_spy.call_count == 1
    assert driver.cleanups == driver.closes == 1


def _large_catalogue_source() -> CodexProfileSource:
    catalogue = json.loads(_catalogue_bytes(_CONFIGURED))
    catalogue["models"] += [{"slug": f"other-{index}", "base_instructions": "x" * 3500} for index in range(255)]
    return replace(_CONFIGURED, catalogue_bytes=json.dumps(catalogue).encode())


class _LongStreamDriver(_StreamDriver):
    async def _values(self) -> AsyncIterator[ProviderAdapterStreamItem]:
        try:
            for _ in range(4095):
                yield ProviderAdapterChunk("x")
            yield ProviderAdapterTerminal(("evidence/profile-stream.json",))
        finally:
            self.closes += 1


def test_nested_plan_mutation_mid_stream_blocks_and_recovers() -> None:
    driver = _StreamDriver()
    adapter = _CodexProfiledStreamingAdapter(_stream_plan(), _CONFIGURED, driver)
    driver.mutate = lambda: object.__setattr__(adapter.plan.lanes[0].generator_parameters, "temperature", 0.5)
    with pytest.raises(ContractError, match="model_profile_binding_changed"):
        asyncio.run(execute_provider_call(_request_for(adapter), None, adapter))
    assert driver.cleanups == driver.closes == 1
    _assert_corrected_stream_completes()


def _assert_corrected_stream_completes() -> None:
    driver = _StreamDriver()
    corrected = _CodexProfiledStreamingAdapter(_stream_plan(), _CONFIGURED, driver)
    recovered = asyncio.run(execute_provider_call(_request_for(corrected), None, corrected))
    assert recovered.public_result.status == "completed"
    assert recovered.complete_text == "controlled answer"
    assert (driver.opens, driver.pulls) == (1, 2)
    assert driver.closes == driver.cleanups == 1
