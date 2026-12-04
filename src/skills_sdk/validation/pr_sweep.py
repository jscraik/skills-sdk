"""Portable read-only checks for recurring PR findings and dirty closeout."""

from __future__ import annotations

import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.pr_sweep import PrSweepDirtyState, PrSweepFinding, PrSweepValidationResult
from skills_sdk.validation._pr_sweep_git import (
    _ambient_status_config_is_supported,
    _git_config_has_includes,
    _git_metadata_is_private,
    _parse_porcelain,
    _resolved_git_path,
    _run_git,
)
from skills_sdk.validation._pr_sweep_git import (
    _git_environment as _git_environment,
)
from skills_sdk.validation._pr_sweep_ledger import (
    _failure,
    _ledger_paths,
    _read_ledger,
)
from skills_sdk.validation._pr_sweep_ledger import (
    validate_recurring_findings as validate_recurring_findings,
)
from skills_sdk.validation._pr_sweep_snapshot import _snapshot_worktree as _snapshot_worktree

type _Preflight = tuple[str | None, str | None]
_ACCEPTED: _Preflight = (None, None)


def _git_status_preflight(repo_root: Path, *, private_root: Path | None = None, depth: int = 0) -> _Preflight:
    """Reject index and attribute settings that undermine read-only inspection."""
    if depth > 8:
        return _inspection_issue("submodule nesting exceeds safe inspection depth")
    private_issue = _inspect_private_metadata(repo_root, private_root)
    if private_issue != _ACCEPTED:
        return private_issue
    filesystem_issue = _inspect_filesystem_settings(repo_root, isolated=private_root is not None)
    if filesystem_issue != _ACCEPTED:
        return filesystem_issue
    return _inspect_index(repo_root, private_root, depth)


def _inspection_issue(message: str) -> _Preflight:
    return "git_status_unavailable", message


def _inspect_private_metadata(repo_root: Path, private_root: Path | None) -> _Preflight:
    if private_root is None:
        return _ACCEPTED
    if not _git_metadata_is_private(repo_root, private_root):
        return _inspection_issue("Git metadata escapes the private snapshot")
    if _git_config_has_includes(repo_root) is not False:
        return "git_config_include", "Git configuration references paths outside the private snapshot"
    return _ACCEPTED


def _inspect_filesystem_settings(repo_root: Path, *, isolated: bool) -> _Preflight:
    for key in ("core.fileMode", "core.symlinks"):
        configured = _run_git(repo_root, "config", "--local", "--bool", "--get", key, force_worktree=isolated)
        if configured.returncode not in {0, 1}:
            return _inspection_issue("could not inspect local Git filesystem settings")
        if configured.stdout.strip() == "false":
            return "git_filesystem_mode_unsupported", "Git filesystem settings prevent trustworthy content inspection"
    return _ACCEPTED


def _inspect_index(repo_root: Path, private_root: Path | None, depth: int) -> _Preflight:
    tracked = _read_tracked_paths(repo_root, isolated=private_root is not None)
    if isinstance(tracked, tuple):
        return tracked
    submodule_issue = _inspect_submodules(repo_root, private_root, depth)
    if submodule_issue != _ACCEPTED:
        return submodule_issue
    return _inspect_git_attributes(repo_root, tracked, isolated=private_root is not None)


def _read_tracked_paths(repo_root: Path, *, isolated: bool) -> list[str] | _Preflight:
    tracked = _run_git(repo_root, "ls-files", "-v", "-z", force_worktree=isolated)
    if tracked.returncode != 0:
        return _inspection_issue("could not inspect tracked Git paths")
    records = list(filter(None, tracked.stdout.split("\0")))
    if not all(map(_tracked_record_valid, records)):
        return _inspection_issue("could not parse tracked Git paths")
    if any(map(_tracked_record_hidden, records)):
        return "index_visibility_flags", "index visibility flags prevent a trustworthy clean result"
    return [record[2:] for record in records]


def _tracked_record_valid(record: str) -> bool:
    return len(record) >= 3 and record[1] == " "


def _tracked_record_hidden(record: str) -> bool:
    return record[0].islower() or record[0] == "S"


def _inspect_submodules(repo_root: Path, private_root: Path | None, depth: int) -> _Preflight:
    staged = _run_git(repo_root, "ls-files", "--stage", "-z", force_worktree=private_root is not None)
    if staged.returncode != 0:
        return _inspection_issue("could not inspect tracked Git modes")
    for record in staged.stdout.split("\0"):
        if record.startswith("160000 "):
            issue = _inspect_tracked_submodule(repo_root, private_root, depth, record)
            if issue != _ACCEPTED:
                return issue
    return _ACCEPTED


def _inspect_tracked_submodule(repo_root: Path, private_root: Path | None, depth: int, record: str) -> _Preflight:
    _, separator, path = record.partition("\t")
    if not separator:
        return _inspection_issue("could not parse tracked Git modes")
    submodule = repo_root / path
    if submodule.is_symlink():
        return _inspection_issue("submodule path is not safe to inspect")
    if not (submodule / ".git").exists():
        return _ACCEPTED
    issue = _inspect_submodule_worktree(submodule)
    if issue != _ACCEPTED:
        return issue
    return _git_status_preflight(submodule, private_root=private_root, depth=depth + 1)


def _inspect_submodule_worktree(submodule: Path) -> _Preflight:
    worktree = _run_git(submodule, "config", "--get", "core.worktree", force_worktree=True)
    if worktree.returncode not in {0, 1}:
        return _inspection_issue("could not inspect submodule worktree configuration")
    if worktree.returncode == 0 and not _worktree_matches_submodule(submodule, worktree.stdout.strip()):
        return "submodule_worktree_escape", "submodule status would inspect outside the private snapshot"
    return _ACCEPTED


def _worktree_matches_submodule(submodule: Path, configured_path: str) -> bool:
    git_directory = _resolved_git_path(
        submodule, "rev-parse", "--path-format=absolute", "--git-dir", force_worktree=True
    )
    return (git_directory / configured_path).resolve() == submodule.resolve()


def _inspect_git_attributes(repo_root: Path, paths: list[str], *, isolated: bool) -> _Preflight:
    if not paths:
        return _ACCEPTED
    attributes = _run_git(
        repo_root, "check-attr", "-z", "--stdin", "filter", input_text="\0".join(paths) + "\0", force_worktree=isolated
    )
    if attributes.returncode != 0:
        return _inspection_issue("could not inspect tracked Git attributes")
    return _filter_attribute_check(attributes.stdout)


def _filter_attribute_check(output: str) -> _Preflight:
    fields = output.split("\0")
    if fields[-1] != "" or (len(fields) - 1) % 3 != 0:
        return _inspection_issue("could not parse tracked Git attributes")
    if not {"unspecified", "unset"}.issuperset(fields[2:-1:3]):
        return "clean_filter_present", "tracked Git filter attributes prevent read-only status inspection"
    return _ACCEPTED


@dataclass(frozen=True)
class _IndexEntry:
    mode: str
    object_id: str
    stage: str
    path: str


def _content_dirty_paths(repo_root: Path) -> set[str]:
    """Compare index blobs independently of cached filesystem metadata."""
    staged = _run_git(repo_root, "ls-files", "--stage", "-z", force_worktree=True)
    if staged.returncode != 0:
        raise OSError("could not inspect index objects")
    dirty, regular = _classify_index_entries(repo_root, staged.stdout)
    if regular:
        dirty.update(_changed_file_contents(repo_root, regular))
    return dirty


def _classify_index_entries(root: Path, staged: str) -> tuple[set[str], list[tuple[str, str]]]:
    dirty: set[str] = set()
    regular: list[tuple[str, str]] = []
    for entry in map(_parse_index_entry, filter(None, staged.split("\0"))):
        if entry.stage == "0":
            _classify_index_entry(root, entry, regular, dirty)
    return dirty, regular


def _parse_index_entry(record: str) -> _IndexEntry:
    metadata, path = record.split("\t", 1)
    mode, object_id, stage = metadata.split()
    return _IndexEntry(mode, object_id, stage, path)


def _classify_index_entry(root: Path, entry: _IndexEntry, regular: list[tuple[str, str]], dirty: set[str]) -> None:
    target = root / entry.path
    if entry.mode == "160000":
        if (target / ".git").exists() and _content_dirty_paths(target):
            dirty.add(entry.path)
        return
    _classify_nonsubmodule(root, target, entry, regular, dirty)


def _classify_nonsubmodule(
    root: Path, target: Path, entry: _IndexEntry, regular: list[tuple[str, str]], dirty: set[str]
) -> None:
    try:
        file_mode = target.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        dirty.add(entry.path)
        return
    if entry.mode == "120000" and stat.S_ISLNK(file_mode):
        _compare_link(root, target, entry, dirty)
    elif _comparable_regular_file(entry, file_mode):
        _queue_regular_file(entry, regular)
    else:
        dirty.add(entry.path)


def _comparable_regular_file(entry: _IndexEntry, file_mode: int) -> bool:
    return entry.mode in {"100644", "100755"} and stat.S_ISREG(file_mode)


def _queue_regular_file(entry: _IndexEntry, regular: list[tuple[str, str]]) -> None:
    if "\n" in entry.path or "\r" in entry.path:
        raise OSError("tracked path cannot be safely batched for content inspection")
    regular.append((entry.path, entry.object_id))


def _compare_link(root: Path, target: Path, entry: _IndexEntry, dirty: set[str]) -> None:
    hashed = _run_git(root, "hash-object", "--stdin", input_text=os.readlink(target), force_worktree=True)
    if hashed.returncode != 0:
        raise OSError("could not hash tracked content")
    if hashed.stdout.strip() != entry.object_id:
        dirty.add(entry.path)


def _changed_file_contents(root: Path, entries: list[tuple[str, str]]) -> set[str]:
    # Preflight excludes executable filters before asking Git for staging conversions.
    staged_ids = _hash_contents(root, entries, raw=False)
    mismatched = _mismatched_hashes(entries, staged_ids)
    if not mismatched:
        return set()
    # Git can retain original CRLF bytes after autocrlf changes.
    raw_ids = _hash_contents(root, mismatched, raw=True)
    return {path for path, _ in _mismatched_hashes(mismatched, raw_ids)}


def _mismatched_hashes(entries: list[tuple[str, str]], identities: list[str]) -> list[tuple[str, str]]:
    return [
        (path, expected) for (path, expected), actual in zip(entries, identities, strict=True) if actual != expected
    ]


def _hash_contents(root: Path, entries: list[tuple[str, str]], *, raw: bool) -> list[str]:
    encoded_paths = _git_path_lines(entries)
    arguments = ("--stdin-paths", "--no-filters") if raw else ("--stdin-paths",)
    result = _run_git(root, "hash-object", *arguments, input_text=encoded_paths, force_worktree=True)
    identities = result.stdout.splitlines()
    if result.returncode != 0 or len(identities) != len(entries):
        suffix = " without conversions" if raw else ""
        raise OSError("could not hash tracked content" + suffix)
    return identities


def _git_path_lines(entries: list[tuple[str, str]]) -> str:
    return "\n".join(_quoted_git_path(path) for path, _ in entries) + "\n"


def _quoted_git_path(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def validate_pr_sweep_dirty_closeout(
    repo_root: Path, *, ledger_path: Path | None = None, require_clean: bool = False
) -> PrSweepValidationResult:
    """Account for dirt observed in a private snapshot of the checkout."""
    observed = _inspect_worktree(repo_root)
    if isinstance(observed, PrSweepValidationResult):
        return observed
    state = _observed_dirty_state(*observed)
    if isinstance(state, PrSweepValidationResult):
        return state
    return _account_for_dirty_paths(state, ledger_path, require_clean)


type _ObservedWorktree = tuple[subprocess.CompletedProcess[str], set[str]]


def _closeout_blocked(code: str, message: str) -> PrSweepValidationResult:
    return _failure("dirty_closeout", "blocked", code, message)


def _inspect_worktree(repo_root: Path) -> _ObservedWorktree | PrSweepValidationResult:
    try:
        if not _is_worktree_root(repo_root):
            return _closeout_blocked("invalid_repo_root", "supplied root is not a worktree top level")
        if not _ambient_status_config_is_supported(repo_root):
            return _closeout_blocked("ambient_git_config", "ambient Git status configuration is unsupported")
        with TemporaryDirectory(prefix="sdk-pr-sweep-") as directory:
            return _inspect_snapshot(repo_root, Path(directory).resolve())
    except (OSError, UnicodeError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        return _closeout_blocked("git_status_unavailable", "could not inspect Git dirty state")


def _is_worktree_root(repo_root: Path) -> bool:
    top_level = _run_git(repo_root, "rev-parse", "--show-toplevel")
    return top_level.returncode == 0 and Path(top_level.stdout.strip()).resolve() == repo_root.resolve()


def _inspect_snapshot(repo_root: Path, private_root: Path) -> _ObservedWorktree | PrSweepValidationResult:
    if private_root.is_relative_to(repo_root.resolve()):
        raise OSError("snapshot must be outside source checkout")
    snapshot = _snapshot_worktree(repo_root, private_root)
    if not _git_metadata_is_private(snapshot, private_root):
        raise OSError("snapshot metadata leaves private directory")
    if _git_config_has_includes(snapshot) is not False:
        return _closeout_blocked("git_config_include", "Git config paths prevent private inspection")
    blocked = _snapshot_preflight_blocker(snapshot, private_root)
    if blocked is not None:
        return blocked
    return _snapshot_status(snapshot), _content_dirty_paths(snapshot)


def _snapshot_preflight_blocker(snapshot: Path, private_root: Path) -> PrSweepValidationResult | None:
    code, message = _git_status_preflight(snapshot, private_root=private_root)
    if code is not None and message is not None:
        return _closeout_blocked(code, message)
    return None


def _snapshot_status(snapshot: Path) -> subprocess.CompletedProcess[str]:
    return _run_git(
        snapshot,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--ignore-submodules=none",
        force_worktree=True,
    )


def _observed_dirty_state(
    completed: subprocess.CompletedProcess[str], content_dirty: set[str]
) -> PrSweepDirtyState | PrSweepValidationResult:
    if completed.returncode != 0:
        return _closeout_blocked("git_status_unavailable", "Git status failed in the supplied repository root")
    try:
        state = _parse_porcelain(completed.stdout)
        return _combined_dirty_state(state, content_dirty)
    except (ValueError, ContractError):
        return _closeout_blocked("git_status_unavailable", "could not verify Git dirty paths")


def _combined_dirty_state(state: PrSweepDirtyState, content_dirty: set[str]) -> PrSweepDirtyState:
    return PrSweepDirtyState(
        staged_paths=state.staged_paths,
        unstaged_paths=tuple(sorted(set(state.unstaged_paths) | content_dirty)),
        untracked_paths=state.untracked_paths,
        dirty_paths=tuple(sorted(set(state.dirty_paths) | content_dirty)),
    )


def _account_for_dirty_paths(
    state: PrSweepDirtyState, ledger_path: Path | None, require_clean: bool
) -> PrSweepValidationResult:
    ledgered, findings = _read_dirty_ledger(ledger_path)
    unledgered = tuple(sorted(set(state.dirty_paths) - ledgered))
    findings.extend(_dirty_state_findings(state, ledger_path, require_clean, unledgered))
    return PrSweepValidationResult(
        kind="dirty_closeout",
        status="fail" if findings else "pass",
        findings=tuple(findings),
        dirty_state=state,
        ledgered_paths=tuple(sorted(ledgered)),
        unledgered_paths=unledgered,
    )


def _read_dirty_ledger(ledger_path: Path | None) -> tuple[set[str], list[PrSweepFinding]]:
    if ledger_path is None:
        return set(), []
    try:
        ledgered = _ledger_paths(_read_ledger(ledger_path))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return set(), [
            PrSweepFinding(code="ledger_unreadable", message="could not read or parse dirty-worktree ledger JSON")
        ]
    return _verified_ledger_paths(ledgered)


def _verified_ledger_paths(ledgered: set[str]) -> tuple[set[str], list[PrSweepFinding]]:
    safe: set[str] = set()
    findings: list[PrSweepFinding] = []
    for path in ledgered:
        try:
            require_portable_relative_path(path)
        except ContractError:
            findings.append(
                PrSweepFinding(code="invalid_ledger_path", message="dirty-worktree ledger contains an unsafe path")
            )
        else:
            safe.add(path)
    return safe, findings


_PRIMARY_DIRTY = ("primary_worktree_dirty", "primary checkout is dirty; branch movement requires a clean checkout")
_LEDGER_REQUIRED = ("dirty_worktree_ledger_required", "dirty checkout requires a ledger for accounting")
_UNLEDGERED_PATHS = ("dirty_worktree_unledgered_paths", "dirty paths are missing from the ledger")


def _dirty_state_findings(
    state: PrSweepDirtyState,
    ledger_path: Path | None,
    require_clean: bool,
    unledgered: tuple[str, ...],
) -> list[PrSweepFinding]:
    if state.dirty_paths:
        reason = _dirty_checkout_reason(require_clean, ledger_path, unledgered)
        if reason is not None:
            code, message = reason
            return [PrSweepFinding(code=code, message=message)]
    return []


def _dirty_checkout_reason(
    require_clean: bool, ledger_path: Path | None, unledgered: tuple[str, ...]
) -> tuple[str, str] | None:
    if require_clean:
        return _PRIMARY_DIRTY
    if ledger_path is None:
        return _LEDGER_REQUIRED
    if unledgered:
        return _UNLEDGERED_PATHS
    return None
