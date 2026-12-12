"""Descriptor-based file and lock operations for local entrypoint maintenance."""

from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import os
import platform
import stat
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from skills_sdk.validation.skill_package import _open_directory_tree


@dataclass(frozen=True, slots=True)
class CapturedFile:
    data: bytes
    digest: str
    device: int
    inode: int
    mode: int


_MAX_FILE_BYTES = 8 * 1024 * 1024


def _capture(parent: int, name: str) -> CapturedFile:
    """Capture a bounded regular file without following symbolic links."""
    descriptor = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    try:
        return _read_captured_file(descriptor)
    finally:
        os.close(descriptor)


def _read_captured_file(descriptor: int) -> CapturedFile:
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_FILE_BYTES:
        raise ValueError("entrypoint must be a regular file no larger than 8 MiB")
    with os.fdopen(os.dup(descriptor), "rb") as stream:
        data = stream.read(_MAX_FILE_BYTES + 1)
    after = os.fstat(descriptor)
    if _file_snapshot(before) != _file_snapshot(after) or len(data) != before.st_size:
        raise ValueError("entrypoint changed during capture")
    return CapturedFile(data, hashlib.sha256(data).hexdigest(), before.st_dev, before.st_ino, before.st_mode)


def _file_snapshot(observed: os.stat_result) -> tuple[int, int, int]:
    return observed.st_size, observed.st_mtime_ns, observed.st_ctime_ns


@contextmanager
def _opened_directories(*paths: Path) -> Generator[list[int]]:
    descriptors: list[int] = []
    with ExitStack() as stack:
        for path in paths:
            descriptor = _open_directory_tree(path)
            stack.callback(os.close, descriptor)
            descriptors.append(descriptor)
        yield descriptors


def _write_stage(parent: int, name: str, source: CapturedFile, current: CapturedFile) -> int:
    """Write and sync an exclusive staged replacement with the current mode."""
    mode = stat.S_IMODE(current.mode) & 0o777
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=parent)
    try:
        _sync_stage(descriptor, source.data, mode)
        return descriptor
    except (OSError, ValueError):
        try:
            _remove_owned(parent, name, descriptor)
        finally:
            os.close(descriptor)
        raise


def _sync_stage(descriptor: int, data: bytes, mode: int) -> None:
    with os.fdopen(os.dup(descriptor), "wb") as stream:
        stream.write(data)
        stream.flush()
    os.fchmod(descriptor, mode)
    os.fsync(descriptor)


def _remove_owned(parent: int, name: str, descriptor: int) -> None:
    """Remove a path only when it still names the operation-owned inode."""
    try:
        observed = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    owned = os.fstat(descriptor)
    if (observed.st_dev, observed.st_ino) != (owned.st_dev, owned.st_ino):
        raise ValueError("operation-owned path was replaced; refusing cleanup")
    os.unlink(name, dir_fd=parent)


def _remove_captured(parent: int, name: str, captured: CapturedFile) -> None:
    """Remove a captured path only while it retains the captured identity."""
    observed = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (observed.st_dev, observed.st_ino) != (captured.device, captured.inode):
        raise ValueError("captured path was replaced; refusing removal")
    os.unlink(name, dir_fd=parent)


def _write_snapshot(parent: int, name: str, captured: CapturedFile) -> None:
    descriptor = _write_stage(parent, name, captured, captured)
    os.close(descriptor)
    os.fsync(parent)


def _same_snapshot(left: CapturedFile, right: CapturedFile) -> bool:
    return (
        left.data == right.data
        and left.digest == right.digest
        and stat.S_IMODE(left.mode) == (stat.S_IMODE(right.mode) & 0o777)
    )


def _same_published(published: CapturedFile, source: CapturedFile, current: CapturedFile) -> bool:
    """Confirm published bytes and the sanitized original target mode."""
    return (
        published.data == source.data
        and published.digest == source.digest
        and stat.S_IMODE(published.mode) == (stat.S_IMODE(current.mode) & 0o777)
    )


def _exchange(parent: int, left: str, right: str) -> None:
    """Atomically exchange two names or fail closed before publication."""
    libc = ctypes.CDLL(None, use_errno=True)
    system = platform.system()
    function_name = {"Darwin": "renameatx_np", "Linux": "renameat2"}.get(system, "")
    function = getattr(libc, function_name, None) if function_name else None
    if function is None:
        raise OSError(errno.ENOTSUP, "atomic path exchange is unavailable")
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    if function(parent, os.fsencode(left), parent, os.fsencode(right), 0x00000002) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


@contextmanager
def _locked_file(parent: int, name: str) -> Generator[None]:
    lock = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    try:
        if not stat.S_ISREG(os.fstat(lock).st_mode):
            raise ValueError("runtime lock must be a regular file")
        _take_lock(lock)
        yield
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)


def _take_lock(lock: int) -> None:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise ValueError("another maintenance operation holds the runtime lock") from exc
