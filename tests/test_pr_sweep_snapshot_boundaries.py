"""Race, resource, and object-store boundaries for private Git status snapshots."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict, Unpack

import pytest

from skills_sdk.validation import _pr_sweep_git, _pr_sweep_snapshot
from skills_sdk.validation import pr_sweep as pr_sweep_validation

_FIXTURE_COMMIT = (
    "-c",
    "user.name=Fixture",
    "-c",
    "user.email=fixture@example.test",
    "-c",
    "commit.gpgsign=false",
    "commit",
)


def _fixture_git_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=_fixture_git_environment())


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    (repo / ".gitignore").write_text("", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, *_FIXTURE_COMMIT, "-m", "initial")
    return repo


def _assert_inspection_blocked(repo: Path) -> None:
    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "git_status_unavailable"


@pytest.mark.parametrize("before", ["dirty.txt\n", ""], ids=["removed-during-copy", "added-during-copy"])
def test_snapshot_blocks_ignored_inventory_changed_only_during_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    repo = _repo(tmp_path)
    (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    ignore = repo / ".gitignore"
    ignore.write_text(before, encoding="utf-8")
    during = "" if before else "dirty.txt\n"
    monkeypatch.setattr(_pr_sweep_snapshot, "copy_snapshot_tree", _copy_with_changed_ignore(ignore, before, during))
    _assert_inspection_blocked(repo)


class _CopyOptions(TypedDict, total=False):
    should_skip: _pr_sweep_snapshot.SnapshotSkip | None


def _copy_with_changed_ignore(ignore: Path, before: str, during: str) -> Callable[..., None]:
    copy_tree = _pr_sweep_snapshot.copy_snapshot_tree

    def copy(src: Path, dst: Path, budget: _pr_sweep_snapshot.SnapshotBudget, **kwargs: Unpack[_CopyOptions]) -> None:
        if src != ignore.parent:
            copy_tree(src, dst, budget, **kwargs)
            return
        ignore.write_text(during, encoding="utf-8")
        try:
            copy_tree(src, dst, budget, **kwargs)
        finally:
            ignore.write_text(before, encoding="utf-8")

    return copy


@pytest.mark.parametrize("entry_kind", ["file", "directory", "symlink"])
def test_snapshot_object_budget_counts_empty_entries(tmp_path: Path, entry_kind: str) -> None:
    source = tmp_path / "source"
    source.mkdir()
    for index in range(3):
        _make_empty_entry(source / f"entry-{index}", entry_kind)
    destination = tmp_path / "destination"
    budget = _snapshot_budget(entries=2)
    with pytest.raises(OSError, match="object budget"):
        _pr_sweep_snapshot.copy_snapshot_tree(source, destination, budget)
    assert len(list(destination.iterdir())) == 1


def _make_empty_entry(path: Path, kind: str) -> None:
    if kind == "file":
        path.touch()
    elif kind == "directory":
        path.mkdir()
    else:
        path.symlink_to("missing")


def test_snapshot_object_budget_rejects_excessive_depth(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "first" / "second").mkdir(parents=True)
    destination = tmp_path / "destination"
    with pytest.raises(OSError, match="object budget"):
        _pr_sweep_snapshot.copy_snapshot_tree(source, destination, _snapshot_budget(depth=1))
    assert (destination / "first").is_dir()
    assert not (destination / "first" / "second").exists()


def _snapshot_budget(
    *, entries: int = _pr_sweep_snapshot._MAX_SNAPSHOT_ENTRIES, depth: int = _pr_sweep_snapshot._MAX_SNAPSHOT_DEPTH
) -> _pr_sweep_snapshot.SnapshotBudget:
    return _pr_sweep_snapshot.SnapshotBudget(_pr_sweep_snapshot._MAX_SNAPSHOT_BYTES, entries, depth)


@pytest.mark.parametrize("limit", ["bytes", "records"])
def test_git_output_budget_blocks_unbounded_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    repo = _repo(tmp_path)
    if limit == "bytes":
        monkeypatch.setattr(_pr_sweep_git, "_MAX_GIT_OUTPUT_BYTES", 1)
    else:
        (repo / "second.txt").touch()
        _git(repo, "add", "second.txt")
        monkeypatch.setattr(_pr_sweep_git, "_MAX_GIT_OUTPUT_RECORDS", 1)

    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)

    assert result.status == "blocked"
    assert result.findings[0].code == "git_status_unavailable"


def test_snapshot_matches_source_status_for_untracked_fifo(tmp_path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO support is unavailable on this host")
    repo = _repo(tmp_path)
    os.mkfifo(repo / "untracked-fifo")
    assert _read_source_status(repo) == ""
    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "pass"


def _read_source_status(repo: Path) -> str:
    return subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=repo,
        env=_fixture_git_environment(),
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_snapshot_blocks_system_attributes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    attributes = tmp_path / "system-attributes"
    attributes.write_text("* text\n", encoding="utf-8")
    monkeypatch.setattr(_pr_sweep_git, "_run_git", _git_with_system_attributes(attributes))
    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "ambient_git_config"


def _git_with_system_attributes(attributes: Path) -> Callable[..., subprocess.CompletedProcess[str]]:
    original_run_git = _pr_sweep_git._run_git

    def system_attributes_path(
        root: Path, *args: str, input_text: str | None = None, force_worktree: bool = False
    ) -> subprocess.CompletedProcess[str]:
        if args == ("var", "GIT_ATTR_SYSTEM"):
            return subprocess.CompletedProcess(args, 0, str(attributes) + "\n", "")
        return original_run_git(root, *args, input_text=input_text, force_worktree=force_worktree)

    return system_attributes_path


def test_snapshot_blocks_external_object_alternates(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    external = tmp_path / "external-objects"
    external.mkdir()
    (repo / ".git" / "objects" / "info" / "alternates").write_text(str(external) + "\n", encoding="utf-8")
    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "git_status_unavailable"


def test_snapshot_blocks_symlinked_object_alternates_before_open(tmp_path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO support is unavailable on this host")
    repo = _repo(tmp_path)
    external = tmp_path / "alternate-fifo"
    os.mkfifo(external)
    (repo / ".git" / "objects" / "info" / "alternates").symlink_to(external)
    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "git_status_unavailable"


def test_snapshot_inspects_contained_metadata_symlink_targets(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    objects = repo / ".git" / "objects"
    contained = repo / ".git" / "private-objects"
    objects.rename(contained)
    objects.symlink_to("private-objects", target_is_directory=True)
    external = tmp_path / "external-object"
    external.write_text("outside\n", encoding="utf-8")
    (contained / "unreferenced-object").symlink_to(external)
    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "git_status_unavailable"


def test_snapshot_accepts_contained_metadata_symlink_targets(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    objects = repo / ".git" / "objects"
    contained = repo / ".git" / "private-objects"
    objects.rename(contained)
    objects.symlink_to("private-objects", target_is_directory=True)
    (contained / "unreferenced-object").symlink_to("../HEAD")
    result = pr_sweep_validation.validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "pass"
