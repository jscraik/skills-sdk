"""Codex judge subprocess deadlines, lifecycle, and diagnostics."""

import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_codex_judge import _events, _executable
from test_process_observation import ProcessObservation, assert_process_terminated, read_process

from skills_sdk.core.errors import ContractError
from skills_sdk.providers import _codex_judge_process, codex_judge
from skills_sdk.providers.codex_judge import CodexJudgeAdapter, CodexJudgeSettings, _discard_to_eof, _run


async def _assert_launcher_timeout_terminates_child(root: Path, marker: Path, script: str) -> None:
    operation = asyncio.create_task(_run((sys.executable, "-c", script), root, b"", 1))
    try:
        pid, original = await _read_subprocess_marker(marker)
        with pytest.raises(ContractError) as raised:
            await operation
        assert raised.value.code == "codex_judge_timeout"
        assert_process_terminated(pid, original)
    finally:
        if not operation.done():
            operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)


async def _read_subprocess_marker(marker: Path) -> tuple[int, ProcessObservation]:
    for _ in range(100):
        if marker.exists():
            break
        await asyncio.sleep(0.01)
    assert marker.exists(), "fixture did not start"
    pid = int(marker.read_text())
    original = read_process(pid)
    assert original is not None, "fixture exited before timeout"
    return pid, original


def _short_budget_adapter(root: Path) -> CodexJudgeAdapter:
    executable = _executable(root, "raise AssertionError('controlled path only')")
    settings = CodexJudgeSettings("model", "0.153.4", (), timeout_seconds=1)
    return CodexJudgeAdapter(executable, root, settings, "Rubric")


def _patch_budgeted_startup(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    calls: list[float] = []

    async def controlled(argv: tuple[str, ...], root: Path, payload: bytes, seconds: float) -> bytes:
        calls.append(seconds)
        assert 0 < seconds <= 1
        if "--version" in argv:
            await asyncio.sleep(0.02)
            return b"codex-cli 0.153.4"
        assert seconds < calls[0]
        return _events().encode()

    monkeypatch.setattr(codex_judge, "_run", controlled)
    return calls


def _patch_slow_startup(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    async def startup_with_slow_cleanup(argv: tuple[str, ...], root: Path, payload: bytes, seconds: float) -> bytes:
        calls.append(argv)
        assert "--version" in argv, "exhausted budget reached model execution"
        await asyncio.sleep(1.01)
        return b"codex-cli 0.153.4"

    monkeypatch.setattr(codex_judge, "_run", startup_with_slow_cleanup)
    return calls


def test_primary_process_failure_survives_cleanup_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cleanup diagnostics supplement rather than replace the original failure."""

    async def failed_drain(stream: asyncio.StreamReader) -> None:
        raise OSError("fixture drain failure")

    monkeypatch.setattr(_codex_judge_process, "_discard_to_eof", failed_drain)
    with pytest.raises(ContractError) as raised:
        asyncio.run(_run((sys.executable, "-c", "raise SystemExit(7)"), tmp_path, b"", 5))
    assert raised.value.code == "codex_judge_process_failed"
    assert raised.value.details[0].exit_code == 7
    assert raised.value.details[1].code == "codex_judge_cleanup_failed"


def test_cleanup_deadline_returns_a_typed_blocker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A cleanup deadline must not leak a raw timeout across the adapter boundary."""

    async def expired(awaitable: asyncio.Future[object], timeout: float) -> object:
        assert timeout == 5
        awaitable.cancel()
        await asyncio.gather(awaitable, return_exceptions=True)
        raise TimeoutError

    executable = _executable(tmp_path, "raise AssertionError('not reached')")
    monkeypatch.setattr(asyncio, "wait_for", expired)
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_cleanup_timeout"


def test_timeout_reaps_child_and_cleans_work_directory(tmp_path: Path) -> None:
    executable = _executable(tmp_path, "time.sleep(20)")
    settings = CodexJudgeSettings("gpt-6.1-sol", "0.153.4", (), timeout_seconds=1)
    adapter = CodexJudgeAdapter(executable, tmp_path, settings, "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_timeout"
    assert not list(tmp_path.glob("sdk-judge-*"))


def test_startup_diagnostics_are_drained_before_stdin(tmp_path: Path) -> None:
    """A noisy child must read a large prompt without a false pipe deadlock."""
    script = (
        "import sys; sys.stderr.write('x'*60000); sys.stderr.flush(); data=sys.stdin.buffer.read(); print(len(data))"
    )
    output = asyncio.run(_run((sys.executable, "-c", script), tmp_path, b"x" * 65536, 5))
    assert output.strip() == b"65536"


def test_timeout_cleans_launcher_descendants_that_keep_output_pipes_open(tmp_path: Path) -> None:
    """A successful launcher exit must not leave its native child running."""
    marker = tmp_path / "grandchild.pid"
    script = (
        "import subprocess,sys,pathlib; "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
        f"marker=pathlib.Path({str(marker)!r}); pending=marker.with_suffix('.pid.tmp'); "
        "pending.write_text(str(p.pid)); pending.replace(marker)"
    )

    asyncio.run(_assert_launcher_timeout_terminates_child(tmp_path, marker, script))


def test_cleanup_discards_large_residual_pipe_without_retaining_output() -> None:
    """Cleanup must consume residual diagnostics rather than hit a second cap."""

    async def drain() -> None:
        stream = asyncio.StreamReader()
        stream.feed_data(b"x" * 300000)
        stream.feed_eof()
        await _discard_to_eof(stream)
        assert stream.at_eof()

    asyncio.run(drain())


def test_version_probe_and_execution_share_the_requested_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Startup cannot exceed or reset a short requested native execution budget."""
    calls = _patch_budgeted_startup(monkeypatch)
    adapter = _short_budget_adapter(tmp_path)
    result = asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))

    assert result.score == 0.9 and len(calls) == 2


def test_hanging_version_probe_respects_short_native_budget(tmp_path: Path) -> None:
    """A stalled startup cannot silently use the separate ten-second cap."""
    executable = tmp_path / "hanging-version"
    executable.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
    executable.chmod(0o755)
    adapter = CodexJudgeAdapter(
        executable, tmp_path, CodexJudgeSettings("model", "0.153.4", (), timeout_seconds=1), "Rubric"
    )
    started = time.monotonic()
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_timeout"
    assert time.monotonic() - started < 4
    assert not list(tmp_path.glob("sdk-judge-*"))


def test_exhausted_startup_budget_prevents_execution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Successful startup cleanup can exhaust the budget before any second process."""
    calls = _patch_slow_startup(monkeypatch)
    adapter = _short_budget_adapter(tmp_path)
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_timeout" and len(calls) == 1


def test_overlapping_assessment_is_rejected_without_replacing_active_state(tmp_path: Path) -> None:
    executable = _executable(tmp_path, "time.sleep(0.2); print(" + repr(_events()) + ")")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")

    async def overlap() -> None:
        first = asyncio.create_task(adapter.assess("First", "Response", (("scope", "Scope"),)))
        await asyncio.sleep(0)
        with pytest.raises(ContractError) as raised:
            await adapter.assess("Second", "Response", (("scope", "Scope"),))
        assert raised.value.code == "codex_judge_busy"
        observed = await first
        assert adapter.last_observation == observed

    asyncio.run(overlap())


def test_early_exit_preserves_safe_diagnostic_without_leaking_stderr(tmp_path: Path) -> None:
    """A child rejecting startup before reading stdin retains cause and exit code."""
    script = (
        "import sys; sys.stderr.write('failed to initialize in-process app-server client: '"
        "'secret-token=fixture-sensitive-value'); sys.exit(7)"
    )
    with pytest.raises(ContractError) as raised:
        asyncio.run(_run((sys.executable, "-c", script), tmp_path, b"x" * 65536, 5))
    error = raised.value
    assert error.code == "codex_judge_process_failed"
    diagnostic = error.details[0]
    assert diagnostic.exit_code == 7
    assert diagnostic.category == "app_server_initialization"
    assert diagnostic.stderr_bytes > 0 and len(diagnostic.stderr_sha256) == 64
    assert "secret-token" not in repr(error.details) and "fixture-sensitive-value" not in repr(error.details)


def test_early_stdin_close_keeps_successful_child_output(tmp_path: Path) -> None:
    script = "import os, sys; os.close(0); sys.stdout.write('complete')"
    output = asyncio.run(_run((sys.executable, "-c", script), tmp_path, b"x" * (1024 * 1024), 5))

    assert output == b"complete"


@pytest.mark.parametrize("closure", [BrokenPipeError, ConnectionResetError])
@pytest.mark.parametrize("code", [0, 7])
def test_closed_pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closure: type[OSError], code: int) -> None:
    """Exercise both errors without relying on the host's pipe implementation."""
    drain = AsyncMock(side_effect=closure)
    monkeypatch.setattr(asyncio.StreamWriter, "drain", drain)
    script = f"import sys\nprint('done')\nprint('invalid schema', file=sys.stderr)\nsys.exit({code})"
    run = _run((sys.executable, "-c", script), tmp_path, b"payload", 5)
    if code == 0:
        assert asyncio.run(run) == b"done\n"
    else:
        with pytest.raises(ContractError) as error:
            asyncio.run(run)
        (diagnostic,) = error.value.details
        assert diagnostic.exit_code == code and diagnostic.category == "output_schema_rejected"
    drain.assert_awaited_once()
