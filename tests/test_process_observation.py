"""Prove termination observation cannot accept a live original or unknown state."""

import errno
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pytest


def pid_marker_script(marker: Path, pid: Literal["p.pid", "child.pid", "os.getpid()"]) -> str:
    """Publish a complete PID in a single-writer subprocess fixture."""
    return (
        f"from pathlib import Path; marker = Path({str(marker)!r}); "
        "pending = marker.with_name(marker.name + '.tmp'); "
        f"pending.write_text(str({pid})); pending.replace(marker)"
    )


@dataclass(frozen=True)
class ProcessObservation:
    """Retain a kernel birth identity where the platform exposes one."""

    state: str
    birth: str | None


def read_linux_process(pid: int, proc: Path = Path("/proc")) -> ProcessObservation | None:
    """Read state and start ticks, failing closed on malformed or unreadable data."""
    if pid <= 0:
        raise ValueError("observation requires a positive process id")
    try:
        record = (proc / str(pid) / "stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        if not proc.is_dir():
            raise OSError("process identity source unavailable") from None
        return None
    return _parse_linux_identity(pid, record)


def _parse_linux_identity(pid: int, record: str) -> ProcessObservation:
    prefix, separator, tail = record.rpartition(")")
    fields = tail.split()
    if not separator or prefix.split(" ", 1)[0] != str(pid) or len(fields) < 20:
        raise ValueError("invalid process identity record")
    state, birth = fields[0], fields[19]
    if not _valid_linux_identity(state, birth):
        raise ValueError("invalid process state or birth identity")
    return ProcessObservation(state, birth)


def _valid_linux_identity(state: str, birth: str) -> bool:
    return (
        state in {"R", "S", "D", "Z", "T", "t", "X", "x", "K", "W", "P", "I"} and birth.isascii() and birth.isdecimal()
    )


def read_process(pid: int) -> ProcessObservation | None:
    """On non-Linux hosts require disappearance rather than infer PID reuse."""
    if pid <= 0:
        raise ValueError("observation requires a positive process id")
    if sys.platform == "linux":
        return read_linux_process(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    return ProcessObservation("present", None)


def assert_process_terminated(
    pid: int,
    original: ProcessObservation,
    *,
    timeout: float = 2,
    observe: Callable[[int], ProcessObservation | None] = read_process,
) -> None:
    """Reject a live original; a zombie proves termination, not orphan reaping."""
    deadline = time.monotonic() + timeout
    while True:
        current = observe(pid)
        if _terminated_or_replaced(current, original):
            return
        assert time.monotonic() < deadline, f"original process survived cleanup: {original!r}; observed {current!r}"
        time.sleep(0.01)


def _terminated_or_replaced(current: ProcessObservation | None, original: ProcessObservation) -> bool:
    if current is None:
        return True
    if original.birth is None or current.birth is None:
        return False
    return current.birth != original.birth or current.state == "Z"


@pytest.mark.parametrize("current", [None, ProcessObservation("Z", "100"), ProcessObservation("S", "101")])
def test_disappeared_zombie_and_reused_pid_are_not_live_originals(current: ProcessObservation | None) -> None:
    assert_process_terminated(123, ProcessObservation("S", "100"), timeout=0, observe=lambda pid: current)


@pytest.mark.parametrize(
    "current", [ProcessObservation("S", "100"), ProcessObservation("present", None), ProcessObservation("Z", None)]
)
def test_live_or_unidentified_original_cannot_clear(current: ProcessObservation) -> None:
    with pytest.raises(AssertionError, match="survived cleanup"):
        assert_process_terminated(123, ProcessObservation("S", "100"), timeout=0, observe=lambda pid: current)


def test_unreadable_identity_does_not_clear() -> None:
    def denied(pid: int) -> ProcessObservation | None:
        raise PermissionError("controlled identity denial")

    with pytest.raises(PermissionError):
        assert_process_terminated(123, ProcessObservation("S", "100"), timeout=0, observe=denied)


@pytest.mark.parametrize(
    "record", ["", "123 (name) S", "124 (name) S " + "0 " * 18 + "100", "123 (name) ? " + "0 " * 18 + "100"]
)
def test_malformed_identity_does_not_clear(tmp_path: Path, record: str) -> None:
    path = tmp_path / "123"
    path.mkdir()
    (path / "stat").write_text(record)
    with pytest.raises(ValueError):
        read_linux_process(123, tmp_path)


def test_linux_identity_handles_parentheses_in_command(tmp_path: Path) -> None:
    path = tmp_path / "123"
    path.mkdir()
    (path / "stat").write_text("123 (worker (name)) Z " + "0 " * 18 + "100")
    assert read_linux_process(123, tmp_path) == ProcessObservation("Z", "100")
    assert read_linux_process(124, tmp_path) is None


def test_missing_identity_source_does_not_clear(tmp_path: Path) -> None:
    with pytest.raises(OSError, match="identity source unavailable"):
        read_linux_process(123, tmp_path / "unavailable")


@pytest.mark.parametrize("source_available", [True, False])
def test_linux_process_disappears_during_stat_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source_available: bool
) -> None:
    proc = tmp_path / "proc"
    if source_available:
        proc.mkdir()

    _simulate_process_disappearance(monkeypatch, proc)
    if source_available:
        assert read_linux_process(123, proc) is None
    else:
        with pytest.raises(OSError, match="process identity source unavailable"):
            read_linux_process(123, proc)


def _simulate_process_disappearance(monkeypatch: pytest.MonkeyPatch, proc: Path) -> None:
    def vanished(path: Path) -> str:
        assert path == proc / "123" / "stat"
        raise ProcessLookupError(errno.ESRCH, "process disappeared during stat read")

    monkeypatch.setattr(Path, "read_text", vanished)


@pytest.mark.parametrize("error", [PermissionError(errno.EACCES, "denied"), OSError(errno.EIO, "I/O error")])
def test_linux_stat_other_read_errors_do_not_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    def failed(path: Path) -> str:
        assert path == tmp_path / "123" / "stat"
        raise error

    monkeypatch.setattr(Path, "read_text", failed)
    with pytest.raises(type(error)) as observed:
        read_linux_process(123, tmp_path)
    assert observed.value.errno == error.errno


def test_real_live_child_is_rejected_then_owned_wait_proves_disappearance() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        original = read_process(child.pid)
        assert original is not None
        with pytest.raises(AssertionError, match="survived cleanup"):
            assert_process_terminated(child.pid, original, timeout=0.02)
    finally:
        child.terminate()
        child.wait(timeout=3)
    assert_process_terminated(child.pid, original)


@pytest.mark.skipif(sys.platform != "linux", reason="requires native Linux procfs zombie observation")
def test_native_linux_zombie_is_dead_even_while_pid_probe_succeeds() -> None:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        original = read_process(child.pid)
        assert original is not None
        _wait_for_zombie(child.pid)
        os.kill(child.pid, 0)
        assert_process_terminated(child.pid, original, timeout=0)
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=3)


def _wait_for_zombie(pid: int) -> None:
    deadline = time.monotonic() + 2
    while True:
        current = read_process(pid)
        assert current is not None
        if current.state == "Z":
            return
        assert time.monotonic() < deadline, "owned child did not exit"
        time.sleep(0.01)
