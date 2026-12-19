"""Provider input, output, and stream limit boundaries."""

from __future__ import annotations

from typing import Literal

import pytest
from test_provider_call import FakeAdapter, _provider_request, _run

from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import (
    ProviderAdapterChunk,
    ProviderAdapterComplete,
    ProviderAdapterTerminal,
    ProviderCallLimits,
)


def _assert_default_limit(accepted: object, rejected: object, error_code: str) -> None:
    request = _provider_request(accepted)
    assert _run(request, accepted, FakeAdapter(request)).public_result.status == "completed"
    over_request = _provider_request(rejected)
    with pytest.raises(ContractError, match=error_code):
        _run(over_request, rejected, FakeAdapter(over_request))


def test_default_input_byte_limit_is_exact() -> None:
    at_limit = "x" * (262_144 - 2)
    _assert_default_limit(at_limit, at_limit + "x", "provider_input_too_large")


def test_default_metadata_byte_limit_is_exact() -> None:
    at_limit = "x" * (65_536 - 2)
    _assert_default_limit({"metadata": at_limit}, {"metadata": at_limit + "x"}, "provider_metadata_too_large")


def test_default_depth_limit_is_exact() -> None:
    nested: object = 0
    for _ in range(32):
        nested = [nested]
    _assert_default_limit(nested, [nested], "provider_input_depth_exceeded")


@pytest.mark.parametrize(("mode", "limit_name"), [("complete", "output_bytes"), ("stream", "chunk_bytes")])
def test_output_and_chunk_limits_accept_boundary_and_reject_one_beyond(
    mode: Literal["complete", "stream"], limit_name: str
) -> None:
    payload = None
    request = _provider_request(payload)
    accepted = _adapter_with_output(request, mode, "x" * 4)
    rejected = _adapter_with_output(request, mode, "x" * 5)
    limits = ProviderCallLimits(**{limit_name: 4})

    assert _run(request, payload, accepted, limits=limits).public_result.status == "completed"
    with pytest.raises(ContractError):
        _run(request, payload, rejected, limits=limits)


def _adapter_with_output(
    request: ProviderExecutionRequest, mode: Literal["complete", "stream"], text: str
) -> FakeAdapter:
    adapter = FakeAdapter(request, mode=mode)
    evidence = ("evidence/output.json",)
    if mode == "complete":
        adapter.complete_value = ProviderAdapterComplete(text, evidence)
    else:
        adapter.stream_values = [ProviderAdapterChunk(text), ProviderAdapterTerminal(evidence)]
    return adapter


def test_default_complete_output_limits_are_exact() -> None:
    request = _provider_request(None)
    accepted = _adapter_with_output(request, "complete", "x" * 1_048_576)
    assert _run(request, None, accepted).public_result.output_bytes == 1_048_576
    rejected = _adapter_with_output(request, "complete", "x" * 1_048_577)
    with pytest.raises(ContractError, match="provider_output_too_large"):
        _run(request, None, rejected)


def test_default_stream_chunk_limits_are_exact() -> None:
    request = _provider_request(None)
    accepted = _adapter_with_output(request, "stream", "x" * 16_384)
    assert _run(request, None, accepted).public_result.output_bytes == 16_384
    rejected = FakeAdapter(request, mode="stream")
    rejected.stream_values = [ProviderAdapterChunk("x" * 16_385)]
    with pytest.raises(ContractError, match="provider_chunk_too_large"):
        _run(request, None, rejected)


def test_event_limit_accepts_terminal_at_boundary_and_rejects_one_beyond() -> None:
    request = _provider_request(None)
    accepted = FakeAdapter(request, mode="stream")
    accepted.stream_values = [ProviderAdapterChunk("x"), ProviderAdapterTerminal(("evidence/output.json",))]
    rejected = FakeAdapter(request, mode="stream")
    rejected.stream_values = [ProviderAdapterChunk("x"), ProviderAdapterChunk("y")]
    limits = ProviderCallLimits(events=2)

    assert _run(request, None, accepted, limits=limits).public_result.event_count == 2
    with pytest.raises(ContractError, match="provider_event_limit_exceeded"):
        _run(request, None, rejected, limits=limits)


def test_default_event_limit_is_exact() -> None:
    request = _provider_request(None)
    accepted = FakeAdapter(request, mode="stream")
    accepted.stream_values = [
        *[ProviderAdapterChunk("x") for _ in range(4_095)],
        ProviderAdapterTerminal(("evidence/output.json",)),
    ]
    assert _run(request, None, accepted).public_result.event_count == 4_096

    rejected = FakeAdapter(request, mode="stream")
    rejected.stream_values = [ProviderAdapterChunk("x") for _ in range(4_096)]
    with pytest.raises(ContractError, match="provider_event_limit_exceeded"):
        _run(request, None, rejected)


def test_stream_total_output_accepts_boundary_and_rejects_one_beyond() -> None:
    request = _provider_request(None)
    accepted = FakeAdapter(request, mode="stream")
    accepted.stream_values = [
        ProviderAdapterChunk("ab"),
        ProviderAdapterChunk("cd"),
        ProviderAdapterTerminal(("evidence/output.json",)),
    ]
    rejected = FakeAdapter(request, mode="stream")
    rejected.stream_values = [ProviderAdapterChunk("ab"), ProviderAdapterChunk("cde")]
    limits = ProviderCallLimits(output_bytes=4)

    assert _run(request, None, accepted, limits=limits).public_result.output_bytes == 4
    with pytest.raises(ContractError, match="provider_output_too_large"):
        _run(request, None, rejected, limits=limits)


class _StatefulCompleteText(str):
    calls = 0

    def encode(self, encoding: str = "utf-8", errors: str = "strict") -> bytes:
        self.calls += 1
        if self.calls == 1:
            return b"x"
        return str.encode(self, encoding, errors)


def test_complete_output_limit_uses_canonical_text_not_stateful_encode() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request)
    output = _StatefulCompleteText("x" * 1_048_577)
    adapter.complete_value = ProviderAdapterComplete(output, ("evidence/output.json",))

    with pytest.raises(ContractError, match="provider_output_too_large"):
        _run(request, None, adapter)
    assert output.calls == 0


class _StatefulChunkText(str):
    calls = 0

    def encode(self, encoding: str = "utf-8", errors: str = "strict") -> bytes:
        self.calls += 1
        return b"x"


def test_stream_chunk_limit_uses_canonical_text_not_stateful_encode() -> None:
    request = _provider_request(None)
    adapter = FakeAdapter(request, mode="stream")
    chunk = _StatefulChunkText("x" * 16_385)
    adapter.stream_values = [ProviderAdapterChunk(chunk)]

    with pytest.raises(ContractError, match="provider_chunk_too_large"):
        _run(request, None, adapter)
    assert chunk.calls == 0
