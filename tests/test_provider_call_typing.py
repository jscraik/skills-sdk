from __future__ import annotations

import traceback
from datetime import datetime
from typing import Literal, cast

import pytest
from jsonschema import Draft202012Validator
from mypy import api as mypy_api
from pydantic import ValidationError
from test_provider_call import FakeAdapter, FakeClock, _provider_request, _run

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.provider_call import (
    ProviderCallPublicResult,
    ProviderCostObservation,
    TextProviderAdapterDescriptor,
)
from skills_sdk.models.provider_execution import ProviderExecutionRequest, ProviderUsageMetadata
from skills_sdk.providers import (
    ProviderAdapterChunk,
    ProviderAdapterComplete,
    ProviderAdapterFailure,
    ProviderAdapterTerminal,
)


def _mypy(source: str) -> tuple[str, str, int]:
    return mypy_api.run(["--config-file", "/dev/null", "--command", source])


SHARED = """
from collections.abc import AsyncIterator
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import (
    JsonValue, ProviderAdapterComplete, ProviderAdapterStreamItem,
    ProviderCallClock, TextProviderAdapter,
)
class Base:
    descriptor: TextProviderAdapterDescriptor
    clock: ProviderCallClock
    async def cleanup(self) -> None: return None
def accepts(value: TextProviderAdapter) -> None: return None
"""

COMPLETE = (
    SHARED
    + """
class Adapter(Base):
    async def complete(
        self, request: ProviderExecutionRequest, input_payload: JsonValue
    ) -> ProviderAdapterComplete:
        raise NotImplementedError
accepts(Adapter())
"""
)

STREAM = (
    SHARED
    + """
class Adapter(Base):
    async def stream(
        self, request: ProviderExecutionRequest, input_payload: JsonValue
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        raise NotImplementedError
accepts(Adapter())
"""
)

MISSING = (
    SHARED
    + """
class Adapter(Base):
    pass
accepts(Adapter())
"""
)


def test_provider_adapter_typing_accepts_exactly_one_selected_call_shape() -> None:
    for valid in (COMPLETE, STREAM):
        stdout, stderr, status = _mypy(valid)
        assert status == 0, stdout + stderr
    stdout, stderr, status = _mypy(MISSING)
    assert status != 0
    assert "incompatible type" in stdout.lower()


def test_generated_schemas_and_registry_validate_public_provider_call_models() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    outcome = _run(request, None, adapter)
    registry = SchemaRegistry()
    descriptor_payload = adapter.descriptor.model_dump(mode="json")
    result_payload = outcome.public_result.model_dump(mode="json")

    _assert_schemas_registered(registry, descriptor_payload, result_payload)
    forged = outcome.public_result.model_copy(update={"retry_attempts": 1})
    with pytest.raises(ContractError, match="contract_validation_failed"):
        registry.validate("provider-call-result.v1", forged.model_dump(mode="json"))

    _assert_invalid_capabilities(registry, descriptor_payload)
    _assert_invalid_cleanup(registry, result_payload)


def _assert_schemas_registered(
    registry: SchemaRegistry, descriptor: dict[str, object], result: dict[str, object]
) -> None:
    for name, payload in (
        ("provider-call-adapter.v1", descriptor),
        ("provider-call-result.v1", result),
    ):
        schema = registry.load(name)
        Draft202012Validator.check_schema(schema)
        registry.validate(name, payload)


def _assert_invalid_capabilities(registry: SchemaRegistry, payload: dict[str, object]) -> None:
    for capabilities in ([], ["response_generation", "response_generation"]):
        invalid_descriptor = {**payload, "capabilities": capabilities}
        with pytest.raises(ValidationError, match="capabilities"):
            TextProviderAdapterDescriptor.model_validate(invalid_descriptor)
        with pytest.raises(ContractError, match="contract_validation_failed"):
            registry.validate("provider-call-adapter.v1", invalid_descriptor)


def _assert_invalid_cleanup(registry: SchemaRegistry, payload: dict[str, object]) -> None:
    invalid_cleanup_result = {**payload, "cleanup_succeeded": None}
    with pytest.raises(ValidationError, match="cleanup_succeeded"):
        ProviderCallPublicResult.model_validate(invalid_cleanup_result)
    with pytest.raises(ContractError, match="contract_validation_failed"):
        registry.validate("provider-call-result.v1", invalid_cleanup_result)


def test_malformed_failure_is_a_contract_error() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    adapter.complete_value = ProviderAdapterFailure(
        code="synthetic_failure",
        category="provider",
        retryable=False,
        evidence_refs=(),
    )
    with pytest.raises(ContractError, match="invalid_provider_failure"):
        _run(request, None, adapter)


def test_naive_clock_fails_as_contract_error() -> None:
    request = _provider_request(None)
    naive = FakeAdapter(request)
    naive.clock.current = datetime(2026, 9, 8, 10, 0)
    with pytest.raises(ContractError, match="invalid_provider_clock"):
        _run(request, None, naive)


class _BrokenClock(FakeClock):
    def now(self) -> datetime:
        raise KeyError("private clock state")


def test_custom_clock_does_not_expose_private_errors() -> None:
    request = _provider_request(None)
    with pytest.raises(ContractError, match="invalid_provider_clock") as clock_error:
        _run(request, None, FakeAdapter(request, clock=_BrokenClock()))
    assert "private clock state" not in str(clock_error.value)


def test_malformed_success_does_not_expose_private_output() -> None:
    request = _provider_request(None)
    malformed = FakeAdapter(request)
    malformed.complete_value = ProviderAdapterComplete("answer", ())
    with pytest.raises(ContractError, match="invalid_provider_result") as result_error:
        _run(request, None, malformed)
    assert "answer" not in str(result_error.value)


@pytest.mark.parametrize(
    ("mode", "member"),
    [("complete", "complete"), ("stream", "stream"), ("complete", "cleanup")],
)
def test_raising_adapter_member_properties_are_redacted(mode: Literal["complete", "stream"], member: str) -> None:
    request = _provider_request(None)

    class RaisingMemberAdapter(FakeAdapter):
        def __getattribute__(self, name: str) -> object:
            if name == member:
                raise KeyError("PRIVATE_MEMBER_SENTINEL")
            return super().__getattribute__(name)

    with pytest.raises(ContractError, match="invalid_provider_adapter") as error:
        _run(request, None, RaisingMemberAdapter(request, mode=mode))
    assert "PRIVATE_MEMBER_SENTINEL" not in str(error.value)


@pytest.mark.parametrize("mode", ["complete", "stream"])
@pytest.mark.parametrize("field_name", ["usage", "cost"])
def test_malformed_and_forged_nested_adapter_evidence_is_rejected(
    mode: Literal["complete", "stream"],
    field_name: Literal["usage", "cost"],
) -> None:
    request = _provider_request(None)
    valid_usage = ProviderUsageMetadata(unit_kind="tokens", input_units=1, output_units=1, total_units=2)
    valid_cost = ProviderCostObservation(amount="0.25", currency="USD", observed_at="2026-09-08T10:00:00Z")
    malformed = _forged_evidence(field_name, valid_usage, valid_cost)
    for value in (cast(ProviderUsageMetadata, {"total_units": 1}), malformed):
        usage = value if field_name == "usage" else valid_usage
        cost = value if field_name == "cost" else valid_cost
        adapter = _adapter_with_evidence(
            request, mode, cast(ProviderUsageMetadata, usage), cast(ProviderCostObservation, cost)
        )
        _assert_redacted_rejection(request, adapter)


def _assert_redacted_rejection(request: ProviderExecutionRequest, adapter: FakeAdapter) -> None:
    with pytest.raises(ContractError, match="invalid_provider_event") as error:
        _run(request, None, adapter)
    assert "private-invalid-value" not in str(error.value)
    assert "private-invalid-value" not in "".join(traceback.format_exception(error.value))
    assert adapter.cleanup_calls == 1


def _forged_evidence(
    field_name: str, usage: ProviderUsageMetadata, cost: ProviderCostObservation
) -> ProviderUsageMetadata | ProviderCostObservation:
    if field_name == "usage":
        return usage.model_copy(update={"total_units": 3})
    return cost.model_copy(update={"amount": "private-invalid-value"})


def _adapter_with_evidence(
    request: ProviderExecutionRequest,
    mode: Literal["complete", "stream"],
    usage: ProviderUsageMetadata,
    cost: ProviderCostObservation,
) -> FakeAdapter:
    adapter = FakeAdapter(request, mode=mode)
    refs = ("evidence/output.json",)
    if mode == "complete":
        adapter.complete_value = ProviderAdapterComplete("answer", refs, usage=usage, cost=cost)
    else:
        adapter.stream_values = [ProviderAdapterChunk("answer"), ProviderAdapterTerminal(refs, usage=usage, cost=cost)]
    return adapter


def test_stream_accepts_valid_usage_and_cost_neighbors() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request, mode="stream")
    usage = ProviderUsageMetadata(unit_kind="tokens", input_units=1, output_units=1, total_units=2)
    cost = ProviderCostObservation(amount="0.25", currency="JPY", observed_at="2026-09-08T10:00:00Z")
    adapter.stream_values = [
        ProviderAdapterChunk("answer"),
        ProviderAdapterTerminal(("evidence/output.json",), usage=usage, cost=cost),
    ]

    outcome = _run(request, None, adapter)

    assert outcome.public_result.usage == usage
    assert outcome.public_result.cost == cost
