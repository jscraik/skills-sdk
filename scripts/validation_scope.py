"""Select documentation proof only for exact, ordinary tracked prose changes."""

from __future__ import annotations

import argparse
import os
import stat
import subprocess
from pathlib import Path

_ROOT_PROSE = {"README.md", "ARCHITECTURE.md", "UBIQUITOUS.md", "CHANGELOG.md", "SUPPORT.md"}
_SUFFIXES = {".md", ".mdx", ".adoc", ".rst"}


def git_environment() -> dict[str, str]:
    """Keep inherited Git selectors and configuration out of checkout queries."""
    return {
        **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
    }


def _git(root: Path, *arguments: str) -> bytes:
    """Run a Git query in the checkout with inherited Git settings removed."""
    return subprocess.run(
        ["git", "-c", "core.fileMode=true", "-c", "diff.autoRefreshIndex=false", *arguments],
        cwd=root,
        env=git_environment(),
        check=True,
        capture_output=True,
    ).stdout


def _paths(output: bytes) -> set[str]:
    """Decode nonempty paths from NUL-delimited Git output into a set."""
    return {path.decode("utf-8") for path in output.split(b"\0") if path}


def _ordinary_prose(root: Path, path: str, revisions: tuple[str, str]) -> bool:
    """Check the prose allowlist and reject unsafe revision, index, or filesystem modes."""
    if not _is_prose_path(path):
        return False
    return _has_prose_modes(root, path, revisions) and _safe_worktree_path(root, path)


def _is_prose_path(path: str) -> bool:
    relative = Path(path)
    if relative.name == "AGENTS.md" or path == "docs/standards.md":
        return False
    return path in _ROOT_PROSE or (relative.parts[0] == "docs" and relative.suffix in _SUFFIXES)


def _has_prose_modes(root: Path, path: str, revisions: tuple[str, str]) -> bool:
    for revision in revisions:
        entry = _git(root, "ls-tree", "-z", revision, "--", path)
        if entry and not entry.startswith(b"100644 blob "):
            return False
    indexed = _git(root, "ls-files", "--stage", "-z", "--", path)
    return all(map(_ordinary_index_entry, indexed.split(b"\0")))


def _ordinary_index_entry(entry: bytes) -> bool:
    return not entry or (entry.startswith(b"100644 ") and entry.partition(b"\t")[0].endswith(b" 0"))


def _safe_worktree_path(root: Path, path: str) -> bool:
    source = root / path
    if _has_symlink(root, source):
        return False
    return not source.exists() or (source.is_file() and not source.stat().st_mode & 0o111)


def _has_symlink(root: Path, source: Path) -> bool:
    return any(parent.is_symlink() for parent in (source, *source.parents) if parent != root)


def _tracked_executable_drift(root: Path) -> bool:
    """Detect any execute bit on tracked non-executable files, including bits Git ignores."""
    for entry in _git(root, "ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        metadata, _, path = entry.partition(b"\t")
        if metadata.split()[0] != b"100644":
            continue
        if _is_executable_file(root / path.decode("utf-8")):
            return True
    return False


def _is_executable_file(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    return stat.S_ISREG(mode) and bool(mode & 0o111)


def validation_scope(root: Path, base: str, head: str) -> str:
    """Fail closed on unknown identity, non-prose bytes, modes and dirty paths."""
    baseline, resolved, accepted = _validated_revisions(root, base, head)
    if not _is_ancestor(root, accepted, resolved):
        return "full"
    if _has_unsafe_index_flags(root) or _tracked_executable_drift(root):
        return "full"
    paths = _changed_paths(root, baseline, resolved)
    return "docs" if _only_prose(root, paths, (baseline, resolved)) else "full"


def _only_prose(root: Path, paths: set[str], revisions: tuple[str, str]) -> bool:
    return bool(paths) and all(_ordinary_prose(root, path, revisions) for path in paths)


def _validated_revisions(root: Path, base: str, head: str) -> tuple[str, str, str]:
    top = _git(root, "rev-parse", "--show-toplevel").decode().strip()
    if Path(top).resolve() != root.resolve():
        raise ValueError("root must identify the checkout top level")
    actual = _git(root, "rev-parse", "HEAD").decode().strip()
    resolved = _resolve_commit(root, head)
    baseline = _resolve_commit(root, base)
    if actual != resolved:
        raise ValueError("head must identify the current checkout")
    accepted = _resolve_commit(root, "refs/remotes/origin/main")
    # An unmerged head cannot be declared as its own accepted base to hide code.
    _git(root, "merge-base", "--is-ancestor", baseline, accepted)
    return baseline, resolved, accepted


def _resolve_commit(root: Path, revision: str) -> str:
    return _git(root, "rev-parse", "--verify", f"{revision}^{{commit}}").decode().strip()


def _is_ancestor(root: Path, earlier: str, later: str) -> bool:
    try:
        _git(root, "merge-base", "--is-ancestor", earlier, later)
    except subprocess.CalledProcessError as error:
        if error.returncode != 1:
            raise
        return False
    return True


def _has_unsafe_index_flags(root: Path) -> bool:
    # Index flags can hide modified tracked files from every diff query.
    indexed = _git(root, "ls-files", "-v", "-z")
    return any(entry and not entry.startswith(b"H ") for entry in indexed.split(b"\0"))


def _changed_paths(root: Path, baseline: str, resolved: str) -> set[str]:
    paths = _paths(_git(root, "diff", "--no-renames", "--name-only", "-z", baseline, resolved, "--"))
    paths |= _paths(_git(root, "diff", "--cached", "--no-renames", "--name-only", "-z", "HEAD", "--"))
    worktree = _git(root, "status", "--porcelain=v1", "--untracked-files=no", "--no-renames", "-z")
    paths |= {entry[3:].decode("utf-8") for entry in worktree.split(b"\0") if entry}
    paths |= _paths(_git(root, "ls-files", "--others", "--exclude-standard", "-z"))
    return paths


def main() -> int:
    """Print the validation scope, exiting with status 2 when identity checks fail."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()
    try:
        print(validation_scope(Path.cwd(), args.base, args.head))
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError, ValueError) as error:
        parser.exit(2, f"validation scope blocked: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
