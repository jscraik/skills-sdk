"""Deadline-bound process exchange and cleanup for the optional Codex judge."""

from __future__ import annotations

import asyncio
import hashlib
import os
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from skills_sdk.core.errors import ContractError
from skills_sdk.providers._codex_judge_channel import JudgeSupervisor


@dataclass(frozen=True, slots=True)
class CodexJudgeProcessDiagnostic:
    """Safe failure metadata; raw output, private paths and credentials stay out."""

    exit_code: int
    category: str
    stdout_sha256: str
    stderr_sha256: str
    stderr_bytes: int


def _process_diagnostic(code: int, stdout: bytes, stderr: bytes) -> CodexJudgeProcessDiagnostic:
    signatures = (
        (b"failed to initialize in-process app-server client", "app_server_initialization"),
        (b"invalid schema", "output_schema_rejected"),
        (b"not supported", "unsupported_configuration"),
        (b"unauthorized", "authentication_failed"),
    )
    category = next(
        (label for signature, label in signatures if signature in stderr.lower()), "unknown_process_failure"
    )
    return CodexJudgeProcessDiagnostic(
        code, category, hashlib.sha256(stdout).hexdigest(), hashlib.sha256(stderr).hexdigest(), len(stderr)
    )


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> bytes:
    data = await stream.read(limit + 1)
    # read(n) may return a partial chunk before EOF.
    while len(data) <= limit:
        chunk = await stream.read(min(65536, limit + 1 - len(data)))
        if not chunk:
            return data
        data += chunk
    raise ContractError("codex_judge_output_limit", "Codex judge output exceeded its byte limit")


async def _discard_to_eof(stream: asyncio.StreamReader) -> None:
    """Drain owned residual pipes with constant memory after group termination."""
    while await stream.read(65536):
        pass


def _join_cleanup_failure(previous: ContractError | None, current: ContractError) -> ContractError:
    """Keep the first cleanup cause authoritative without dropping later failures."""
    if previous is None:
        return current
    return ContractError(previous.code, previous.message, (*previous.details, current))


@dataclass(frozen=True, slots=True)
class _JudgeChild:
    process: asyncio.subprocess.Process
    supervisor: JudgeSupervisor
    stdin: asyncio.StreamWriter
    stdout: asyncio.StreamReader
    stderr: asyncio.StreamReader


@dataclass(slots=True)
class _JudgeLifetime:
    child: _JudgeChild
    deadline: float
    failure: ContractError | asyncio.CancelledError | None = None

    async def exchange(self, payload: bytes) -> bytes:
        try:
            async with asyncio.timeout_at(self.deadline):
                return await _exchange(self.child, payload)
        except (TimeoutError, OSError) as error:
            self.failure = _transport_failure(error)
            raise self.failure from None
        except (ContractError, asyncio.CancelledError) as error:
            self.failure = error
            raise

    async def finish(self) -> None:
        cleanup_failure = await _stop_and_reap(self.child)
        if cleanup_failure is not None:
            _raise_cleanup_failure(self.failure, cleanup_failure)


async def _run(argv: tuple[str, ...], cwd: Path, payload: bytes, seconds: float) -> bytes:
    if os.name != "posix":
        raise ContractError("codex_judge_platform_unsupported", "This judge requires POSIX process-group cleanup")
    deadline = asyncio.get_running_loop().time() + seconds
    child = await _launch_judge(argv, cwd, deadline)
    lifetime = _JudgeLifetime(child, deadline)
    try:
        return await lifetime.exchange(payload)
    finally:
        await lifetime.finish()


async def _launch_judge(argv: tuple[str, ...], cwd: Path, deadline: float) -> _JudgeChild:
    supervisor = JudgeSupervisor()
    try:
        async with asyncio.timeout_at(deadline):
            process = await supervisor.launch(argv, cwd)
    except TimeoutError:
        raise ContractError("codex_judge_timeout", "Codex judge exceeded its deadline") from None
    except OSError:
        raise ContractError("codex_judge_start_failed", "Codex judge process could not start") from None
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    return _JudgeChild(process, supervisor, process.stdin, process.stdout, process.stderr)


def _transport_failure(error: OSError) -> ContractError:
    if isinstance(error, TimeoutError):
        return ContractError("codex_judge_timeout", "Codex judge exceeded its deadline")
    return ContractError("codex_judge_process_failed", "Codex judge transport failed")


async def _exchange(child: _JudgeChild, payload: bytes) -> bytes:
    exit_status = asyncio.create_task(child.supervisor.exit_code())
    tasks = (
        asyncio.create_task(_read_bounded(child.stdout, 1024 * 1024)),
        asyncio.create_task(_read_bounded(child.stderr, 65536)),
        exit_status,
        asyncio.create_task(_send_input(child.stdin, payload, exit_status)),
    )
    try:
        stdout, stderr, code, _sent = await asyncio.gather(*tasks)
    finally:
        await _cancel_tasks(tasks)
    if code != 0:
        raise _failed_judge_exit(code, stdout, stderr)
    return stdout


def _failed_judge_exit(code: int, stdout: bytes, stderr: bytes) -> ContractError:
    diagnostic = _process_diagnostic(code, stdout, stderr)
    return ContractError("codex_judge_process_failed", "Codex judge returned a non-zero exit", (diagnostic,))


async def _send_input(stream: asyncio.StreamWriter, payload: bytes, exit_status: asyncio.Task[int]) -> None:
    try:
        stream.write(payload)
        await stream.drain()
    except (BrokenPipeError, ConnectionResetError):
        # Let the supervisor resolve an early stdin close through the child exit.
        await asyncio.shield(exit_status)
    finally:
        stream.close()


async def _cancel_tasks(tasks: tuple[asyncio.Task[Any], ...]) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _stop_and_reap(child: _JudgeChild) -> ContractError | None:
    failure = _stop_judge(child.supervisor)
    cleanup = (
        asyncio.create_task(_discard_to_eof(child.stdout)),
        asyncio.create_task(_discard_to_eof(child.stderr)),
        asyncio.create_task(child.process.wait()),
        asyncio.create_task(child.supervisor.verify_stop()),
    )
    try:
        return await _wait_for_cleanup(child, cleanup, failure)
    finally:
        await _cancel_tasks(cleanup)
        child.supervisor.close()


def _stop_judge(supervisor: JudgeSupervisor) -> ContractError | None:
    """Only the live anchor can signal its group."""
    try:
        supervisor.stop()
    except OSError:
        return ContractError("codex_judge_cleanup_failed", "Judge termination could not complete")
    return None


async def _wait_for_cleanup(
    child: _JudgeChild, cleanup: tuple[asyncio.Task[Any], ...], failure: ContractError | None
) -> ContractError | None:
    try:
        outcomes = await asyncio.wait_for(asyncio.gather(*cleanup, return_exceptions=True), 5)
    except TimeoutError:
        timeout = ContractError("codex_judge_cleanup_timeout", "Judge cleanup exceeded its deadline")
        return _join_cleanup_failure(failure, timeout)
    return _record_cleanup_outcomes(failure, outcomes, child.process.returncode)


def _record_cleanup_outcomes(
    failure: ContractError | None, outcomes: list[object], returncode: int | None
) -> ContractError | None:
    if any(isinstance(item, BaseException) for item in outcomes):
        error = ContractError("codex_judge_cleanup_failed", "Judge cleanup could not complete")
        failure = _join_cleanup_failure(failure, error)
    if returncode != -signal.SIGKILL:
        error = ContractError("codex_judge_cleanup_failed", "Judge supervisor exited unexpectedly")
        failure = _join_cleanup_failure(failure, error)
    return failure


def _raise_cleanup_failure(primary: ContractError | asyncio.CancelledError | None, cleanup: ContractError) -> None:
    if isinstance(primary, asyncio.CancelledError):
        primary.add_note(cleanup.code)
        raise primary
    if primary is not None:
        raise ContractError(
            primary.code, "Judge failed and process cleanup failed", (*primary.details, cleanup)
        ) from None
    raise cleanup from None
