"""Whole-plugin archive emission, restore and source recapture."""

from __future__ import annotations

from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from test_plugin_build import REVISION, _harden, _plugin, _snapshot

from skills_sdk.core.errors import ContractError
from skills_sdk.models.plugin import PluginCapturedFile
from skills_sdk.models.plugin_build import PluginBuildReceipt
from skills_sdk.packaging import archive_input as archive_service
from skills_sdk.packaging import build_plugin_package, emit_plugin_archive


def test_synthetic_whole_plugin_archive_round_trip(tmp_path: Path) -> None:
    root = _plugin(tmp_path)
    _add_executable_child_resource(root)
    original = _snapshot(root)
    build = _test_private_input_and_build(root)
    hardened = _harden(root, build)
    assert hardened.status == "pass"
    archive_bytes = emit_plugin_archive(root, hardened)
    assert emit_plugin_archive(root, hardened) == archive_bytes
    restored = _restore_fixture_archive(archive_bytes, tmp_path / "restored" / root.name, original)
    assert _snapshot(restored) == original == _snapshot(root)
    rebuilt = build_plugin_package(restored, source_revision=REVISION)
    assert rebuilt == build
    assert _harden(restored, rebuilt).status == "pass"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("bytes", "plugin_archive_source_changed"),
        ("mode", "plugin_archive_source_changed"),
        ("private", "plugin_archive_source_invalid"),
        ("link", "plugin_archive_source_invalid"),
        ("empty", "plugin_archive_directory_unsupported"),
    ],
)
def test_plugin_archive_rejects_drift_and_recovers(tmp_path: Path, change: str, code: str) -> None:
    root = _plugin(tmp_path)
    hardened = _harden(root, build_plugin_package(root, source_revision=REVISION))
    expected = emit_plugin_archive(root, hardened)
    undo = _introduce_archive_drift(root, change)
    with pytest.raises(ContractError, match=code):
        emit_plugin_archive(root, hardened)
    undo()
    assert emit_plugin_archive(root, hardened) == expected


@pytest.mark.parametrize(
    "paths",
    [
        ("assets", "assets/icon.png", "assets/Icon.png"),
        ("assets", "Assets", "assets/a.png", "Assets/b.png"),
        ("assets", "Assets", "assets/icon.png"),
        ("café.txt", "cafe\u0301.txt"),
        ("Straße", "STRASSE"),
    ],
)
def test_plugin_archive_rejects_portable_path_collisions(paths: tuple[str, ...]) -> None:
    # Supply the captured names directly so the test also runs on case-insensitive hosts.
    with pytest.raises(ContractError, match="plugin_archive_path_collision"):
        archive_service._require_distinct_paths(paths)


@pytest.mark.parametrize(
    "path", ["plugin.json.", "plugin.json ", "assets/a?.txt", "assets/a*.txt", "assets/a:b", "dir./a.txt"]
)
def test_plugin_archive_rejects_windows_restore_rewrites(path: str) -> None:
    with pytest.raises(ContractError, match="plugin_archive_path_unsupported"):
        archive_service._require_distinct_paths(("plugin.json", path))


@pytest.mark.parametrize(
    "path",
    [
        "CON",
        "aux.json",
        "assets/NUL.txt",
        "COM1.log",
        "LPT¹.txt",
        "COM²/a.txt",
        "NUL .txt",
        "COM1 .log",
        "AUX .json",
        "CONIN$",
        "assets/CONOUT$.txt",
        "conin$.json",
        "CONOUT$/a.txt",
    ],
)
def test_plugin_archive_rejects_windows_device_names(path: str) -> None:
    with pytest.raises(ContractError, match="plugin_archive_path_unsupported"):
        archive_service._require_distinct_paths((path,))


def test_plugin_archive_emitter_rejects_restore_alias(tmp_path: Path) -> None:
    root = _plugin(tmp_path)
    (root / "plugin.json.").write_text("synthetic alias")
    build = build_plugin_package(root, source_revision=REVISION)
    hardened = _harden(root, build)
    assert hardened.status == "pass"
    with pytest.raises(ContractError, match="plugin_archive_path_unsupported"):
        emit_plugin_archive(root, hardened)


def test_plugin_archive_blocks_source_change_during_emission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _plugin(tmp_path)
    hardened = _harden(root, build_plugin_package(root, source_revision=REVISION))
    _change_source_after_zip(root, monkeypatch)
    with pytest.raises(ContractError, match="plugin_archive_source_changed"):
        emit_plugin_archive(root, hardened)
    blocked = _harden(root, hardened.build)
    assert blocked.status == "blocked"
    with pytest.raises(ContractError, match="plugin_archive_hardening_required"):
        emit_plugin_archive(root, blocked)


def _add_executable_child_resource(root: Path) -> None:
    script = root / "skills/fixture-skill/scripts/example.sh"
    script.parent.mkdir(exist_ok=True)
    script.write_text("#!/bin/sh\nexit 0\n")
    script.chmod(0o755)


def _test_private_input_and_build(root: Path) -> PluginBuildReceipt:
    private = root / ".env"
    private.write_text("SYNTHETIC_ONLY=yes\n")
    assert build_plugin_package(root, source_revision=REVISION).status == "blocked"
    private.unlink()
    build = build_plugin_package(root, source_revision=REVISION)
    assert build.status == "built"
    return build


def _restore_fixture_archive(archive_bytes: bytes, root: Path, original: dict[str, tuple[bytes, int]]) -> Path:
    with ZipFile(BytesIO(archive_bytes)) as archive:
        assert sorted(archive.namelist()) == sorted(original)
        assert "assets/icon.png" in archive.namelist()
        for name in original:
            info = archive.getinfo(name)
            destination = root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(archive.read(info))
            destination.chmod((info.external_attr >> 16) & 0o777)
    return root


def _introduce_archive_drift(root: Path, change: str) -> Callable[[], object]:
    readme = root / "README.md"
    if change == "bytes":
        readme.write_text("changed")
        return lambda: readme.write_text("# Synthetic plugin\n")
    if change == "mode":
        readme.chmod(0o755)
        return lambda: readme.chmod(0o644)
    return _add_unsupported_archive_member(root, change)


def _add_unsupported_archive_member(root: Path, change: str) -> Callable[[], object]:
    if change == "private":
        private = root / ".env"
        private.touch()
        return private.unlink
    if change == "link":
        link = root / "link"
        link.symlink_to(root / "README.md")
        return link.unlink
    empty = root / "empty"
    empty.mkdir()
    return empty.rmdir


def _change_source_after_zip(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_zip = archive_service._zip

    def write_then_change(files: tuple[PluginCapturedFile, ...], payloads: dict[str, bytes]) -> bytes:
        result = write_zip(files, payloads)
        (root / "README.md").chmod(0o755)
        return result

    monkeypatch.setattr(archive_service, "_zip", write_then_change)
