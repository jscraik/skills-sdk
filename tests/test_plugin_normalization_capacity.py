"""Pre-write normalization capacity and path-resolution regression boundaries."""

from __future__ import annotations

import json
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from installed_observed_calibration_smoke import _fixture_mapping
from test_plugin_normalization import FIXTURE_ROOT, _context, _normalize

from skills_sdk.cli.main import main
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.intake import plugin_normalization as normalization
from skills_sdk.models.plugin_normalization import PluginNormalizationReceipt, _canonical_normalization_manifest
from skills_sdk.validation import plugin_capture


def _normalization_command(source: Path, destination: Path, context: Path) -> list[str]:
    """Use the supported CLI with the same metadata as the public API fixture."""
    base = ["normalize-plugin", str(source), str(destination), "--context", str(context)]
    return [
        *base,
        "--plugin-name",
        "synthetic-plugin",
        "--plugin-version",
        "1.0.0",
        "--plugin-description",
        "Synthetic one-skill plugin fixture.",
        "--json",
        "--robot",
    ]


def _copy_source(parent: Path) -> Path:
    """Create a disposable source skill for each destination or limit probe."""
    source = parent / "synthetic-skill"
    shutil.copytree(FIXTURE_ROOT, source)
    return source


def _write_context(directory: Path) -> None:
    """Write the CLI context corresponding to the shared API fixture."""
    path = directory / "context.json"
    path.write_text(_context().model_dump_json(), encoding="utf-8")


def _assert_prewrite_rejection(
    receipt: PluginNormalizationReceipt, code: str = "candidate_normalization_failed"
) -> None:
    """Require the selected blocker before the API creates a candidate."""
    assert receipt.status == "blocked" and not receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == code


def _assert_prepared_cli(source: Path, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Run the corrected CLI destination and confirm its prepared status."""
    context = source.parent / "context.json"
    assert main(_normalization_command(source, target, context)) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "prepared"


def _assert_blocked_cli(
    source: Path, target: Path, capsys: pytest.CaptureFixture[str], *, clean_output: bool = False
) -> dict[str, object]:
    """Require the CLI to fail before candidate creation and return its receipt."""
    context = source.parent / "context.json"
    assert main(_normalization_command(source, target, context)) == 2
    output = capsys.readouterr()
    if clean_output:
        assert not output.err and "Traceback" not in output.out
    receipt = json.loads(output.out)
    assert not receipt["candidate_created"]
    return receipt


@pytest.mark.parametrize("mode", [0o702, 0o720, 0o722])
def test_normalization_rejects_shared_writable_parent_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: int
) -> None:
    """Reject visibly shared parent permissions before writing through API and CLI."""
    source = _copy_source(tmp_path)
    parent = tmp_path / "output"
    parent.mkdir()
    parent.chmod(mode)
    _write_context(tmp_path)
    _check_shared_parent_rejection(source, parent, capsys)
    assert _normalize(source, parent / "plugin").status == "prepared"
    _assert_prepared_cli(source, parent / "cli-plugin", capsys)


def _check_shared_parent_rejection(source: Path, parent: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Observe API and CLI rejection while the parent is shared, then restore its permissions."""
    try:
        _assert_prewrite_rejection(_normalize(source, parent / "plugin"))
        _assert_blocked_cli(source, parent / "cli-plugin", capsys)
        assert list(parent.iterdir()) == []
    finally:
        parent.chmod(0o700)


@pytest.mark.parametrize("mutual", [False, True])
def test_normalization_symlink_loop_blocks_api_cli_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mutual: bool
) -> None:
    """Return typed pre-write blockers for path loops and accept a corrected parent."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    original = (source / "SKILL.md").read_bytes()
    parent = tmp_path / "loop"
    target = _create_destination_loop(parent, mutual)
    rejected = _check_loop_rejection(source, parent, original, capsys)
    _replace_destination_loop(parent, target, mutual)
    _assert_recovered_source(source, parent / "plugin", rejected)
    _assert_prepared_cli(source, parent / "cli-plugin", capsys)
    assert (source / "SKILL.md").read_bytes() == original


def _create_destination_loop(parent: Path, mutual: bool) -> Path:
    """Create one self-referential or mutually recursive pair of local symlinks."""
    target = parent.with_name("other-loop") if mutual else parent
    parent.symlink_to(target, target_is_directory=True)
    if mutual:
        target.symlink_to(parent, target_is_directory=True)
    return target


def _replace_destination_loop(parent: Path, target: Path, mutual: bool) -> None:
    """Replace the synthetic loop with an ordinary destination parent."""
    parent.unlink()
    if mutual:
        target.unlink()
    parent.mkdir()


def _check_loop_rejection(
    source: Path, parent: Path, original: bytes, capsys: pytest.CaptureFixture[str]
) -> PluginNormalizationReceipt:
    """Require typed clean CLI rejection while leaving the loop and source as supplied."""
    rejected = _normalize(source, parent / "plugin")
    _assert_prewrite_rejection(rejected)
    _write_context(source.parent)
    payload = _assert_blocked_cli(source, parent / "cli-plugin", capsys, clean_output=True)
    assert rejected.blocker is not None
    assert _fixture_mapping(payload["blocker"])["code"] == rejected.blocker.code
    SchemaRegistry().validate("plugin-normalization.v1", payload)
    assert parent.is_symlink() and (source / "SKILL.md").read_bytes() == original
    return rejected


def _assert_recovered_source(source: Path, destination: Path, rejected: PluginNormalizationReceipt) -> None:
    """Prove a fresh destination recovers the exact same source candidate."""
    recovered = _normalize(source, destination)
    assert recovered.status == "prepared" and recovered.source_intake.candidate == rejected.source_intake.candidate


@pytest.mark.parametrize("limit", ["MAX_FILES", "MAX_TOTAL_BYTES", "MAX_RESOURCES", "MAX_DEPTH"])
def test_normalization_reserves_wrapper_capacity_and_corrects_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], limit: str
) -> None:
    """Reject raw-fit source before copying and recover exactly at the wrapped output bound."""
    source = _copy_source(tmp_path.resolve(strict=True))
    _set_wrapper_capacity(source, monkeypatch, limit)
    overflow = _add_wrapper_overflow(source, limit)
    rejected = _check_capacity_rejection(source, overflow, capsys)
    overflow.unlink()
    if limit == "MAX_DEPTH":
        overflow.parent.rmdir()
    _check_capacity_recovery(source, rejected, capsys)


def _set_wrapper_capacity(source: Path, monkeypatch: pytest.MonkeyPatch, limit: str) -> None:
    """Configure the selected limit to fit the complete base wrapper exactly."""
    (source / "asset.bin").write_bytes(b"x")
    (source / "empty" / "nested").mkdir(parents=True)
    files, _, directories = plugin_capture.capture_plugin_source(source)
    manifest = _canonical_normalization_manifest("synthetic-plugin", "1.0.0", "Synthetic one-skill plugin fixture.")
    bounds = {
        "MAX_FILES": len(files) + 1,
        "MAX_TOTAL_BYTES": sum(item.size_bytes for item in files) + len(manifest),
        "MAX_RESOURCES": len(files) + len(directories) + 3,
        "MAX_DEPTH": 4,
    }
    monkeypatch.setattr(plugin_capture, limit, bounds[limit])


def _add_wrapper_overflow(source: Path, limit: str) -> Path:
    """Add one synthetic resource that exceeds the wrapped limit but still fits the source."""
    parent = source
    if limit == "MAX_DEPTH":
        parent = source / "empty" / "nested" / "deeper"
        parent.mkdir()
    overflow = parent / "overflow.bin"
    overflow.write_bytes(b"x")
    plugin_capture.capture_plugin_source(source)
    return overflow


def _check_capacity_rejection(
    source: Path, overflow: Path, capsys: pytest.CaptureFixture[str]
) -> PluginNormalizationReceipt:
    """Verify no API or CLI candidate is written when the complete wrapper exceeds capacity."""
    root = source.parent
    rejected = _normalize(source, root / "blocked-plugin")
    _assert_prewrite_rejection(rejected, "standalone_source_capacity_exceeded")
    assert rejected.plugin_validation is None and not (root / "blocked-plugin").exists()
    _write_context(root)
    payload = _assert_blocked_cli(source, root / "blocked-cli", capsys)
    assert rejected.blocker is not None
    assert _fixture_mapping(payload["blocker"])["code"] == rejected.blocker.code
    assert not (root / "blocked-cli").exists() and overflow.read_bytes() == b"x"
    SchemaRegistry().validate("plugin-normalization.v1", payload)
    return rejected


def _check_capacity_recovery(
    source: Path, rejected: PluginNormalizationReceipt, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bind the corrected source identity through both entrypoints exactly at capacity."""
    root = source.parent
    recovered = _normalize(source, root / "recovered-plugin")
    assert recovered.status == "prepared" and recovered.plugin_validation is not None
    assert recovered.source_intake.candidate != rejected.source_intake.candidate
    assert recovered.plugin_validation.skills[0].validation.candidate == recovered.source_intake.candidate
    _assert_prepared_cli(source, root / "recovered-cli", capsys)


@pytest.mark.parametrize("nested", [False, True])
def test_normalization_rejects_physical_source_ancestry_despite_lexical_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], nested: bool
) -> None:
    """Reject true source containment despite alternate path spelling."""
    root = tmp_path.resolve(strict=True)
    source = _copy_source(root)
    parent = source / "nested" if nested else source
    if nested:
        parent.mkdir()
    original = (source / "SKILL.md").read_bytes()
    _patch_source_alias(monkeypatch, source)
    rejected = _check_source_ancestry(source, parent, capsys)
    _assert_recovered_source(source, root / "outside-plugin", rejected)
    _assert_prepared_cli(source, root / "outside-cli", capsys)
    assert (source / "SKILL.md").read_bytes() == original


def _patch_source_alias(monkeypatch: pytest.MonkeyPatch, source: Path) -> None:
    """Model a case-insensitive host's alternate spelling while retaining directory identities."""
    resolve = Path.resolve

    def lexical_alias(path: Path, strict: bool = False) -> Path:
        return source.with_name("SYNTHETIC-SKILL") if path == source else resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", lexical_alias)


def _check_source_ancestry(
    source: Path, parent: Path, capsys: pytest.CaptureFixture[str]
) -> PluginNormalizationReceipt:
    """Require the physical source containment blocker and absence of output mutations."""
    rejected = _normalize(source, parent / "plugin")
    _assert_prewrite_rejection(rejected)
    assert not (parent / "plugin").exists()
    _write_context(source.parent)
    payload = _assert_blocked_cli(source, parent / "cli-plugin", capsys)
    assert payload["source_mutated"] is False
    assert rejected.blocker is not None
    assert _fixture_mapping(payload["blocker"])["code"] == rejected.blocker.code
    assert not (parent / "cli-plugin").exists()
    SchemaRegistry().validate("plugin-normalization.v1", payload)
    return rejected


def test_normalization_rejects_setgid_parent_before_writing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject inherited special modes before creating a partial candidate."""
    source = _copy_source(tmp_path.resolve())
    parent = tmp_path.resolve() / "shared"
    parent.mkdir()
    original = parent.stat()
    _patch_parent_setgid(monkeypatch, original)
    _assert_prewrite_rejection(_normalize(source, parent / "plugin"))
    assert list(parent.iterdir()) == []
    assert stat.S_IMODE(parent.stat().st_mode) == stat.S_IMODE(original.st_mode)
    assert (source / "SKILL.md").read_bytes() == (FIXTURE_ROOT / "SKILL.md").read_bytes()
    assert _normalize(source, tmp_path.resolve() / "ordinary-plugin").status == "prepared"


def _patch_parent_setgid(monkeypatch: pytest.MonkeyPatch, original: os.stat_result) -> None:
    """Report setgid only for the selected fixture parent descriptor."""
    fstat = os.fstat

    def shared_parent_stat(descriptor: int) -> os.stat_result:
        info = fstat(descriptor)
        if (info.st_dev, info.st_ino) == (original.st_dev, original.st_ino):
            fields = list(info)
            fields[0] = info.st_mode | stat.S_ISGID
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(os, "fstat", shared_parent_stat)


@pytest.mark.parametrize("mask", [0o111, 0o222])
def test_normalization_restores_created_directory_modes_under_umask(tmp_path: Path, mask: int) -> None:
    """Restrictive process umasks cannot leave a partial or inaccessible candidate."""
    source = tmp_path.resolve() / "synthetic-skill"
    destination = tmp_path.resolve() / "plugin"
    shutil.copytree(FIXTURE_ROOT, source)
    previous = os.umask(mask)
    try:
        receipt = _normalize(source, destination)
    finally:
        os.umask(previous)

    assert receipt.status == "prepared" and receipt.candidate_created
    for path in (destination, destination / "skills", destination / "skills" / "synthetic-skill"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o755
    assert (source / "SKILL.md").read_bytes() == (FIXTURE_ROOT / "SKILL.md").read_bytes()


def test_normalization_captures_retained_directory_during_path_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clean pathname clone cannot hide changed bytes in the directory actually created."""
    source = _copy_source(tmp_path.resolve())
    destination = tmp_path.resolve() / "plugin"
    swap = _DestinationSwap(destination, tmp_path / "retained-original")
    with monkeypatch.context() as patch:
        _intercept_destination_capture(patch, swap)
        receipt = _normalize(source, destination)

    _assert_retained_capture_rejected(swap, receipt)
    assert (source / "SKILL.md").read_bytes() == (FIXTURE_ROOT / "SKILL.md").read_bytes()
    assert _normalize(source, tmp_path / "recovered-plugin").status == "prepared"


@dataclass
class _DestinationSwap:
    """Swap a synthetic destination during its first capture and restore the pathname."""

    destination: Path
    retained: Path
    captured: bool = False

    def capture(self, capture: Callable[[], tuple]) -> tuple:
        """Cloning the pathname must not hide changed bytes from descriptor capture."""
        if self.captured:
            return capture()
        self.captured = True
        self.destination.rename(self.retained)
        shutil.copytree(self.retained, self.destination)
        entrypoint = self.retained / "skills" / "synthetic-skill" / "SKILL.md"
        entrypoint.write_bytes(b"changed after validation\n")
        try:
            return capture()
        finally:
            shutil.rmtree(self.destination)
            self.retained.rename(self.destination)


def _intercept_destination_capture(patch: pytest.MonkeyPatch, swap: _DestinationSwap) -> None:
    """Observe captures of the fixture by pathname or by its retained descriptor."""
    original_path_capture = normalization.capture_plugin_source
    original_descriptor_capture = normalization._capture_plugin_descriptor

    def path_capture(root: Path) -> tuple:
        if root == swap.destination:
            return swap.capture(lambda: original_path_capture(root))
        return original_path_capture(root)

    def descriptor_capture(descriptor: int) -> tuple:
        return swap.capture(lambda: original_descriptor_capture(descriptor))

    patch.setattr(normalization, "capture_plugin_source", path_capture)
    patch.setattr(normalization, "_capture_plugin_descriptor", descriptor_capture)


def _assert_retained_capture_rejected(swap: _DestinationSwap, receipt: PluginNormalizationReceipt) -> None:
    """Require proof of changed retained content even though a clean pathname briefly exists."""
    assert swap.captured
    assert receipt.status == "blocked" and receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "normalized_candidate_changed"
    assert receipt.normalized_package is None
