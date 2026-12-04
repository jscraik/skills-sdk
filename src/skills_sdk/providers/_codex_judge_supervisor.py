"""Owned Codex judge process-group anchor and bounded status channel.

The anchor runs as an isolated Python script and uses only the standard library.
The parent owns pipe cleanup and accepts status only from its own anchor.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import asyncio
    from typing import BinaryIO

    from skills_sdk.core.errors import ContractError


_FRAME_PREFIX = b"sdk-judge-supervisor/v1 "
_FRAME_LIMIT = 128
_HELPER_PATH = Path(__file__)


class _Anchor:
    """Serialize child launch against the live session owner's stop request."""

    def __init__(self, control: int, status: int) -> None:
        self.control = control
        self.status = status
        self.transition = threading.Lock()
        self.reporting = threading.Lock()
        self.stopping = threading.Event()

    def run(self, argv: list[str]) -> None:
        reader = threading.Thread(target=self._watch_control, daemon=True)
        reader.start()
        try:
            child = self._start_child(argv)
            _release_data_pipes()
            self._report(b"exit " + str(child.wait()).encode("ascii"))
        except OSError:
            _release_remaining_data_pipes()
            self._report(b"start_failed")
        reader.join()

    def _start_child(self, argv: list[str]) -> subprocess.Popen[bytes]:
        with self.transition:
            if self.stopping.is_set():
                raise OSError("stop requested before launch")
            return subprocess.Popen(argv, close_fds=True)

    def _watch_control(self) -> None:
        try:
            os.read(self.control, 1)
            self.stopping.set()
            with self.transition:
                self._terminate_owned_group()
        except OSError:
            os._exit(125)

    def _terminate_owned_group(self) -> None:
        if not _owns_group():
            raise OSError("supervisor ownership lost")
        with self.reporting:
            self._write_frame(b"stopping")
            os.killpg(os.getpgrp(), signal.SIGKILL)

    def _report(self, frame: bytes) -> None:
        with self.reporting:
            self._write_frame(frame)

    def _write_frame(self, frame: bytes) -> None:
        os.write(self.status, _FRAME_PREFIX + frame + b"\n")


def _owns_group() -> bool:
    return os.getpid() == os.getpgrp() == os.getsid(0)


def _release_data_pipes() -> None:
    # Only the target and its descendants may retain the data pipes.
    for descriptor in (0, 1, 2):
        os.close(descriptor)


def _release_remaining_data_pipes() -> None:
    for descriptor in (0, 1, 2):
        with suppress(OSError):
            os.close(descriptor)


def supervise(control: int, status: int, argv: list[str]) -> None:
    """Run the target under an anchor capable of terminating its own group."""
    _Anchor(control, status).run(argv)


class _LaunchEndpoints:
    """Own the transient descriptors until a transport or subprocess takes them."""

    def __init__(self) -> None:
        self.control_read: int | None = None
        self.status_read: int | None = None
        self.status_write: int | None = None

    def close(self) -> None:
        for descriptor in (self.control_read, self.status_read, self.status_write):
            if descriptor is not None:
                os.close(descriptor)


class JudgeSupervisor:
    """Own control endpoints without signalling a cached process identity."""

    def __init__(self) -> None:
        import asyncio

        self.control: int | None = None
        self.transport: asyncio.ReadTransport | None = None
        self.pipe: BinaryIO | None = None
        self.reader = asyncio.StreamReader(limit=_FRAME_LIMIT)
        self.frames: list[str] = []

    async def launch(self, argv: tuple[str, ...], cwd: Path) -> asyncio.subprocess.Process:
        """Give private descriptors only to the trusted standalone anchor."""
        endpoints = _LaunchEndpoints()
        launched = False
        try:
            control, status = await self._connect_endpoints(endpoints)
            process = await _spawn_anchor(argv, cwd, control, status)
            launched = True
            return process
        finally:
            endpoints.close()
            if not launched:
                self._cleanup_failed_launch(sys.exception())

    async def _connect_endpoints(self, endpoints: _LaunchEndpoints) -> tuple[int, int]:
        import asyncio

        control, self.control = os.pipe()
        endpoints.control_read = control
        read_status, write_status = os.pipe()
        endpoints.status_read, endpoints.status_write = read_status, write_status
        self.pipe = os.fdopen(read_status, "rb", buffering=0)
        endpoints.status_read = None
        self.transport, _protocol = await asyncio.get_running_loop().connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(self.reader), self.pipe
        )
        return control, write_status

    def _cleanup_failed_launch(self, error: BaseException | None) -> None:
        for release in (self.stop, self.close):
            try:
                release()
            except OSError:
                if error is None:
                    raise
                error.add_note("codex_judge_cleanup_failed")

    def stop(self) -> None:
        """Release control once; EOF asks the live anchor to stop its own group."""
        descriptor, self.control = self.control, None
        if descriptor is not None:
            os.close(descriptor)

    def close(self) -> None:
        """Release the status pipe after bounded readers have finished."""
        if self.transport is not None:
            self.transport.close()
        elif self.pipe is not None:
            self.pipe.close()

    async def frame(self) -> str:
        """Accept only small ASCII frames from the isolated supervisor."""
        import asyncio

        try:
            raw = await self.reader.readuntil(b"\n")
            value = _decode_frame(raw, len(self.frames))
        except (ValueError, UnicodeError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            raise _supervisor_error(
                "codex_judge_protocol_invalid", "Judge supervisor returned invalid status"
            ) from None
        self.frames.append(value)
        return value

    async def exit_code(self) -> int:
        """Require target completion rather than inferring it from anchor exit."""
        value = await self.frame()
        if value == "start_failed":
            raise _supervisor_error("codex_judge_start_failed", "Codex judge process could not start")
        if not value.startswith("exit "):
            raise _supervisor_error("codex_judge_process_failed", "Judge supervisor stopped before completion")
        return int(value[5:])

    async def verify_stop(self) -> None:
        """Require one owned stop frame and reject extra status."""
        while "stopping" not in self.frames:
            await self.frame()
        if self.frames.count("stopping") != 1 or await self.reader.read(1):
            raise _supervisor_error("codex_judge_cleanup_failed", "Judge supervisor cleanup could not be verified")


async def _spawn_anchor(argv: tuple[str, ...], cwd: Path, control: int, status: int) -> asyncio.subprocess.Process:
    import asyncio

    command = (sys.executable, "-I", str(_HELPER_PATH), str(control), str(status), *argv)
    return await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        pass_fds=(control, status),
    )


def _decode_frame(raw: bytes, frames_seen: int) -> str:
    if len(raw) > _FRAME_LIMIT or frames_seen >= 2:
        raise ValueError("supervisor frame limit")
    value = _decode_versioned_payload(raw)
    if value not in ("stopping", "start_failed") and not _valid_exit_frame(value):
        raise ValueError("supervisor exit code")
    return value


def _decode_versioned_payload(raw: bytes) -> str:
    if not raw.startswith(_FRAME_PREFIX):
        raise ValueError("supervisor version")
    return raw[len(_FRAME_PREFIX) : -1].decode("ascii")


def _valid_exit_frame(value: str) -> bool:
    if not value.startswith("exit "):
        return False
    code = value[5:]
    number = int(code)
    return str(number) == code and -255 <= number <= 255


def _supervisor_error(code: str, message: str) -> ContractError:
    from skills_sdk.core.errors import ContractError

    return ContractError(code, message)


if __name__ == "__main__":
    if len(sys.argv) < 4 or not _owns_group():
        sys.exit(125)
    supervise(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3:])
