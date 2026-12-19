"""Verify entrypoint publication, recovery, and supporting document boundaries."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, Unpack

import pytest
from test_entrypoint_maintenance import _backup_files, _fixture, _maintenance_arguments
from test_entrypoint_maintenance import isolated_lock_root as isolated_lock_root

from skills_sdk.cli.main import main

if TYPE_CHECKING:
    from skills_sdk.host import entrypoint


def test_publication_failure_preserves_current_and_recoverable_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a publication failure preserves current bytes and the backup."""
    from skills_sdk.host import entrypoint

    _source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()
    monkeypatch.setattr(entrypoint, "_exchange", _refuse_exchange)
    assert main([*args, "--apply"]) == 2
    assert target.read_bytes() == before
    snapshots = [path for path in _backup_files(backup) if path.suffix == ".bak"]
    assert [path.read_bytes() for path in snapshots] == [before]
    assert sorted(path.name for path in target.parent.iterdir()) == ["SKILL.md"]


def _refuse_exchange(*_args: object, **_kwargs: object) -> None:
    raise OSError("injected publication failure")


def test_writer_racing_publication_is_preserved_in_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a racing writer's bytes remain recoverable in the backup."""
    from skills_sdk.host import entrypoint

    _source, target, backup, args = _fixture(tmp_path)
    exchange = entrypoint._exchange

    def racing_exchange(parent: int, left: str, right: str) -> None:
        """Inject a target write immediately before publication."""
        target.write_text("Concurrent writer bytes\n")
        exchange(parent, left, right)

    monkeypatch.setattr(entrypoint, "_exchange", racing_exchange)
    assert main([*args, "--apply"]) == 2
    assert len(_backup_files(backup)) >= 1


def test_existing_recovery_file_is_not_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import entrypoint

    _source, target, backup, args = _fixture(tmp_path)
    operation = "a" * 32
    target_key = hashlib.sha256(os.fsencode(target)).hexdigest()[:16]
    recovery = backup / f"entrypoint-{target_key}-{operation}.recovery"
    recovery.write_text("other actor\n")
    monkeypatch.setattr(entrypoint.uuid, "uuid4", lambda: type("Operation", (), {"hex": operation})())
    assert main([*args, "--apply", "--json"]) == 2
    assert recovery.read_text() == "other actor\n"
    recovered_paths = [path for path in target.parent.iterdir() if path.name.startswith(".skills-sdk-stage-")]
    assert len(recovered_paths) == 1


def test_replaced_recovery_reports_retained_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify a replaced backup link does not hide the retained displaced stage."""
    _source, target, backup, args = _fixture(tmp_path)
    _replace_linked_file(backup, ".racing-recovery", "Foreign recovery\n", monkeypatch, replace_source=False)
    result = _blocked_repair_result(args, capsys)
    assert result["status"] == "indeterminate"
    assert result["recovery_name"].startswith(".skills-sdk-stage-")
    assert (target.parent / result["recovery_name"]).exists()


class _LinkKeywords(TypedDict, total=False):
    src_dir_fd: int | None
    dst_dir_fd: int | None
    follow_symlinks: bool


def _replace_linked_file(
    root: Path, name: str, text: str, monkeypatch: pytest.MonkeyPatch, *, replace_source: bool
) -> None:
    link = os.link

    def racing_link(source: str, destination: str, **keywords: Unpack[_LinkKeywords]) -> None:
        link(source, destination, **keywords)
        replacement = root / name
        replacement.write_text(text)
        replacement.replace(root / (source if replace_source else destination))

    monkeypatch.setattr(os, "link", racing_link)


def _blocked_repair_result(args: list[str], capsys: pytest.CaptureFixture[str]) -> dict:
    assert main([*args, "--apply", "--json"]) == 2
    return json.loads(capsys.readouterr().out)


def test_replacement_of_displaced_stage_is_not_unlinked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify a writer replacing the displaced stage retains its bytes."""
    _source, target, _backup, args = _fixture(tmp_path)
    _replace_linked_file(target.parent, ".racing-writer", "Concurrent replacement\n", monkeypatch, replace_source=True)
    result = _blocked_repair_result(args, capsys)
    assert result["status"] == "indeterminate"
    stages = [path for path in target.parent.iterdir() if path.name.startswith(".skills-sdk-stage-")]
    assert [path.read_text() for path in stages] == ["Concurrent replacement\n"]


def test_prepublication_race_reports_retained_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify a pre-publication race reports its retained snapshot."""
    _source, target, backup, args = _fixture(tmp_path)
    _write_after_snapshot(target, monkeypatch)
    result = _blocked_repair_result(args, capsys)
    assert result["status"] == "blocked"
    assert result["backup_name"] is not None
    assert (backup / result["backup_name"]).exists()


def _write_after_snapshot(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import entrypoint

    write_snapshot = entrypoint._write_snapshot

    def racing_snapshot(parent: int, name: str, captured: entrypoint.CapturedFile) -> None:
        write_snapshot(parent, name, captured)
        target.write_text("Concurrent replacement\n")

    monkeypatch.setattr(entrypoint, "_write_snapshot", racing_snapshot)


def test_replaced_parent_is_not_reported_as_completed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify replacing the target parent prevents a completed result."""
    _source, target, backup, args = _fixture(tmp_path)
    _rename_target_parent_before_exchange(target, monkeypatch)
    assert main([*args, "--apply"]) == 2
    assert target.read_text() == "Replacement directory writer\n"
    assert len(_backup_files(backup)) >= 1


def _rename_target_parent_before_exchange(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import entrypoint

    exchange = entrypoint._exchange
    moved = target.parent.with_name("moved-example")

    def racing_exchange(parent: int, left: str, right: str) -> None:
        target.parent.rename(moved)
        target.parent.mkdir()
        target.write_text("Replacement directory writer\n")
        exchange(parent, left, right)

    monkeypatch.setattr(entrypoint, "_exchange", racing_exchange)


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o750])
def test_repair_preserves_target_permissions(tmp_path: Path, mode: int) -> None:
    """Verify repair and backup retain the target permission bits."""
    _source, target, backup, args = _fixture(tmp_path)
    target.chmod(mode)
    before = target.read_bytes()
    assert main([*args, "--apply"]) == 0
    assert stat.S_IMODE(target.stat().st_mode) == mode
    backups = _backup_files(backup)
    assert len(backups) == 2
    assert all(path.read_bytes() == before for path in backups)
    assert all(stat.S_IMODE(path.stat().st_mode) == mode for path in backups)


def test_backup_sync_failure_prevents_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify an unsynced backup prevents replacement publication."""
    _source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()
    _refuse_directory_sync(backup, "injected backup durability failure", monkeypatch, require_directory=False)
    result = _blocked_repair_result(args, capsys)
    assert result["backup_name"] is not None
    assert target.read_bytes() == before
    assert [path.read_bytes() for path in _backup_files(backup)] == [before]
    assert sorted(path.name for path in target.parent.iterdir()) == ["SKILL.md"]


def _refuse_directory_sync(
    path: Path, message: str, monkeypatch: pytest.MonkeyPatch, *, require_directory: bool
) -> None:
    identity = path.stat().st_dev, path.stat().st_ino
    fsync = os.fsync

    def refused(descriptor: int) -> None:
        observed = os.fstat(descriptor)
        matches = (observed.st_dev, observed.st_ino) == identity
        if matches and (not require_directory or stat.S_ISDIR(observed.st_mode)):
            raise OSError(message)
        fsync(descriptor)

    monkeypatch.setattr(os, "fsync", refused)


def test_post_exchange_sync_failure_is_indeterminate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify post-publication durability failure retains both recovery copies."""
    source, target, backup, args = _fixture(tmp_path)
    _refuse_directory_sync(
        target.parent, "injected publication durability failure", monkeypatch, require_directory=True
    )
    assert main([*args, "--apply", "--json"]) == 2
    assert target.read_bytes() == source.read_bytes()
    assert len(_backup_files(backup)) >= 1
    assert len([path for path in target.parent.iterdir() if path.name.startswith(".skills-sdk-stage-")]) == 1


def test_recursive_frontmatter_is_a_typed_blocker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import entrypoint

    _source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()

    def recursive_frontmatter(_text: str) -> object:
        raise RecursionError("injected recursive YAML")

    monkeypatch.setattr(entrypoint, "read_frontmatter", recursive_frontmatter)
    assert main([*args, "--apply", "--json"]) == 2
    assert target.read_bytes() == before
    assert _backup_files(backup) == []


def test_staged_entrypoint_bytes_are_the_validated_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify an alternate validation capture cannot admit malformed staged bytes."""
    source, target, backup, args = _fixture(tmp_path)
    _inject_alternating_source_capture(source, monkeypatch)
    args[args.index("--expected-source") + 1] = hashlib.sha256(source.read_bytes()).hexdigest()
    assert main([*args, "--apply", "--json"]) == 2
    assert target.read_text().startswith("---\nname: example\ndescription: Broken")
    assert not _backup_files(backup)


def _capture_entrypoint(source: Path) -> entrypoint.CapturedFile:
    from skills_sdk.host import entrypoint

    parent = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return entrypoint._capture(parent, source.name)
    finally:
        os.close(parent)


def _inject_alternating_source_capture(source: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import entrypoint

    valid = _capture_entrypoint(source)
    malformed = b"---\nname: example\ndescription: Invalid: YAML\n---\n"
    source.write_bytes(malformed)
    monkeypatch.setattr(entrypoint, "_capture", _alternating_capture(source.name, malformed, valid))


def _alternating_capture(
    expected_name: str, malformed: bytes, valid: entrypoint.CapturedFile
) -> Callable[[int, str], entrypoint.CapturedFile]:
    from skills_sdk.host import entrypoint

    capture = entrypoint._capture
    matching_reads = count(1)

    def alternating_capture(parent: int, name: str) -> entrypoint.CapturedFile:
        observed = capture(parent, name)
        if name == expected_name and observed.data == malformed and next(matching_reads) % 2 == 0:
            return valid
        return observed

    return alternating_capture


@pytest.mark.parametrize(
    "filename, selected, expected", [("guide.md", True, 0), ("guide.md", False, 2), ("run.py", True, 2)]
)
def test_supporting_document_is_explicit_and_bounded(
    tmp_path: Path, filename: str, selected: bool, expected: int
) -> None:
    """Verify supporting-document maintenance is explicit and Markdown-only."""
    source, target, backup, _args = _fixture(tmp_path)
    _write_valid_runtime_metadata(target)
    original_entrypoint = target.read_bytes()
    maintained, document = _supporting_document_pair(source, target, filename)
    args = _maintenance_arguments(maintained, document, backup)
    assert main([*args, "--apply", *(["--supporting-document"] if selected else [])]) == expected
    assert target.read_bytes() == original_entrypoint
    assert document.read_text() == ("Maintained document\n" if expected == 0 else "Original document\n")
    assert len(_backup_files(backup)) == (2 if expected == 0 else 0)


def test_supporting_document_requires_runtime_entrypoint(tmp_path: Path) -> None:
    source, target, backup, _args = _fixture(tmp_path)
    maintained, document = _supporting_document_pair(source, target, "guide.md")
    target.unlink()
    args = _maintenance_arguments(maintained, document, backup)
    assert main([*args, "--apply", "--supporting-document", "--json"]) == 2


def _supporting_document_pair(source: Path, target: Path, name: str) -> tuple[Path, Path]:
    maintained, document = source.with_name(name), target.with_name(name)
    maintained.write_text("Maintained document\n")
    document.write_text("Original document\n")
    return maintained, document


def _write_valid_runtime_metadata(target: Path) -> None:
    target.write_text("---\nname: example\ndescription: Runtime metadata.\n---\n\n# Example\n")


@pytest.mark.parametrize("tree", ["source", "runtime"])
def test_backup_root_inside_package_tree_is_blocked(tmp_path: Path, tree: str) -> None:
    source, target, _backup, args = _fixture(tmp_path)
    nested = (source.parent if tree == "source" else target.parent) / "backups"
    nested.mkdir(mode=0o700)
    args[args.index("--backup-root") + 1] = str(nested)
    assert main([*args, "--json"]) == 2
    assert main([*args, "--apply", "--json"]) == 2


@pytest.mark.parametrize("fault", ["executable", "non_utf8", "nul"])
def test_supporting_document_rejects_unsafe_content(tmp_path: Path, fault: str) -> None:
    source, target, backup, _args = _fixture(tmp_path)
    _write_valid_runtime_metadata(target)
    maintained, document = _supporting_document_pair(source, target, "guide.md")
    _make_unsafe_document(maintained, fault)
    args = _maintenance_arguments(maintained, document, backup)
    assert main([*args, "--apply", "--supporting-document", "--json"]) == 2
    assert document.read_text() == "Original document\n"
    assert not _backup_files(backup)


def _make_unsafe_document(document: Path, fault: str) -> None:
    if fault == "executable":
        document.chmod(0o755)
    elif fault == "non_utf8":
        document.write_bytes(b"\xff\xfe")
    else:
        document.write_bytes(b"text\x00payload")


def test_special_permission_bits_are_not_republished(tmp_path: Path) -> None:
    _source, target, backup, args = _fixture(tmp_path)
    target.chmod(0o4755)
    before = target.read_bytes()
    assert main([*args, "--apply"]) == 0
    assert stat.S_IMODE(target.stat().st_mode) == 0o755
    snapshots = [path for path in _backup_files(backup) if path.suffix == ".bak"]
    assert len(snapshots) == 1
    assert snapshots[0].read_bytes() == before
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o755 for path in snapshots)


def test_backup_is_an_independent_snapshot(tmp_path: Path) -> None:
    _source, target, backup, args = _fixture(tmp_path)
    alias = target.with_name("alias.md")
    os.link(target, alias)
    before = target.read_bytes()
    assert main([*args, "--apply"]) == 0
    alias.write_text("Alias mutation\n")
    snapshots = [path for path in _backup_files(backup) if path.suffix == ".bak"]
    assert [path.read_bytes() for path in snapshots] == [before]
