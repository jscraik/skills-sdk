"""Explicit, optional Apple system-model advisory; never an acceptance judge."""

from __future__ import annotations

import asyncio
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Required, TypedDict, Unpack

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.advisory import FMAdvisoryRequest, FMAdvisoryResult
from skills_sdk.providers import _fm_advisory_protocol as protocol
from skills_sdk.providers.codex_judge import _run

__all__ = ["advise_with_fm"]


@dataclass
class _InvocationState:
    attempted: bool = False
    cancelled: asyncio.CancelledError | None = None


def _availability() -> Literal["unsupported_platform", "fm_unavailable"] | None:
    if sys.platform != "darwin":
        return "unsupported_platform"
    return None if Path("/usr/bin/fm").is_file() else "fm_unavailable"


class _OutcomeFields(TypedDict, total=False):
    status: Required[Literal["skipped", "unavailable", "error"]]
    reason: Required[
        Literal[
            "input_limit",
            "execution_failed",
            "execution_timeout",
            "invalid_model_output",
            "custom_provider_configured",
            "missing_required_context",
            "unsupported_platform",
            "fm_unavailable",
        ]
    ]
    generation_attempted: bool
    missing_context_ids: tuple[str, ...]


def _outcome(request: FMAdvisoryRequest, **fields: Unpack[_OutcomeFields]) -> FMAdvisoryResult:
    return FMAdvisoryResult(
        candidate=request.candidate,
        request_sha256=canonical_json_sha256(request.model_dump(mode="json")),
        **fields,
    )


@dataclass(frozen=True)
class _AdvisoryPrompt:
    instructions: str
    payload: bytes
    atoms: dict[str, protocol.SourceAtom]


async def _invoke(request: FMAdvisoryRequest, cwd: Path, deadline: float, state: _InvocationState) -> FMAdvisoryResult:
    atoms = protocol.source_atoms(request)
    try:
        instructions, payload = protocol.prompt(request, atoms)
    except ValueError:
        return _outcome(request, status="error", reason="input_limit")
    return await _run_advisory(request, cwd, deadline, state, _AdvisoryPrompt(instructions, payload, atoms))


async def _run_advisory(
    request: FMAdvisoryRequest, cwd: Path, deadline: float, state: _InvocationState, prompt: _AdvisoryPrompt
) -> FMAdvisoryResult:
    try:
        return await _run_local_model(request, cwd, deadline, state, prompt)
    except ContractError as exc:
        reason: Literal["execution_timeout", "execution_failed"] = (
            "execution_timeout" if exc.code == "codex_judge_timeout" else "execution_failed"
        )
        return _invocation_error(request, state, reason)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        return _invocation_error(request, state, "invalid_model_output")
    except OSError:
        return _invocation_error(request, state, "execution_failed")


def _invocation_error(
    request: FMAdvisoryRequest,
    state: _InvocationState,
    reason: Literal["execution_failed", "execution_timeout", "invalid_model_output"],
) -> FMAdvisoryResult:
    return _outcome(request, status="error", reason=reason, generation_attempted=state.attempted)


def _remaining_time(deadline: float) -> float:
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise ContractError("codex_judge_timeout", "FM advisory timed out")
    return remaining


async def _run_local_model(
    request: FMAdvisoryRequest, cwd: Path, deadline: float, state: _InvocationState, prompt: _AdvisoryPrompt
) -> FMAdvisoryResult:
    if not await _system_provider_configured(cwd, deadline):
        return _outcome(request, status="unavailable", reason="custom_provider_configured")
    remaining = _remaining_time(deadline)
    argv = _response_command(cwd, prompt)
    state.attempted = True
    output = await _run(argv, cwd, prompt.payload, remaining)
    return protocol.decode(request, prompt.atoms, output)


async def _system_provider_configured(cwd: Path, deadline: float) -> bool:
    command = ("/usr/bin/fm", "config", "get", "default-model-provider")
    provider = await _run(command, cwd, b"", _remaining_time(deadline))
    return provider.strip() == b"(none)"


def _response_command(cwd: Path, prompt: _AdvisoryPrompt) -> tuple[str, ...]:
    schema = cwd / "schema.json"
    schema.write_text(json.dumps(protocol.output_schema(prompt.atoms)), encoding="utf-8")
    return (
        "/usr/bin/fm",
        "respond",
        "--model",
        "system",
        "--no-stream",
        "--greedy",
        "--schema",
        str(schema),
        "--instructions",
        prompt.instructions,
    )


async def _generate(request: FMAdvisoryRequest, seconds: float) -> FMAdvisoryResult:
    state = _InvocationState()
    deadline = asyncio.get_running_loop().time() + seconds
    try:
        with TemporaryDirectory(prefix="skills-sdk-fm-") as directory:
            return await _invoke_until_cancelled(request, Path(directory), deadline, state)
    except OSError:
        if state.cancelled is not None:
            state.cancelled.add_note("fm_advisory_cleanup_failed")
            raise state.cancelled from None
        return _invocation_error(request, state, "execution_failed")


async def _invoke_until_cancelled(
    request: FMAdvisoryRequest, cwd: Path, deadline: float, state: _InvocationState
) -> FMAdvisoryResult:
    try:
        return await _invoke(request, cwd, deadline, state)
    except asyncio.CancelledError as exc:
        state.cancelled = exc
        raise


async def advise_with_fm(request: FMAdvisoryRequest, *, timeout_seconds: float = 30.0) -> FMAdvisoryResult:
    """Check supplied snapshots without performing SDK acceptance."""
    request = FMAdvisoryRequest.model_validate(request.model_dump(mode="json", warnings="error"))
    _require_timeout(timeout_seconds)
    problem = _preflight_advisory(request)
    if problem is not None:
        return problem
    return await _generate(request, float(timeout_seconds))


def _require_timeout(seconds: float) -> None:
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 30:
        raise ValueError("FM advisory timeout must be in (0, 30] seconds")


def _preflight_advisory(request: FMAdvisoryRequest) -> FMAdvisoryResult | None:
    """Check required source before probing the platform or spawning an owned process."""
    missing = protocol.missing_context(request)
    if missing:
        return _outcome(request, status="skipped", reason="missing_required_context", missing_context_ids=missing)
    unavailable = _availability()
    if unavailable is not None:
        return _outcome(request, status="unavailable", reason=unavailable)
    return None
