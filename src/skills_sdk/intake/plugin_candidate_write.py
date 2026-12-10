"""Exclusive descriptor-relative writes for explicitly prepared plugin candidates."""

from __future__ import annotations

import os
import stat
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from skills_sdk.models.plugin import PluginCapturedFile

_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


class _CandidateWriteError(OSError):
    """Keep whether this invocation created a partial output candidate."""

    def __init__(self, candidate_created: bool) -> None:
        """Retain the partial-candidate signal alongside the write failure."""
        super().__init__("safe candidate creation failed")
        self.candidate_created = candidate_created


class _DestinationExistsError(FileExistsError):
    """Distinguish an already-existing target from a partial write failure."""


@dataclass(frozen=True, slots=True)
class _WrappedSkill:
    manifest: bytes
    name: str
    files: tuple[PluginCapturedFile, ...]
    payloads: dict[str, bytes]
    directories: tuple[str, ...]


def _directory_paths(
    skill_name: str, source_directories: tuple[str, ...], files: tuple[PluginCapturedFile, ...]
) -> tuple[str, ...]:
    """Return unique plugin-relative directories in parent-before-child order."""
    paths = {"skills", f"skills/{skill_name}"}
    for item in (*source_directories, *(file.path.rpartition("/")[0] for file in files)):
        if item:
            parts = item.split("/")
            paths.update(f"skills/{skill_name}/" + "/".join(parts[:index]) for index in range(1, len(parts) + 1))
    return tuple(sorted(paths, key=lambda value: (value.count("/"), value)))


def _open_child_directory(parent: int, name: str, *, create: bool) -> int:
    """Open a directory relative to a trusted descriptor without following links."""
    if create:
        os.mkdir(name, 0o700, dir_fd=parent)
    descriptor = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    if create:
        try:
            os.fchmod(descriptor, 0o755)
        except OSError:
            os.close(descriptor)
            raise
    return descriptor


@contextmanager
def _owned_child_parent(root: int, path: str) -> Generator[tuple[int, str]]:
    parent = os.dup(root)
    try:
        parts = path.split("/")
        for component in parts[:-1]:
            child = _open_child_directory(parent, component, create=False)
            os.close(parent)
            parent = child
        yield parent, parts[-1]
    finally:
        os.close(parent)


def _create_directories(root: int, paths: tuple[str, ...]) -> None:
    """Create each candidate directory exclusively through no-follow descriptors."""
    for path in paths:
        with _owned_child_parent(root, path) as (parent, name):
            child = _open_child_directory(parent, name, create=True)
            os.close(child)


def _write_file(root: int, path: str, payload: bytes, mode: int) -> None:
    """Create a candidate file exclusively below the opened root and preserve mode bits."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with _owned_child_parent(root, path) as (parent, name):
        descriptor = os.open(name, flags, 0o600, dir_fd=parent)
        try:
            _write_payload(descriptor, payload, mode)
        finally:
            os.close(descriptor)


def _write_payload(descriptor: int, payload: bytes, mode: int) -> None:
    with os.fdopen(os.dup(descriptor), "wb") as stream:
        stream.write(payload)
        stream.flush()
    os.fchmod(descriptor, stat.S_IMODE(mode) & 0o777)
    os.fsync(descriptor)


def _destination_parent(source_root: Path, destination_root: Path) -> int:
    """Open an existing safe parent and reject a destination nested in its source."""
    parent = _resolved_destination_parent(source_root, destination_root)
    descriptor = _open_existing_directory(parent)
    try:
        _validate_parent_permissions(os.fstat(descriptor))
        _reject_source_ancestor(source_root, descriptor)
        return os.dup(descriptor)
    finally:
        os.close(descriptor)


def _resolved_destination_parent(source_root: Path, destination_root: Path) -> Path:
    if ".." in source_root.parts or ".." in destination_root.parts or not destination_root.name:
        raise ValueError("candidate paths must not contain parent traversal")
    requested_parent = destination_root.parent.absolute()
    try:
        source = source_root.resolve(strict=True)
        parent = requested_parent.resolve(strict=True)
    except RuntimeError as exc:
        raise ValueError("candidate paths must resolve without symlink loops") from exc
    _reject_resolved_containment(source, parent)
    return requested_parent


def _reject_resolved_containment(source: Path, parent: Path) -> None:
    if parent == source or source in parent.parents:
        raise ValueError("candidate destination must be outside the standalone source")


def _validate_parent_permissions(value: os.stat_result) -> None:
    if value.st_uid != os.geteuid() or value.st_mode & 0o022:
        raise ValueError("candidate parent must be caller-owned without group or other write permission")
    if value.st_mode & stat.S_ISGID:
        raise ValueError("candidate parent must not propagate setgid directory modes")


def _open_existing_directory(path: Path) -> int:
    """Open an existing absolute directory without following any component."""
    if not getattr(os, "O_DIRECTORY", 0) or not getattr(os, "O_NOFOLLOW", 0):
        raise OSError("safe candidate writes are unavailable on this host")
    from skills_sdk.validation.skill_package import _open_directory_tree

    return _open_directory_tree(path)


def _directory_identity(descriptor: int) -> tuple[int, int]:
    """Identify the physical directory independently of pathname spelling or aliases."""
    value = os.fstat(descriptor)
    return value.st_dev, value.st_ino


def _reject_source_ancestor(source_root: Path, parent: int) -> None:
    """Reject actual source containment by walking no-follow parent descriptors."""
    source = _open_existing_directory(source_root.absolute())
    try:
        _check_ancestor_identity(parent, _directory_identity(source))
    finally:
        os.close(source)


def _check_ancestor_identity(parent: int, source_identity: tuple[int, int]) -> None:
    ancestor = os.dup(parent)
    try:
        previous: tuple[int, int] | None = None
        while True:
            current = _directory_identity(ancestor)
            if current == source_identity:
                raise ValueError("candidate destination must be physically outside the standalone source")
            if current == previous:
                return
            previous = current
            ancestor = _open_outer_directory(ancestor)
    finally:
        os.close(ancestor)


def _open_outer_directory(ancestor: int) -> int:
    outer = os.open("..", _DIRECTORY_FLAGS, dir_fd=ancestor)
    os.close(ancestor)
    return outer


def _write_candidate(source_root: Path, destination_root: Path, wrapped: _WrappedSkill) -> int:
    """Create below a caller-controlled exclusive-writer parent and retain the opened output."""
    parent = _destination_parent(source_root, destination_root)
    try:
        _mkdir_candidate(parent, destination_root.name)
        return _populate_candidate(parent, destination_root.name, wrapped)
    finally:
        os.close(parent)


def _mkdir_candidate(parent: int, name: str) -> None:
    try:
        os.mkdir(name, 0o700, dir_fd=parent)
    except FileExistsError as exc:
        raise _DestinationExistsError("candidate destination already exists") from exc
    except (OSError, TypeError, ValueError) as exc:
        raise _CandidateWriteError(False) from exc


def _populate_candidate(parent: int, name: str, wrapped: _WrappedSkill) -> int:
    try:
        root = _open_child_directory(parent, name, create=False)
        try:
            _write_wrapped_skill(root, wrapped)
            return os.dup(root)
        finally:
            os.close(root)
    except (OSError, TypeError, ValueError) as exc:
        raise _CandidateWriteError(True) from exc


def _write_wrapped_skill(root: int, wrapped: _WrappedSkill) -> None:
    os.fchmod(root, 0o755)
    _create_directories(root, _directory_paths(wrapped.name, wrapped.directories, wrapped.files))
    _write_file(root, "plugin.json", wrapped.manifest, 0o644)
    for record in wrapped.files:
        path = f"skills/{wrapped.name}/{record.path}"
        _write_file(root, path, wrapped.payloads[record.path], record.permission_mode)
    os.fsync(root)


def _same_created_directory(destination_root: Path, created_directory: int) -> bool:
    """Compare the current no-follow destination with the retained opened output directory."""
    descriptor = _open_existing_directory(destination_root.absolute())
    try:
        return _directory_identity(created_directory) == _directory_identity(descriptor)
    finally:
        os.close(descriptor)
