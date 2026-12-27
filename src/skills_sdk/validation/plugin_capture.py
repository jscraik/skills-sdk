"""Bounded whole-plugin capture, never executing package resources."""

from __future__ import annotations

import hashlib
import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass, field
from operator import attrgetter
from pathlib import Path

from skills_sdk.core.package_safety import UNSAFE_PACKAGE_DIRECTORIES, unsafe_package_file_reason
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.plugin import PluginCapturedFile
from skills_sdk.validation.skill_package import _open_directory_tree

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_FILES = 1024
MAX_RESOURCES = 2048
MAX_DEPTH = 64


def _metadata(descriptor: int) -> tuple[int, ...]:
    """Return descriptor identity, mode, size and timestamps for detecting capture drift."""
    return _stat_metadata(os.fstat(descriptor))


def _stat_metadata(value: os.stat_result) -> tuple[int, ...]:
    """Compare pathname and descriptor observations using the same capture fields."""
    return (value.st_dev, value.st_ino, value.st_mode, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def _read_file(parent: int, name: str) -> tuple[bytes, int, tuple[int, ...]]:
    """Read a bounded regular file without following links and return bytes and permissions."""
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        before = _metadata(descriptor)
        _validate_file_metadata(before)
        payload = _read_bytes(descriptor, before[3] + 1)
        if before != _metadata(descriptor) or len(payload) != before[3]:
            raise ValueError("plugin source changed during capture")
        return payload, stat.S_IMODE(before[2]), before
    finally:
        os.close(descriptor)


def _validate_file_metadata(metadata: tuple[int, ...]) -> None:
    mode, size = metadata[2:4]
    if not stat.S_ISREG(mode) or mode & 0o7000 or size > MAX_FILE_BYTES:
        raise ValueError("plugin files require bounded ordinary regular-file bytes")


def _read_bytes(descriptor: int, remaining: int) -> bytes:
    chunks: list[bytes] = []
    while remaining:
        chunk = os.read(descriptor, min(remaining, 1024 * 1024))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _recheck_entries(root: int, entries: dict[str, tuple[int, ...]]) -> None:
    """Reopen captured entries without links and reject metadata drift across traversal."""
    for path, expected in entries.items():
        _recheck_entry(root, path, expected)


def _recheck_entry(root: int, path: str, expected: tuple[int, ...]) -> None:
    descriptor = os.dup(root)
    try:
        parts = path.split("/") if path else []
        for component in parts[:-1]:
            descriptor = _descend(descriptor, component, directory=True)
        if parts:
            descriptor = _reopen_leaf(descriptor, parts[-1], expected)
        if expected != _metadata(descriptor):
            raise ValueError("plugin source changed during capture")
    finally:
        os.close(descriptor)


def _reopen_leaf(parent: int, component: str, expected: tuple[int, ...]) -> int:
    value = os.stat(component, dir_fd=parent, follow_symlinks=False)
    if stat.S_IFMT(value.st_mode) != stat.S_IFMT(expected[2]) or _stat_metadata(value) != expected:
        raise ValueError("plugin source changed during capture")
    return _descend(parent, component, directory=stat.S_ISDIR(expected[2]))


def _descend(parent: int, component: str, *, directory: bool) -> int:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY
    child = os.open(component, flags, dir_fd=parent)
    os.close(parent)
    return child


@dataclass
class _PluginCapture:
    payloads: dict[str, bytes] = field(default_factory=dict)
    records: list[PluginCapturedFile] = field(default_factory=list)
    directories: list[str] = field(default_factory=list)
    entries: dict[str, tuple[int, ...]] = field(default_factory=dict)
    resource_count: int = 0
    total_size: int = 0

    def _visit(self, descriptor: int, prefix: str, depth: int, *, exclude_git: bool = False) -> None:
        before = _metadata(descriptor)
        self.entries[prefix] = before
        if depth > MAX_DEPTH or before[2] & 0o7000:
            raise ValueError("plugin directory exceeds ordinary capture bounds")
        for name in self._directory_names(descriptor, exclude_git=exclude_git):
            self._capture_child(descriptor, name, prefix, depth)
        if before != _metadata(descriptor):
            raise ValueError("plugin directory changed during capture")

    def _directory_names(self, descriptor: int, *, exclude_git: bool) -> list[str]:
        names: list[str] = []
        with os.scandir(descriptor) as iterator:
            for entry in iterator:
                if exclude_git and entry.name == ".git":
                    continue
                self.resource_count += 1
                if self.resource_count > MAX_RESOURCES:
                    raise ValueError("plugin resources exceed their bound")
                names.append(entry.name)
        return sorted(names)

    def _capture_child(self, parent: int, name: str, prefix: str, depth: int) -> None:
        path = _plugin_resource_path(prefix, name)
        value = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if stat.S_ISDIR(value.st_mode):
            self._capture_directory(parent, name, path, depth + 1)
        else:
            self._capture_file(parent, name, path, value)

    def _capture_directory(self, parent: int, name: str, path: str, depth: int) -> None:
        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            self.directories.append(path)
            self._visit(child, path, depth)
        finally:
            os.close(child)

    def _capture_file(self, parent: int, name: str, path: str, value: os.stat_result) -> None:
        if not stat.S_ISREG(value.st_mode):
            raise ValueError("plugin files require bounded ordinary regular-file bytes")
        self._validate_file_budget(value.st_size)
        payload, mode, metadata = _read_file(parent, name)
        self.entries[path] = metadata
        self.total_size += len(payload)
        if self.total_size > MAX_TOTAL_BYTES:
            raise ValueError("plugin bytes exceed their bound")
        self.payloads[path] = payload
        self.records.append(_captured_file(path, payload, mode))

    def _validate_file_budget(self, size: int) -> None:
        if len(self.records) >= MAX_FILES or self.total_size + size > MAX_TOTAL_BYTES:
            raise ValueError("plugin capture exceeds its resource budget")


def _captured_file(path: str, payload: bytes, mode: int) -> PluginCapturedFile:
    return PluginCapturedFile(
        path=path,
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        permission_mode=mode,
    )


def _plugin_resource_path(prefix: str, name: str) -> str:
    path = f"{prefix}/{name}" if prefix else name
    path.encode("utf-8")
    require_portable_relative_path(path)
    if name.lower() in UNSAFE_PACKAGE_DIRECTORIES or unsafe_package_file_reason(name) is not None:
        raise ValueError("unsafe plugin resource")
    return path


def _capture_plugin_descriptor(
    descriptor: int, *, exclude_root_git: bool = False, directory_modes: dict[str, int] | None = None
) -> tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]:
    """Capture the directory retained by the caller using bounded, no-follow reads."""
    if not getattr(os, "O_NONBLOCK", 0):
        raise OSError("safe nonblocking package reads are unavailable")
    capture = _PluginCapture()
    capture._visit(descriptor, "", 0, exclude_git=exclude_root_git)
    _recheck_entries(descriptor, capture.entries)
    if directory_modes is not None:
        directory_modes.update((path, stat.S_IMODE(capture.entries[path][2])) for path in capture.directories)
    records = tuple(sorted(capture.records, key=attrgetter("path")))
    return records, capture.payloads, tuple(sorted(capture.directories))


def distinct_plugin_roots(current: Path, prior: Path) -> bool:
    """Compare both open directory identities without following symbolic links."""
    if not isinstance(current, Path) or not isinstance(prior, Path):
        return False
    try:
        with ExitStack() as handles:
            current_fd = _open_directory_tree(current)
            handles.callback(os.close, current_fd)
            prior_fd = _open_directory_tree(prior)
            handles.callback(os.close, prior_fd)
            return not os.path.samestat(os.fstat(current_fd), os.fstat(prior_fd))
    except (OSError, ValueError):
        return False


def capture_plugin_source(root: Path) -> tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]:
    """Capture all resources using no-follow descriptors and bounded reads."""
    descriptor = _open_directory_tree(root)
    try:
        return _capture_plugin_descriptor(descriptor)
    finally:
        os.close(descriptor)
