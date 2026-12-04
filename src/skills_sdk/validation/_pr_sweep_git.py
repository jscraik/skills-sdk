"""Run bounded Git inspection commands and parse their local status records."""

from __future__ import annotations

import os
import selectors
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryFile
from typing import BinaryIO

from skills_sdk.models.pr_sweep import PrSweepDirtyState

_GIT_INSPECTION_CONFIG = (
    "core.checkStat=default",
    "core.fileMode=true",
    "core.fsmonitor=false",
    "core.ignoreStat=false",
    "core.trustCtime=true",
    "core.untrackedCache=false",
)
_MAX_GIT_INPUT_BYTES = 8 * 1024 * 1024
_MAX_GIT_OUTPUT_BYTES = 4 * 1024 * 1024
_MAX_GIT_OUTPUT_RECORDS = 300_000
_GIT_TIMEOUT_SECONDS = 30


def _parse_porcelain(output: str) -> PrSweepDirtyState:
    paths = _DirtyPaths()
    for status, entry_paths in _status_records(output):
        paths._record(status, entry_paths)
    return paths._state()


def _status_records(output: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    records = iter(output.split("\0"))
    for line in records:
        if not line:
            continue
        status, path = line[:2], line[3:]
        linked = _associated_path(status, records)
        yield status, (path,) if linked is None else (path, linked)


def _associated_path(status: str, records: Iterator[str]) -> str | None:
    if "R" in status or "C" in status:
        return next(records, None)
    return None


@dataclass
class _DirtyPaths:
    staged: set[str] = field(default_factory=set)
    unstaged: set[str] = field(default_factory=set)
    untracked: set[str] = field(default_factory=set)

    def _record(self, status: str, paths: tuple[str, ...]) -> None:
        if status == "??":
            self.untracked.update(paths)
            return
        if status[0] != " ":
            self.staged.update(paths)
        if status[1] != " ":
            self.unstaged.add(paths[0])

    def _state(self) -> PrSweepDirtyState:
        return PrSweepDirtyState(
            staged_paths=tuple(sorted(self.staged)),
            unstaged_paths=tuple(sorted(self.unstaged)),
            untracked_paths=tuple(sorted(self.untracked)),
            dirty_paths=tuple(sorted(self.staged | self.unstaged | self.untracked)),
        )


def _git_environment(*, isolated: bool = False) -> dict[str, str]:
    discovery_keys = {"GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM"}
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_") or key in discovery_keys
    }
    environment["LC_ALL"] = "C"
    if isolated:
        environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1")
    return environment


def _run_git(
    repo_root: Path, *args: str, input_text: str | None = None, force_worktree: bool = False
) -> subprocess.CompletedProcess[str]:
    command = _git_command(repo_root, args, force_worktree)
    payload = _git_payload(input_text)
    separator = b"\0" if "-z" in args or "--null" in args else b"\n"
    with TemporaryFile() as input_file:
        input_file.write(payload)
        input_file.seek(0)
        stdin = input_file if input_text is not None else subprocess.DEVNULL
        return _inspect_git(repo_root, command, force_worktree, stdin, separator)


def _git_command(repo_root: Path, args: tuple[str, ...], force_worktree: bool) -> list[str]:
    config_args = [argument for setting in _GIT_INSPECTION_CONFIG for argument in ("-c", setting)]
    worktree = [f"--work-tree={repo_root}"] if force_worktree else []
    return ["git", *config_args, *worktree, "--no-optional-locks", *args]


def _git_payload(input_text: str | None) -> bytes:
    payload = input_text.encode("utf-8") if input_text is not None else b""
    if len(payload) > _MAX_GIT_INPUT_BYTES:
        raise OSError("Git input exceeds its inspection budget")
    return payload


def _inspect_git(
    root: Path, command: list[str], isolated: bool, stdin: BinaryIO | int, separator: bytes
) -> subprocess.CompletedProcess[str]:
    with subprocess.Popen(
        command,
        cwd=root,
        env=_git_environment(isolated=isolated),
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        stdout, stderr = _read_git_output(process, separator)
    return subprocess.CompletedProcess(command, process.returncode, stdout.decode("utf-8"), stderr.decode("utf-8"))


@dataclass
class _GitOutput:
    separator: bytes
    stdout: bytearray = field(default_factory=bytearray)
    stderr: bytearray = field(default_factory=bytearray)
    records: int = 0

    def _add(self, name: str, chunk: bytes) -> None:
        if len(self.stdout) + len(self.stderr) + len(chunk) > _MAX_GIT_OUTPUT_BYTES:
            raise OSError("Git output exceeds its inspection budget")
        if name == "stdout":
            self.stdout.extend(chunk)
            self.records += chunk.count(self.separator)
            self._require_record_budget()
        else:
            self.stderr.extend(chunk)

    def _require_record_budget(self) -> None:
        if self.records > _MAX_GIT_OUTPUT_RECORDS:
            raise OSError("Git output exceeds its record budget")

    def _files(self) -> tuple[bytes, bytes]:
        if self.stdout and not self.stdout.endswith(self.separator):
            self.records += 1
        self._require_record_budget()
        return bytes(self.stdout), bytes(self.stderr)


def _read_git_output(process: subprocess.Popen[bytes], separator: bytes) -> tuple[bytes, bytes]:
    if process.stdout is None or process.stderr is None:
        raise OSError("Git output pipes are unavailable")
    output = _GitOutput(separator)
    deadline = time.monotonic() + _GIT_TIMEOUT_SECONDS
    selector = selectors.DefaultSelector()
    try:
        _inspect_process_output(process, selector, output, deadline)
        return output._files()
    finally:
        selector.close()
        _stop_git_process(process)


def _stop_git_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()
        process.wait()


def _inspect_process_output(
    process: subprocess.Popen[bytes], selector: selectors.BaseSelector, output: _GitOutput, deadline: float
) -> None:
    assert process.stdout is not None and process.stderr is not None
    selector.register(process.stdout, selectors.EVENT_READ, "stdout")
    selector.register(process.stderr, selectors.EVENT_READ, "stderr")
    while selector.get_map():
        for key, _ in _ready_pipes(process, selector, deadline):
            _consume_pipe(selector, output, key)
    process.wait(timeout=max(0, deadline - time.monotonic()))


def _ready_pipes(
    process: subprocess.Popen[bytes], selector: selectors.BaseSelector, deadline: float
) -> list[tuple[selectors.SelectorKey, int]]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(process.args, _GIT_TIMEOUT_SECONDS)
    events = selector.select(remaining)
    if not events:
        raise subprocess.TimeoutExpired(process.args, _GIT_TIMEOUT_SECONDS)
    return events


def _consume_pipe(selector: selectors.BaseSelector, output: _GitOutput, key: selectors.SelectorKey) -> None:
    chunk = os.read(key.fd, 64 * 1024)
    if chunk:
        output._add(key.data, chunk)
    else:
        selector.unregister(key.fileobj)


def _resolved_git_path(repo_root: Path, *args: str, force_worktree: bool = False) -> Path:
    completed = _run_git(repo_root, *args, force_worktree=force_worktree)
    if completed.returncode != 0 or not completed.stdout.strip():
        raise OSError("could not resolve Git metadata")
    return Path(completed.stdout.strip()).resolve()


def _git_metadata_is_private(repo_root: Path, private_root: Path) -> bool:
    private_root = private_root.resolve()
    try:
        roots = _private_metadata_roots(repo_root, private_root)
        _require_private_git_paths(repo_root, private_root)
    except (OSError, ValueError):
        return False
    if not _shared_index_is_private(roots[0], private_root):
        return False
    if any(map(_uses_object_alternates, roots)):
        return False
    return _metadata_walk_is_private(roots, private_root)


def _private_metadata_roots(repo_root: Path, private_root: Path) -> list[Path]:
    roots = []
    for argument in ("--git-dir", "--git-common-dir"):
        metadata = _resolved_git_path(repo_root, "rev-parse", "--path-format=absolute", argument, force_worktree=True)
        metadata.relative_to(private_root)
        roots.append(metadata)
    return roots


def _require_private_git_paths(repo_root: Path, private_root: Path) -> None:
    for name in ("index", "config", "config.worktree", "objects", "info/attributes", "info/exclude"):
        _private_git_path(repo_root, name).relative_to(private_root)


def _private_git_path(repo_root: Path, name: str) -> Path:
    return _resolved_git_path(repo_root, "rev-parse", "--path-format=absolute", "--git-path", name, force_worktree=True)


def _shared_index_is_private(metadata: Path, private_root: Path) -> bool:
    for path in metadata.glob("sharedindex.*"):
        try:
            path.resolve().relative_to(private_root)
        except (OSError, RuntimeError, ValueError):
            return False
    return True


def _uses_object_alternates(metadata: Path) -> bool:
    alternates = metadata / "objects" / "info" / "alternates"
    return alternates.exists() or alternates.is_symlink()


def _raise_walk_error(error: OSError) -> None:
    raise error


def _metadata_walk_is_private(roots: list[Path], private_root: Path) -> bool:
    inspected: set[Path] = set()
    try:
        for root in roots:
            if not _metadata_tree_is_private(root, private_root, inspected):
                return False
    except (OSError, RuntimeError):
        return False
    return True


def _metadata_tree_is_private(root: Path, private_root: Path, inspected: set[Path]) -> bool:
    for directory, names, files in os.walk(root, followlinks=True, onerror=_raise_walk_error):
        directory_path = Path(directory)
        resolved = directory_path.resolve()
        if not resolved.is_relative_to(private_root):
            return False
        if resolved in inspected:
            names.clear()
            continue
        inspected.add(resolved)
        if not _metadata_entries_are_private(directory_path, names + files, private_root):
            return False
    return True


def _metadata_entries_are_private(directory: Path, names: list[str], private_root: Path) -> bool:
    for name in names:
        entry = directory / name
        if entry.is_symlink() and not entry.resolve().is_relative_to(private_root):
            return False
    return True


def _git_config_has_includes(repo_root: Path) -> bool | None:
    sources = _local_config_sources(repo_root)
    for source in sources:
        completed = _run_git(repo_root, "config", *source, "--no-includes", "--null", "--list", force_worktree=True)
        if completed.returncode != 0:
            return None
        if _local_config_references_outside(completed.stdout):
            return True
    return False


def _local_config_sources(repo_root: Path) -> list[tuple[str, ...]]:
    worktree = _private_git_path(repo_root, "config.worktree")
    sources: list[tuple[str, ...]] = [("--local",)]
    if worktree.exists():
        sources.append(("--file", str(worktree)))
    return sources


def _local_config_references_outside(output: str) -> bool:
    keys = (entry.partition("\n")[0].casefold() for entry in output.split("\0") if entry)
    return any(map(_local_reference_key, keys))


def _local_reference_key(key: str) -> bool:
    return key in {"core.attributesfile", "core.excludesfile"} or _is_include_key(key)


def _is_include_key(key: str) -> bool:
    return key == "include.path" or (key.startswith("includeif.") and key.endswith(".path"))


_STATUS_CONFIG_KEYS = frozenset(
    {
        "core.autocrlf",
        "core.eol",
        "core.safecrlf",
        "core.excludesfile",
        "core.attributesfile",
        "core.symlinks",
        "core.filemode",
        "core.ignorecase",
    }
)


def _ambient_status_config_is_supported(repo_root: Path) -> bool:
    xdg_root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if any((xdg_root / "git" / name).exists() for name in ("ignore", "attributes")):
        return False
    if not _system_attributes_are_absent(repo_root):
        return False
    return _check_ambient_config(repo_root, xdg_root)


def _system_attributes_are_absent(repo_root: Path) -> bool:
    result = _run_git(repo_root, "var", "GIT_ATTR_SYSTEM")
    path = result.stdout.strip()
    return result.returncode == 0 and bool(path) and not Path(path).exists()


def _check_ambient_config(repo_root: Path, xdg_root: Path) -> bool:
    sources = (
        ("--file", str(Path.home() / ".gitconfig")),
        ("--file", str(xdg_root / "git" / "config")),
        ("--system",),
    )
    return all(_ambient_scope_supported(repo_root, scope) for scope in sources)


def _ambient_scope_supported(repo_root: Path, scope: tuple[str, ...]) -> bool:
    if scope[0] == "--file" and not Path(scope[1]).exists():
        return True
    configured = _run_git(repo_root, "config", *scope, "--name-only", "--list")
    if configured.returncode != 0 and "No such file or directory" in configured.stderr:
        return True
    return _ambient_keys_supported(configured)


def _ambient_keys_supported(configured: subprocess.CompletedProcess[str]) -> bool:
    if configured.returncode not in {0, 1}:
        return False
    keys = set(map(str.casefold, configured.stdout.splitlines()))
    return not (keys & _STATUS_CONFIG_KEYS or any(map(_is_include_key, keys)))
