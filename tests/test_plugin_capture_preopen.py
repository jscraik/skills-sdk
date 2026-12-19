"""Pre-open type checks for portable-plugin source capture."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI
from skills_sdk.validation import plugin_capture, skill_package
from skills_sdk.validation.plugin_capture import capture_plugin_source
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.skill_package import validate_skill_package

REVISION = "1" * 40
FILE_TYPES = [stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK, stat.S_IFLNK]
FILE_TYPE_IDS = ["character", "block", "fifo", "socket", "symlink"]


def _fixture(tmp_path: Path) -> Path:
    """Create one minimal valid portable-plugin source tree."""
    root = tmp_path.resolve() / "plugin"
    root.mkdir()
    (root / "plugin.json").write_text(
        json.dumps({"$schema": PLUGIN_SCHEMA_URI, "name": "fixture-plugin"}),
        encoding="utf-8",
    )
    return root


@pytest.mark.parametrize(
    "file_type",
    FILE_TYPES,
    ids=FILE_TYPE_IDS,
)
def test_known_nonregular_type_is_rejected_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file_type: int
) -> None:
    """Reject a known nonregular plugin entry before its reader is called."""
    root = _fixture(tmp_path)
    with monkeypatch.context() as patch:
        opened = _patch_plugin_nonregular(patch, file_type)
        rejected = validate_plugin_package(root, source_revision=REVISION)
        assert rejected.status == "blocked"
        assert rejected.findings[0].code == "plugin_input_invalid"
        assert rejected.findings[0].message == "plugin source requires bounded ordinary files and safe no-follow paths"
        assert opened == []
    recovered = validate_plugin_package(root, source_revision=REVISION)
    assert recovered.status == "pass"
    assert not recovered.execution_authorized and not recovered.release_ready and not recovered.mutation_performed


def _patch_plugin_nonregular(patch: pytest.MonkeyPatch, file_type: int) -> list[str]:
    """Expose a nonregular manifest and trap entry reads."""
    opened: list[str] = []

    def opener_spy(parent: int, name: str) -> tuple[bytes, int]:
        opened.append(name)
        raise AssertionError("known nonregular source reached the file opener")

    _patch_nonregular_stat(patch, plugin_capture.os, "plugin.json", file_type)
    patch.setattr(plugin_capture, "_read_file", opener_spy)
    return opened


def _patch_nonregular_stat(patch: pytest.MonkeyPatch, os_module: ModuleType, entry: str, file_type: int) -> None:
    """Report the selected path as nonregular while delegating other observations."""
    real_stat = os_module.stat

    def synthetic_stat(path: str, *args: object, **kwargs: object) -> object:
        if path == entry:
            return SimpleNamespace(st_mode=file_type | 0o600, st_size=1)
        return real_stat(path, *args, **kwargs)

    patch.setattr(os_module, "stat", synthetic_stat)


@pytest.mark.parametrize("file_type", FILE_TYPES, ids=FILE_TYPE_IDS)
def test_standalone_known_nonregular_type_is_rejected_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file_type: int
) -> None:
    """Reject a known nonregular standalone entry before opening it."""
    root = _standalone_fixture(tmp_path)
    with monkeypatch.context() as patch:
        _patch_nonregular_stat(patch, skill_package.os, "SKILL.md", file_type)
        opened = _patch_standalone_open_trap(patch)
        rejected = validate_skill_package(root, source_revision=REVISION)
        assert rejected.status == "blocked"
        assert "unreadable_package_file" in {item.code for item in rejected.findings}
        assert opened == []
    recovered = validate_skill_package(root, source_revision=REVISION)
    assert recovered.status == "pass"
    assert not recovered.mutation_performed


def _standalone_fixture(tmp_path: Path) -> Path:
    """Create a disposable ordinary standalone skill."""
    root = tmp_path.resolve() / "fixture-skill"
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: fixture-skill\ndescription: Synthetic fixture.\n---\n# Fixture\n", encoding="utf-8"
    )
    return root


def _patch_standalone_open_trap(patch: pytest.MonkeyPatch) -> list[str]:
    opened: list[str] = []
    open_spy = _standalone_open_spy(opened)
    patch.setattr(skill_package.os, "open", open_spy)
    patch.setattr(skill_package.os, "supports_dir_fd", {*skill_package.os.supports_dir_fd, open_spy})
    return opened


type _OpenPath = str | bytes | os.PathLike[str] | os.PathLike[bytes]


def _standalone_open_spy(opened: list[str]) -> Callable[..., int]:
    real_open = skill_package.os.open

    def open_spy(path: _OpenPath, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if isinstance(path, str) and path == "SKILL.md":
            opened.append(path)
            raise AssertionError("known nonregular source reached the file opener")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    return open_spy


@pytest.mark.parametrize("phase", ["first", "later"])
def test_post_open_type_change_remains_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str) -> None:
    """Retain descriptor checks when a plugin entry changes type after stat."""
    root = _fixture(tmp_path)
    observations = _PluginDescriptorProbe(phase)
    with monkeypatch.context() as patch:
        patch.setattr(plugin_capture, "_metadata", observations.metadata)
        patch.setattr(plugin_capture.os, "read", observations.read)
        with pytest.raises(ValueError, match=r"ordinary regular-file|source changed during capture"):
            capture_plugin_source(root)
    assert observations.regular_observations == (1 if phase == "first" else 2)
    assert (observations.read_calls == 0) if phase == "first" else (observations.read_calls > 0)
    recovered = validate_plugin_package(root, source_revision=REVISION)
    assert recovered.status == "pass"


class _PluginDescriptorProbe:
    """Observe reads and report a synthetic prohibited type at the selected phase."""

    def __init__(self, phase: str) -> None:
        self.phase = phase
        self.original_metadata = plugin_capture._metadata
        self.original_read = plugin_capture.os.read
        self.regular_observations = 0
        self.read_calls = 0

    def metadata(self, descriptor: int) -> tuple[int, ...]:
        value = self.original_metadata(descriptor)
        if stat.S_ISREG(value[2]):
            self.regular_observations += 1
            if self.phase == "first" or self.regular_observations > 1:
                return (*value[:2], stat.S_IFIFO | stat.S_IMODE(value[2]), *value[3:])
        return value

    def read(self, descriptor: int, size: int) -> bytes:
        self.read_calls += 1
        return self.original_read(descriptor, size)


def test_standalone_post_open_type_change_remains_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a standalone entry whose opened descriptor changes type."""
    root = _standalone_fixture(tmp_path)
    changed = _StandaloneDescriptorProbe()
    with monkeypatch.context() as patch:
        patch.setattr(skill_package.os, "fstat", changed.fstat)
        rejected = validate_skill_package(root, source_revision=REVISION)
    assert rejected.status == "blocked"
    assert "unreadable_package_file" in {item.code for item in rejected.findings}
    assert changed.regular_observations == 1
    assert validate_skill_package(root, source_revision=REVISION).status == "pass"


class _StandaloneDescriptorProbe:
    """Expose a synthetic FIFO mode only after the standalone file is opened."""

    def __init__(self) -> None:
        self.original_fstat = skill_package.os.fstat
        self.regular_observations = 0

    def fstat(self, descriptor: int) -> os.stat_result:
        value = self.original_fstat(descriptor)
        if stat.S_ISREG(value.st_mode):
            self.regular_observations += 1
            values = list(value)
            values[stat.ST_MODE] = stat.S_IFIFO | stat.S_IMODE(value.st_mode)
            return type(value)(values)
        return value


@pytest.mark.parametrize("field", range(6))
def test_capture_rechecks_file_metadata_after_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: int
) -> None:
    """A later metadata observation must agree with the descriptor's read baseline."""
    root = _fixture(tmp_path)
    drift = _MetadataDrift(field)
    with monkeypatch.context() as patch:
        patch.setattr(plugin_capture, "_metadata", drift.observe)
        with pytest.raises(ValueError, match="source changed during capture"):
            capture_plugin_source(root)
    assert drift.observations == 3
    assert validate_plugin_package(root, source_revision=REVISION).status == "pass"


class _MetadataDrift:
    """Change one synthetic file attribute during the final metadata observation."""

    def __init__(self, field: int) -> None:
        self.field = field
        self.original_metadata = plugin_capture._metadata
        self.observations = 0

    def observe(self, descriptor: int) -> tuple[int, ...]:
        value = self.original_metadata(descriptor)
        if stat.S_ISREG(value[2]):
            self.observations += 1
            if self.observations > 2:
                changed = list(value)
                changed[self.field] += 1
                return tuple(changed)
        return value


@pytest.mark.parametrize("file_type", FILE_TYPES, ids=FILE_TYPE_IDS)
def test_final_recheck_rejects_known_nonregular_type_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file_type: int
) -> None:
    """The final sweep preserves the initial known-special-file no-open boundary."""
    root = _fixture(tmp_path)
    probe = _FinalManifestProbe(file_type)
    with monkeypatch.context() as patch:
        probe.install(patch)
        with pytest.raises(ValueError, match="source changed during capture"):
            capture_plugin_source(root)
    assert probe.leaf_stats == 2 and probe.leaf_opens == 1
    assert validate_plugin_package(root, source_revision=REVISION).status == "pass"


class _FinalManifestProbe:
    """Record manifest opens and report the changed type only on the final observation."""

    def __init__(self, file_type: int) -> None:
        self.file_type = file_type
        self.leaf_stats = 0
        self.leaf_opens = 0
        self.original_stat = plugin_capture.os.stat
        self.original_open = plugin_capture.os.open

    def stat(self, path: str | int, *, dir_fd: int | None = None, follow_symlinks: bool = True) -> object:
        if path == "plugin.json":
            self.leaf_stats += 1
            if self.leaf_stats > 1:
                return SimpleNamespace(st_mode=self.file_type | 0o600)
        return self.original_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    def open(self, path: str, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if path == "plugin.json":
            self.leaf_opens += 1
        return self.original_open(path, flags, mode, dir_fd=dir_fd)

    def install(self, patch: pytest.MonkeyPatch) -> None:
        spy = self.open
        patch.setattr(plugin_capture.os, "stat", self.stat)
        patch.setattr(plugin_capture.os, "open", spy)
        patch.setattr(plugin_capture.os, "supports_dir_fd", {*plugin_capture.os.supports_dir_fd, spy})
