"""Exercise filesystem boundaries, restore paths, and concurrent capture diagnostics."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from test_skill_package_validation import REVISION, _clock, _write_skill

from skills_sdk.models.packaging import PackageManifestFile
from skills_sdk.models.validation import SkillPackageFinding
from skills_sdk.packaging import build_skill_package
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package
from skills_sdk.validation import skill_package as skill_package_module


def test_symlink_and_credential_like_files_are_blocked(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    _create_unsafe_files(root, tmp_path)
    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert {item.code for item in result.findings} == {"symlink_not_allowed", "unsafe_package_file"}
    assert "scripts/private.pem" not in {item.path for item in result.files}


def _create_unsafe_files(root: Path, tmp_path: Path) -> None:
    references = root / "references"
    references.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("outside\n", encoding="utf-8")
    (references / "escape.md").symlink_to(outside)
    scripts = root / "scripts"
    scripts.mkdir()
    (scripts / "private.pem").write_text("not-a-real-key\n", encoding="utf-8")


@pytest.mark.parametrize("directory_name", [".venv", "venv", ".pytest_cache", "node_modules"])
def test_generated_environment_directories_are_blocked(tmp_path: Path, directory_name: str) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    generated = root / directory_name
    generated.mkdir()
    (generated / "state.txt").write_text("generated\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    assert "unsafe_package_directory" in {item.code for item in result.findings}
    assert all(not item.path.startswith(directory_name) for item in result.files)


def test_package_directory_depth_is_bounded(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "deep-skill", name="deep-skill")
    nested = root
    for index in range(65):
        nested /= f"d{index}"
    nested.mkdir(parents=True)
    (nested / "detail.md").write_text("deep\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    finding = next(item for item in result.findings if item.code == "package_depth_exceeded")
    assert finding.evidence_refs


@pytest.mark.parametrize("filename", ["package-receipt.json", "skill-package-validation.json"])
def test_generated_validation_receipts_are_blocked(tmp_path: Path, filename: str) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    (root / filename).write_text("{}\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    assert "unsafe_package_file" in {item.code for item in result.findings}
    assert filename not in {item.path for item in result.files}


def test_unsafe_nested_file_and_runtime_directory_are_blocked(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    nested = root / "assets" / "private"
    nested.mkdir(parents=True)
    (nested / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
    runtime = root / ".codex"
    runtime.mkdir()
    (runtime / "state.json").write_text("{}\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert {item.code for item in result.findings} == {"unsafe_package_directory", "unsafe_package_file"}
    assert "assets/private/.env" not in {item.path for item in result.files}


def test_fifo_is_rejected_without_blocking(tmp_path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO creation is unavailable on this platform")
    root = _write_skill(tmp_path / "fixture-skill")
    fifo = root / "assets" / "input.pipe"
    fifo.parent.mkdir()
    fifo.parent.mkdir(exist_ok=True)
    os.mkfifo(fifo)

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert "unreadable_package_file" in {item.code for item in result.findings}


def test_nonportable_filename_is_a_typed_blocker(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    (root / "bad\nname").write_text("invalid\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert "invalid_package_path" in {item.code for item in result.findings}


def test_restore_sensitive_filename_is_a_typed_build_blocker(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    (root / "NUL.txt").write_text("invalid on supported restore hosts\n", encoding="utf-8")

    validation = validate_skill_package(root, source_revision=REVISION)
    receipt = build_skill_package(root, source_revision=REVISION, clock=_clock)

    assert validation.status == "blocked"
    assert "invalid_package_path" in {item.code for item in validation.findings}
    assert receipt.status == "blocked"
    assert receipt.blocker is not None and receipt.blocker.code == "invalid_package_path"


def test_restore_aliases_are_typed_validation_blockers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    (root / "guide.md").write_text("first\n", encoding="utf-8")
    _inject_restore_alias(monkeypatch)
    result = validate_skill_package(root, source_revision=REVISION)

    finding = next(item for item in result.findings if item.code == "invalid_package_path")
    assert result.status == "blocked"
    assert set(finding.evidence_refs) == {"GUIDE.md", "guide.md"}


def _inject_restore_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    original_scan = skill_package_module._scan_files

    def scan_with_alias(
        package_root: Path, policy: SkillValidationPolicy
    ) -> tuple[list[PackageManifestFile], list[SkillPackageFinding], dict[str, bytes]]:
        files, findings, captured = original_scan(package_root, policy)
        guide = next(item for item in files if item.path == "guide.md")
        files.append(guide.model_copy(update={"path": "GUIDE.md"}))
        files.sort(key=lambda item: item.path)
        captured["GUIDE.md"] = captured["guide.md"]
        return files, findings, captured

    monkeypatch.setattr(skill_package_module, "_scan_files", scan_with_alias)


@pytest.mark.parametrize("filename", ["bad\x1b[31mname", "bad\x07name", "bad\u202ename"])
def test_terminal_active_filename_is_blocked_without_echo(tmp_path: Path, filename: str) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    (root / filename).write_text("invalid\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    finding = next(item for item in result.findings if item.code == "invalid_package_path")
    assert result.status == "blocked"
    assert finding.evidence_refs == ()


def test_printable_unicode_filename_remains_valid(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    filename = "référence-指南.md"
    (root / filename).write_text("valid\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "pass"
    assert filename in {item.path for item in result.files}


def test_undecodable_filename_is_a_typed_blocker(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("surrogateescape filename proof requires POSIX")
    root = _write_skill(tmp_path / "fixture-skill")
    try:
        descriptor = os.open(os.fsencode(root) + b"/bad-\xff", os.O_WRONLY | os.O_CREAT, 0o600)
    except OSError:
        pytest.skip("filesystem rejects undecodable byte names")
    os.close(descriptor)

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert "invalid_package_path" in {item.code for item in result.findings}


def test_unsupported_safe_traversal_returns_dedicated_blocker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_skill(tmp_path / "fixture-skill")

    def unsupported(_path: Path) -> int:
        raise skill_package_module._UnsupportedSafeTraversal

    monkeypatch.setattr(skill_package_module, "_open_directory_tree", unsupported)
    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert "unsupported_platform" in {item.code for item in result.findings}


def test_observed_file_change_returns_source_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    original = skill_package_module._read_regular_bytes

    def changed(parent_fd: int, name: str) -> tuple[bytes, bool]:
        payload, _stable = original(parent_fd, name)
        return payload, False

    monkeypatch.setattr(skill_package_module, "_read_regular_bytes", changed)
    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert "source_changed" in {item.code for item in result.findings}


def test_root_source_change_finding_has_portable_evidence() -> None:
    finding = skill_package_module._source_changed_finding(Path())

    assert finding.code == "source_changed"
    assert finding.evidence_refs == ()
