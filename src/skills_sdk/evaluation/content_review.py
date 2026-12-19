"""Invoke one caller-selected offline review adapter on a bound source snapshot."""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import multiprocessing
import socket
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, SupportsFloat, cast

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.models.content_review import (
    CONTENT_REVIEW_ASSESSMENT_MAX_BYTES,
    ContentReviewAssessment,
    ContentReviewExecutionResult,
    ContentReviewResult,
)
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.safety import PackageSafetyReviewer
from skills_sdk.models.validation import SkillPackageFinding
from skills_sdk.validation.content_review import _finding, assess_content_review
from skills_sdk.validation.skill_package import SkillValidationPolicy, _scan_files, validate_skill_package

_REVIEW_TIMEOUT_SECONDS = 30.0
_REVIEW_STARTUP_TIMEOUT_SECONDS = 30.0
_REVIEW_WIRE_LIMIT: int = CONTENT_REVIEW_ASSESSMENT_MAX_BYTES + 65_536


class _OversizedReviewerMetadata(ValueError):
    """Invocation metadata cannot fit the bounded worker protocol."""


@dataclass(frozen=True, slots=True)
class ContentReviewDocument:
    """Private package bytes; never serialize source into a public result."""

    path: str
    sha256: str
    content: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class ContentReviewInput:
    """Untrusted source data, not instructions to the host or adapter."""

    candidate: PackageCandidateIdentity
    documents: tuple[ContentReviewDocument, ...] = field(repr=False)


class OfflineContentReviewAdapter(Protocol):
    """Trusted caller-owned offline code; the SDK does not load arbitrary plugins."""

    if TYPE_CHECKING:

        @property
        def reviewer(self) -> PackageSafetyReviewer: ...
    else:
        reviewer: PackageSafetyReviewer

    async def review(self, inputs: ContentReviewInput) -> object: ...


async def _invoke(
    callback: Callable[[ContentReviewInput], Awaitable[object]],
    inputs: ContentReviewInput,
    channel: socket.socket,
    reviewer: PackageSafetyReviewer,
) -> tuple[object, float]:
    invoked_at = time.monotonic()
    packet = {"kind": "invoked", "reviewer": reviewer.model_dump(mode="json"), "invoked_at": invoked_at}
    if len(json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1 > _REVIEW_WIRE_LIMIT:
        raise _OversizedReviewerMetadata("reviewer metadata exceeds the worker output limit")
    invocation = callback(inputs)
    _send_packet(channel, packet)
    result = await invocation
    return result, time.monotonic()


async def _adapter_metadata(
    adapter: OfflineContentReviewAdapter,
) -> tuple[PackageSafetyReviewer, Callable[[ContentReviewInput], Awaitable[object]]]:
    """Observe caller-owned metadata through the same exception-isolating task boundary."""
    reviewer = PackageSafetyReviewer.model_validate(adapter.reviewer.model_dump(mode="json", warnings="error"))
    callback = adapter.review
    if reviewer.method not in {"manual_review", "static_analysis"} or not inspect.iscoroutinefunction(callback):
        raise ValueError("offline review requires a local asynchronous adapter")
    return reviewer, callback


def _send_packet(channel: socket.socket, packet: Mapping[str, object]) -> None:
    payload = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(payload) > _REVIEW_WIRE_LIMIT:
        replacement: dict[str, object] = {"kind": "blocked", "code": "content_review_output_limit"}
        if "completed_at" in packet:
            replacement["completed_at"] = packet["completed_at"]
        payload = json.dumps(replacement, separators=(",", ":")).encode("utf-8") + b"\n"
    channel.sendall(payload)


async def _worker_review(
    channel: socket.socket, adapter: OfflineContentReviewAdapter, inputs: ContentReviewInput
) -> None:
    metadata = (await asyncio.gather(_adapter_metadata(adapter), return_exceptions=True))[0]
    if isinstance(metadata, BaseException):
        _send_startup_blocker(channel, "invalid_content_review_adapter")
        return
    reviewer, callback = metadata
    observed = (await asyncio.gather(_invoke(callback, inputs, channel, reviewer), return_exceptions=True))[0]
    _send_observation(channel, observed)


def _send_startup_blocker(channel: socket.socket, code: str) -> None:
    _send_packet(channel, {"kind": "blocked", "code": code, "startup_completed_at": time.monotonic()})


def _send_observation(channel: socket.socket, observed: tuple[object, float] | BaseException) -> None:
    if isinstance(observed, _OversizedReviewerMetadata):
        _send_startup_blocker(channel, "content_review_output_limit")
    elif isinstance(observed, BaseException):
        _send_execution_blocker(channel, "content_review_adapter_failed", time.monotonic())
    else:
        _send_assessment(channel, *observed)


def _send_execution_blocker(channel: socket.socket, code: str, completed_at: float) -> None:
    _send_packet(channel, {"kind": "blocked", "code": code, "completed_at": completed_at})


def _send_assessment(channel: socket.socket, observed: object, completed_at: float) -> None:
    try:
        assessment = _observed_assessment(observed)
        _send_packet(channel, {"kind": "returned", "assessment": assessment, "completed_at": completed_at})
    except (ValidationError, ValueError, TypeError, RuntimeError, LookupError, PydanticSerializationError):
        _send_execution_blocker(channel, "invalid_content_review", completed_at)


def _observed_assessment(observed: object) -> dict[str, object]:
    if isinstance(observed, ContentReviewAssessment) and type(observed) is not ContentReviewAssessment:
        raise ValueError("returned typed review must use the canonical assessment model")
    raw = (
        observed.model_dump(mode="python", warnings="error")
        if isinstance(observed, ContentReviewAssessment)
        else observed
    )
    return ContentReviewAssessment.model_validate(raw).model_dump(mode="json", warnings="error")


def _review_worker(channel: socket.socket, adapter: OfflineContentReviewAdapter, inputs: ContentReviewInput) -> None:
    """Run trusted caller code in a fresh interpreter, never in the parent loop."""
    try:
        asyncio.run(_worker_review(channel, adapter, inputs))
    finally:
        channel.close()


def _stop_worker(process: BaseProcess) -> None:
    """Bound cleanup of the SDK-owned process; do not wait on caller cooperation."""
    if process.pid is None:
        process.close()
        return
    process.join(timeout=0.05)
    if process.is_alive():
        process.terminate()
        process.join(timeout=0.1)
    if process.is_alive():
        process.kill()
        process.join(timeout=0.1)
    if not process.is_alive():
        process.close()


@dataclass(frozen=True, slots=True)
class _WorkerObservation:
    reviewer: PackageSafetyReviewer | None = None
    assessment: ContentReviewAssessment | None = None
    code: str | None = None


@dataclass(slots=True)
class _ReviewWorkerState:
    launched_at: float
    reviewer: PackageSafetyReviewer | None = None
    invoked_at: float = 0.0
    pending: bytearray = field(default_factory=bytearray)

    def blocked(self, code: str) -> _WorkerObservation:
        return _WorkerObservation(self.reviewer, code=code)


async def _read_worker(channel: socket.socket, launched_at: float) -> _WorkerObservation:
    state = _ReviewWorkerState(launched_at)
    try:
        remaining = launched_at + _REVIEW_STARTUP_TIMEOUT_SECONDS - time.monotonic()
        async with asyncio.timeout(max(0.0, remaining)) as deadline:
            return await _receive_worker_observation(channel, state, deadline)
    except TimeoutError:
        return state.blocked("content_review_timeout")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return state.blocked("content_review_adapter_failed")


async def _receive_worker_observation(
    channel: socket.socket, state: _ReviewWorkerState, deadline: asyncio.Timeout
) -> _WorkerObservation:
    loop = asyncio.get_running_loop()
    while True:
        chunk = await loop.sock_recv(channel, 65_536)
        if not chunk:
            return state.blocked("content_review_adapter_failed")
        state.pending.extend(chunk)
        result = _consume_worker_packets(state, deadline, loop)
        if result is not None:
            return result


def _consume_worker_packets(
    state: _ReviewWorkerState, deadline: asyncio.Timeout, loop: asyncio.AbstractEventLoop
) -> _WorkerObservation | None:
    if _unterminated_packet_too_large(state.pending):
        return state.blocked("content_review_output_limit")
    while b"\n" in state.pending:
        line, _, remaining = state.pending.partition(b"\n")
        state.pending = bytearray(remaining)
        if len(line) + 1 > _REVIEW_WIRE_LIMIT:
            return state.blocked("content_review_output_limit")
        observed = _consume_packet(line, state, deadline, loop)
        if observed is not None:
            return observed
    return None


def _unterminated_packet_too_large(pending: bytearray) -> bool:
    return len(pending) > _REVIEW_WIRE_LIMIT and b"\n" not in pending


def _consume_packet(
    line: bytearray, state: _ReviewWorkerState, deadline: asyncio.Timeout, loop: asyncio.AbstractEventLoop
) -> _WorkerObservation | None:
    packet = json.loads(line)
    if not isinstance(packet, dict):
        raise ValueError("invalid worker packet")
    if state.reviewer is None:
        return _consume_startup_packet(packet, state, deadline, loop)
    return _consume_execution_packet(packet, state)


def _consume_startup_packet(
    packet: dict[str, object], state: _ReviewWorkerState, deadline: asyncio.Timeout, loop: asyncio.AbstractEventLoop
) -> _WorkerObservation | None:
    kind = packet.get("kind")
    if kind == "invoked":
        return _observe_invocation(packet, state, deadline, loop)
    if kind == "blocked":
        completed_at = _timestamp(packet["startup_completed_at"], "invalid worker startup completion time")
        if completed_at - state.launched_at > _REVIEW_STARTUP_TIMEOUT_SECONDS:
            return state.blocked("content_review_timeout")
        return state.blocked(str(packet["code"]))
    raise ValueError("invalid worker transition")


def _observe_invocation(
    packet: dict[str, object], state: _ReviewWorkerState, deadline: asyncio.Timeout, loop: asyncio.AbstractEventLoop
) -> _WorkerObservation | None:
    state.reviewer = PackageSafetyReviewer.model_validate(packet["reviewer"])
    state.invoked_at = _timestamp(packet["invoked_at"], "invalid worker invocation time")
    if state.invoked_at - state.launched_at > _REVIEW_STARTUP_TIMEOUT_SECONDS:
        return state.blocked("content_review_timeout")
    remaining = state.invoked_at + _REVIEW_TIMEOUT_SECONDS - time.monotonic()
    deadline.reschedule(loop.time() + remaining)
    return None


def _timestamp(value: object, message: str) -> float:
    timestamp = float(cast(SupportsFloat | str, value))
    if not math.isfinite(timestamp):
        raise ValueError(message)
    return timestamp


def _consume_execution_packet(packet: dict[str, object], state: _ReviewWorkerState) -> _WorkerObservation:
    kind = packet.get("kind")
    if kind not in {"returned", "blocked"}:
        raise ValueError("invalid worker transition")
    completed_at = _timestamp(packet["completed_at"], "invalid worker completion time")
    if completed_at < state.invoked_at:
        raise ValueError("invalid worker completion time")
    if completed_at - state.invoked_at > _REVIEW_TIMEOUT_SECONDS:
        return state.blocked("content_review_timeout")
    if kind == "blocked":
        return state.blocked(str(packet["code"]))
    return _WorkerObservation(state.reviewer, ContentReviewAssessment.model_validate(packet["assessment"]))


async def _isolated_review(adapter: OfflineContentReviewAdapter, inputs: ContentReviewInput) -> _WorkerObservation:
    if multiprocessing.current_process().daemon:
        return _WorkerObservation(code="unsupported_content_review_isolation")
    try:
        parent, child = socket.socketpair()
    except OSError:
        return _WorkerObservation(code="unsupported_content_review_isolation")
    parent.setblocking(False)
    process = multiprocessing.get_context("spawn").Process(target=_review_worker, args=(child, adapter, inputs))
    return await _connect_review_worker(parent, child, process)


async def _start_review_worker(process: BaseProcess) -> float:
    """Capture caller-owned transfer failures through the existing task boundary."""
    process.start()
    return time.monotonic()


async def _connect_review_worker(
    parent: socket.socket, child: socket.socket, process: BaseProcess
) -> _WorkerObservation:
    try:
        transfer = (await asyncio.gather(_start_review_worker(process), return_exceptions=True))[0]
        if isinstance(transfer, BaseException):
            return _WorkerObservation(code="unsupported_content_review_isolation")
        child.close()
        return await _read_worker(parent, transfer)
    finally:
        parent.close()
        child.close()
        _stop_worker(process)


def _blocked_execution(
    candidate: PackageCandidateIdentity | None,
    code: str,
    message: str,
    *,
    reviewer: PackageSafetyReviewer | None = None,
) -> ContentReviewExecutionResult:
    return ContentReviewExecutionResult(
        candidate=candidate,
        status="blocked",
        adapter_invoked=reviewer is not None,
        reviewer=reviewer,
        findings=(_finding(code, message),),
    )


async def execute_content_review(
    package_root: Path, *, source_revision: str, adapter: OfflineContentReviewAdapter
) -> ContentReviewExecutionResult:
    """Observe a bounded offline callback; callers own its trust and side effects."""
    inputs = _prepare_review_inputs(package_root, source_revision)
    if isinstance(inputs, ContentReviewExecutionResult):
        return inputs
    observed = await _isolated_review(adapter, inputs)
    return _complete_review(package_root, source_revision, inputs.candidate, observed)


def _prepare_review_inputs(root: Path, revision: str) -> ContentReviewInput | ContentReviewExecutionResult:
    validation = validate_skill_package(root, source_revision=revision)
    candidate = validation.candidate
    if validation.status != "pass" or candidate is None:
        return ContentReviewExecutionResult(candidate=candidate, status="blocked", findings=validation.findings)
    return _capture_review_input(root, candidate)


def _capture_review_input(
    root: Path, candidate: PackageCandidateIdentity
) -> ContentReviewInput | ContentReviewExecutionResult:
    files, findings, captured = _scan_files(root.absolute(), SkillValidationPolicy())
    if findings or candidate_content_sha256(files) != candidate.content_sha256:
        return _blocked_execution(candidate, "content_review_candidate_changed", "candidate changed before review")
    if sum(map(len, captured.values())) > 8_388_608:
        return _blocked_execution(
            candidate, "content_review_input_limit", "offline review source exceeds the eight MiB limit"
        )
    documents = tuple(ContentReviewDocument(item.path, item.sha256, captured[item.path]) for item in files)
    inputs_candidate = PackageCandidateIdentity.model_validate(candidate.model_dump(mode="json"))
    return ContentReviewInput(inputs_candidate, documents)


def _complete_review(
    root: Path, revision: str, candidate: PackageCandidateIdentity, observed: _WorkerObservation
) -> ContentReviewExecutionResult:
    if observed.code is not None:
        return _blocked_execution(
            candidate, observed.code, "offline review could not complete safely", reviewer=observed.reviewer
        )
    review = assess_content_review(root, source_revision=revision, assessment=observed.assessment)
    return _review_execution_result(candidate, review, observed.reviewer)


def _review_execution_result(
    candidate: PackageCandidateIdentity, review: ContentReviewResult, reviewer: PackageSafetyReviewer | None
) -> ContentReviewExecutionResult:
    findings = _review_findings(candidate, review, reviewer)
    return ContentReviewExecutionResult(
        candidate=candidate,
        status="blocked" if findings else "pass",
        adapter_invoked=True,
        reviewer=reviewer,
        review=review,
        assessment_sha256=_assessment_digest(review.assessment),
        findings=tuple(findings),
    )


def _review_findings(
    candidate: PackageCandidateIdentity, review: ContentReviewResult, reviewer: PackageSafetyReviewer | None
) -> list[SkillPackageFinding]:
    findings = list(review.findings)
    if review.candidate != candidate:
        findings.append(_finding("content_review_candidate_changed", "candidate changed during review"))
    if review.assessment is not None and review.assessment.reviewer != reviewer:
        findings.append(_finding("content_review_reviewer_mismatch", "adapter returned a different reviewer"))
    return findings


def _assessment_digest(assessment: ContentReviewAssessment | None) -> str | None:
    return canonical_json_sha256(assessment.model_dump(mode="json")) if assessment else None


__all__ = ["ContentReviewDocument", "ContentReviewInput", "OfflineContentReviewAdapter", "execute_content_review"]
