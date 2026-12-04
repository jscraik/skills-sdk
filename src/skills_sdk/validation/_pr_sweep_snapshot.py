"""Bounded descriptor-relative copying for private PR-sweep snapshots."""

from __future__ import annotations

import os
import stat
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from skills_sdk.validation._pr_sweep_git import _resolved_git_path, _run_git

SnapshotSkip = Callable[[Path, int], bool]


@dataclass(slots=True)
class SnapshotBudget:
    """Share byte, entry, and depth limits across every copied snapshot tree."""

    max_bytes: int
    max_entries: int
    max_depth: int
    copied_bytes: int = 0
    entries: int = 0

    def claim_entry(self, depth: int) -> None:
        """Charge one observed source object before creating its destination."""
        self.entries += 1
        if self.entries > self.max_entries or depth > self.max_depth:
            raise OSError("private snapshot exceeds its object budget")

    def claim_bytes(self, size: int) -> None:
        """Charge regular-file payload before writing it to the destination."""
        self.copied_bytes += size
        if self.copied_bytes > self.max_bytes:
            raise OSError("private snapshot exceeds its copy budget")


def _directory_flags() -> int:
    directory = getattr(os, "O_DIRECTORY", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not directory or not nofollow or os.open not in os.supports_dir_fd or os.scandir not in os.supports_fd:
        raise OSError("safe descriptor-relative snapshot traversal is unavailable")
    return os.O_RDONLY | directory | nofollow


def _entry_identity(value: os.stat_result) -> tuple[int, int, int]:
    return value.st_dev, value.st_ino, stat.S_IFMT(value.st_mode)


def _copy_metadata(destination_fd: int, source: os.stat_result) -> None:
    os.fchmod(destination_fd, stat.S_IMODE(source.st_mode))
    os.utime(destination_fd, ns=(source.st_atime_ns, source.st_mtime_ns))


def _write_all(descriptor: int, payload: bytes) -> None:
    remaining = memoryview(payload)
    while remaining:
        written = os.write(descriptor, remaining)
        if written == 0:
            raise OSError("private snapshot write did not progress")
        remaining = remaining[written:]


def _copy_regular_file(source_parent: int, destination_parent: int, name: str, budget: SnapshotBudget) -> None:
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    source_fd = os.open(name, flags, dir_fd=source_parent)
    try:
        before = os.fstat(source_fd)
        if not stat.S_ISREG(before.st_mode):
            raise OSError("snapshot source changed type while copying")
        destination_fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=destination_parent)
        try:
            _copy_file_payload(source_fd, destination_fd, before, budget)
        finally:
            os.close(destination_fd)
    finally:
        os.close(source_fd)


def _copy_file_payload(source_fd: int, destination_fd: int, before: os.stat_result, budget: SnapshotBudget) -> None:
    while chunk := os.read(source_fd, 1024 * 1024):
        budget.claim_bytes(len(chunk))
        _write_all(destination_fd, chunk)
    after = os.fstat(source_fd)
    if _file_snapshot(before) != _file_snapshot(after):
        raise OSError("snapshot source changed while copying")
    _copy_metadata(destination_fd, after)


def _file_snapshot(value: os.stat_result) -> tuple[tuple[int, int, int], int, int, int]:
    return _entry_identity(value), value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _copy_snapshot_entry(
    source_parent: int,
    destination_parent: int,
    relative: Path,
    budget: SnapshotBudget,
    should_skip: SnapshotSkip | None,
) -> None:
    name = relative.name
    source = os.stat(name, dir_fd=source_parent, follow_symlinks=False)
    budget.claim_entry(len(relative.parts))
    if should_skip is not None and should_skip(relative, source.st_mode):
        return
    _copy_snapshot_mode(source_parent, destination_parent, relative, source.st_mode, budget, should_skip)


def _copy_snapshot_mode(
    source: int, destination: int, relative: Path, mode: int, budget: SnapshotBudget, skip: SnapshotSkip | None
) -> None:
    name = relative.name
    if stat.S_ISLNK(mode):
        os.symlink(os.readlink(name, dir_fd=source), name, dir_fd=destination)
        return
    if stat.S_ISREG(mode):
        _copy_regular_file(source, destination, name, budget)
        return
    if not stat.S_ISDIR(mode):
        raise OSError("unsupported snapshot entry type")
    _copy_snapshot_subdirectory(source, destination, relative, budget, skip)


def _copy_snapshot_subdirectory(
    source_parent: int,
    destination_parent: int,
    relative: Path,
    budget: SnapshotBudget,
    should_skip: SnapshotSkip | None,
) -> None:
    flags = _directory_flags()
    source_fd = os.open(relative.name, flags, dir_fd=source_parent)
    try:
        os.mkdir(relative.name, mode=0o700, dir_fd=destination_parent)
        destination_fd = os.open(relative.name, flags, dir_fd=destination_parent)
        _copy_open_directory(source_fd, destination_fd, relative, budget, should_skip)
    finally:
        os.close(source_fd)


def _copy_open_directory(
    source_fd: int, destination_fd: int, relative: Path, budget: SnapshotBudget, should_skip: SnapshotSkip | None
) -> None:
    try:
        _copy_snapshot_directory(source_fd, destination_fd, relative, budget, should_skip)
        _copy_metadata(destination_fd, os.fstat(source_fd))
    finally:
        os.close(destination_fd)


def _copy_snapshot_directory(
    source_fd: int,
    destination_fd: int,
    relative: Path,
    budget: SnapshotBudget,
    should_skip: SnapshotSkip | None,
) -> None:
    with os.scandir(source_fd) as iterator:
        for entry in iterator:
            _copy_snapshot_entry(source_fd, destination_fd, relative / entry.name, budget, should_skip)


def copy_snapshot_tree(
    source: Path, destination: Path, budget: SnapshotBudget, *, should_skip: SnapshotSkip | None = None
) -> None:
    """Copy one tree without following links or materializing unbudgeted objects."""
    flags = _directory_flags()
    source_fd = os.open(source, flags)
    try:
        budget.claim_entry(0)
        destination.mkdir(mode=0o700)
        destination_fd = os.open(destination, flags)
        _copy_open_directory(source_fd, destination_fd, Path(), budget, should_skip)
    finally:
        os.close(source_fd)


_MAX_SNAPSHOT_BYTES = 256 * 1024 * 1024
_MAX_SNAPSHOT_ENTRIES = 100_000
_MAX_SNAPSHOT_DEPTH = 64


def _materialize_git_metadata(repo_root: Path, snapshot_root: Path, private_root: Path, budget: SnapshotBudget) -> None:
    marker = snapshot_root / ".git"
    if marker.is_dir() and not marker.is_symlink():
        return
    git_directory = _resolved_git_path(repo_root, "rev-parse", "--path-format=absolute", "--git-dir")
    common_directory = _resolved_git_path(repo_root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    _remove_metadata_marker(marker)
    copy_snapshot_tree(git_directory, marker, budget)
    if common_directory != git_directory:
        _copy_common_metadata(common_directory, marker, private_root, budget)


def _remove_metadata_marker(marker: Path) -> None:
    if marker.exists() or marker.is_symlink():
        marker.unlink()


def _copy_common_metadata(common_directory: Path, marker: Path, private_root: Path, budget: SnapshotBudget) -> None:
    common_snapshot = private_root / "common-git-dir"
    copy_snapshot_tree(common_directory, common_snapshot, budget)
    copied_commondir = marker / "commondir"
    if copied_commondir.is_symlink():
        copied_commondir.unlink()
    copied_commondir.write_text(os.path.relpath(common_snapshot, marker) + "\n", encoding="utf-8")
    source_modules = common_snapshot / "modules"
    if source_modules.is_dir() and not (marker / "modules").exists():
        copy_snapshot_tree(source_modules, marker / "modules", budget)


def _snapshot_worktree(repo_root: Path, private_root: Path) -> Path:
    repo_root = repo_root.resolve()
    if private_root.resolve().is_relative_to(repo_root.resolve()):
        raise OSError("private inspection directory is inside the supplied worktree")
    paths = _inspect_source_paths(repo_root)
    snapshot = private_root / "worktree"
    budget = SnapshotBudget(_MAX_SNAPSHOT_BYTES, _MAX_SNAPSHOT_ENTRIES, _MAX_SNAPSHOT_DEPTH)
    copy_snapshot_tree(repo_root, snapshot, budget, should_skip=paths._skip)
    _materialize_git_metadata(repo_root, snapshot, private_root, budget)
    _verify_ignored_paths(repo_root, snapshot, paths.ignored)
    return snapshot


@dataclass(frozen=True)
class _SourcePaths:
    root: Path
    ignored: set[str]
    tracked: set[str]

    def _skip(self, relative: Path, mode: int) -> bool:
        path = relative.as_posix()
        if self._ignored(relative, mode, path):
            return True
        if self._must_preserve(relative, mode, path):
            return False
        return not _nested_repo_present(self.root, relative)

    def _ignored(self, relative: Path, mode: int, path: str) -> bool:
        return not stat.S_ISDIR(mode) and relative.name not in {".gitattributes", ".gitignore"} and path in self.ignored

    def _must_preserve(self, relative: Path, mode: int, path: str) -> bool:
        return path in self.tracked or relative.name == ".git" or not _is_transient_entry(mode)


def _is_transient_entry(mode: int) -> bool:
    return stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)


def _nested_repo_present(root: Path, relative: Path) -> bool:
    return any((root / parent / ".git").exists() for parent in relative.parents if parent != Path("."))


def _inspect_source_paths(root: Path) -> _SourcePaths:
    ignored = _inspect_ignored(root)
    tracked = _run_git(root, "ls-files", "--cached", "-z")
    if not _usable_path_list(ignored) or not _usable_path_list(tracked):
        raise OSError("could not enumerate ignored snapshot paths")
    return _SourcePaths(root, _nul_paths(ignored), _nul_paths(tracked))


def _inspect_ignored(root: Path, *, force_worktree: bool = False) -> subprocess.CompletedProcess[str]:
    return _run_git(
        root, "ls-files", "--others", "--ignored", "--exclude-standard", "-z", force_worktree=force_worktree
    )


def _usable_path_list(result: subprocess.CompletedProcess[str]) -> bool:
    return result.returncode == 0 and len(result.stdout) <= 4 * 1024 * 1024


def _nul_paths(result: subprocess.CompletedProcess[str]) -> set[str]:
    return set(filter(None, result.stdout.split("\0")))


def _verify_ignored_paths(root: Path, snapshot: Path, ignored: set[str]) -> None:
    snapshot_ignored = _inspect_ignored(snapshot, force_worktree=True)
    if not _usable_path_list(snapshot_ignored) or not _nul_paths(snapshot_ignored).issubset(ignored):
        raise OSError("ignored paths differ in the private snapshot")
    if ignored:
        _confirm_snapshot_ignores(snapshot, ignored)
    _confirm_source_ignores(root, ignored)


def _confirm_source_ignores(root: Path, ignored: set[str]) -> None:
    current = _inspect_ignored(root)
    if not _usable_path_list(current) or _nul_paths(current) != ignored:
        raise OSError("ignored paths changed during private snapshot creation")


def _confirm_snapshot_ignores(snapshot: Path, ignored: set[str]) -> None:
    checked = _run_git(
        snapshot, "check-ignore", "--stdin", "-z", input_text="\0".join(sorted(ignored)) + "\0", force_worktree=True
    )
    if checked.returncode != 0 or _nul_paths(checked) != ignored:
        raise OSError("ignored paths are not ignored by the private snapshot")
