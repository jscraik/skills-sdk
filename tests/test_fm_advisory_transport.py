"""Actual supervised timeout and cancellation proof without live model calls."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from test_fm_advisory import _driver, _verdict, request_data
from test_process_observation import assert_process_terminated, pid_marker_script, read_process

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.advisory import FMAdvisoryRequest, FMAdvisoryResult
from skills_sdk.providers import fm_advisory
from skills_sdk.providers.fm_advisory import advise_with_fm


@pytest.mark.parametrize("cancel", [False, True])
def test_advisory_timeout_or_cancel_stops_descendant(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    cancel: bool,
) -> None:
    marker = tmp_path / "owned-child.pid"
    calls, roots = _stub_transport(monkeypatch, marker)
    asyncio.run(_invoke_controlled_transport(marker, cancel))
    assert len(calls) == 2
    assert roots and all(not root.exists() for root in roots)


def _descendant_script(marker: Path) -> str:
    return (
        "import subprocess,sys,time; "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        f"{pid_marker_script(marker, 'p.pid')}; time.sleep(60)"
    )


def test_descendant_pid_is_hidden_until_complete(tmp_path: Path) -> None:
    marker = tmp_path / "owned-child.pid"
    probe = (
        "import pathlib, subprocess, time, types\n"
        "subprocess.Popen = lambda *args: types.SimpleNamespace(pid=12345)\n"
        "time.sleep = lambda seconds: None\n"
        "def observe(path, text):\n"
        "    with path.open('w') as stream:\n"
        f"        assert not pathlib.Path({str(marker)!r}).exists()\n"
        "        stream.write(text)\n"
        "pathlib.Path.write_text = observe\n"
    )
    subprocess.run([sys.executable, "-I", "-c", probe + _descendant_script(marker)], check=True, timeout=5)
    assert marker.read_text() == "12345"


def _stub_transport(monkeypatch: pytest.MonkeyPatch, marker: Path) -> tuple[list[tuple[str, ...]], list[Path]]:
    original_run = fm_advisory._run
    calls: list[tuple[str, ...]] = []
    roots: list[Path] = []

    async def controlled(argv: tuple[str, ...], cwd: Path, payload: bytes, seconds: float) -> bytes:
        calls.append(argv)
        if argv[1] == "config":
            return b"(none)"
        roots.append(cwd)
        return await original_run((sys.executable, "-c", _descendant_script(marker)), cwd, payload, seconds)

    monkeypatch.setattr(fm_advisory, "_run", controlled)
    monkeypatch.setattr(fm_advisory, "_availability", lambda: None)
    return calls, roots


async def _invoke_controlled_transport(marker: Path, cancel: bool) -> None:
    request = FMAdvisoryRequest.model_validate(request_data())
    task = asyncio.create_task(fm_advisory.advise_with_fm(request, timeout_seconds=30 if cancel else 3))
    try:
        pid = await _wait_for_descendant(marker, 3000 if cancel else 300)
        observed = read_process(pid)
        assert observed is not None
        await _assert_transport_outcome(task, cancel)
        assert_process_terminated(pid, observed)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _wait_for_descendant(marker: Path, polls: int) -> int:
    for _ in range(polls):
        if marker.exists():
            break
        await asyncio.sleep(0.01)
    assert marker.exists(), "controlled child did not start"
    return int(marker.read_text())


async def _assert_transport_outcome(task: asyncio.Task[FMAdvisoryResult], cancel: bool) -> None:
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return
    result = await task
    assert result.status == "error" and result.reason == "execution_timeout"
    assert result.generation_attempted and result.judgement is None


@pytest.mark.parametrize("phase", ["config", "respond"])
@pytest.mark.parametrize("code", ["codex_judge_start_failed", "codex_judge_process_failed"])
def test_subprocess_failures_preserve_attempt_provenance(
    monkeypatch: pytest.MonkeyPatch, phase: str, code: str
) -> None:
    """Execution failures must stay distinct from model judgements at either phase."""
    calls = _stub_failing_transport(monkeypatch, phase, code)
    result = asyncio.run(advise_with_fm(FMAdvisoryRequest.model_validate(request_data())))
    assert calls == (["config"] if phase == "config" else ["config", "respond"])
    assert result.status == "error" and result.reason == "execution_failed"
    assert result.generation_attempted is (phase == "respond")
    assert result.judgement is None and result.evidence == ()
    assert result.advisory_only and not result.acceptance_authorized
    SchemaRegistry().validate("fm-advisory.v1", result.model_dump(mode="json"))


def _stub_failing_transport(monkeypatch: pytest.MonkeyPatch, phase: str, code: str) -> list[str]:
    calls = []

    async def failing(argv: tuple[str, ...], cwd: Path, payload: bytes, seconds: float) -> bytes:
        calls.append(argv[1])
        if argv[1] == phase:
            raise ContractError(code, "controlled process failure")
        assert argv[1] == "config"
        return b"(none)"

    monkeypatch.setattr(fm_advisory, "_availability", lambda: None)
    monkeypatch.setattr(fm_advisory, "_run", failing)
    return calls


class _CleanupFailure:
    def __init__(self, root: Path) -> None:
        self.root = root

    def __enter__(self) -> str:
        return str(self.root)

    def __exit__(self, kind: object, error: object, trace: object) -> None:
        raise OSError("controlled cleanup failure")


def test_cleanup_failure_preserves_generation_attempt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls = _driver(monkeypatch, _verdict())
    monkeypatch.setattr(fm_advisory, "TemporaryDirectory", lambda **kwargs: _CleanupFailure(tmp_path))
    result = asyncio.run(advise_with_fm(FMAdvisoryRequest.model_validate(request_data())))
    assert result.status == "error" and result.reason == "execution_failed"
    assert result.generation_attempted is True and result.judgement is None and len(calls) == 2


def test_cleanup_failure_does_not_swallow_cancellation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def cancelled(argv: tuple[str, ...], cwd: Path, payload: bytes, seconds: float) -> bytes:
        if argv[1] == "config":
            return b"(none)"
        raise asyncio.CancelledError

    monkeypatch.setattr(fm_advisory, "_run", cancelled)
    monkeypatch.setattr(fm_advisory, "_availability", lambda: None)
    monkeypatch.setattr(fm_advisory, "TemporaryDirectory", lambda **kwargs: _CleanupFailure(tmp_path))
    with pytest.raises(asyncio.CancelledError) as raised:
        asyncio.run(advise_with_fm(FMAdvisoryRequest.model_validate(request_data())))
    assert "fm_advisory_cleanup_failed" in raised.value.__notes__
