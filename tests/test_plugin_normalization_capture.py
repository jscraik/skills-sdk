"""Source and destination capture during standalone plugin normalization."""

from __future__ import annotations

import json
import shutil
import stat
from collections.abc import Callable
from pathlib import Path

import pytest
from test_plugin_normalization import _context, _copy_source, _normalize

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.intake import intake_skill_package
from skills_sdk.intake import plugin_normalization as normalization
from skills_sdk.models import (
    PluginNormalizationReceipt,
    PluginPackageValidation,
    PluginValidationPolicy,
)
from skills_sdk.models.intake import SkillPackageIntakeContext, SkillPackageIntakeReceipt
from skills_sdk.models.plugin import PluginCapturedFile
from skills_sdk.validation import plugin_capture


def _assert_unsafe_source_is_blocked(source: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    link = source / "external.md"
    link.symlink_to(outside)
    unsafe = _normalize(source, tmp_path / "unsafe-plugin")
    assert unsafe.status == "blocked" and not unsafe.candidate_created
    assert not (tmp_path / "unsafe-plugin").exists()
    link.unlink()


def _change_after_intake(monkeypatch: pytest.MonkeyPatch, mutate: Callable[[Path], object]) -> None:
    actual_intake = normalization.intake_skill_package

    def intake_then_change(root: Path, context: SkillPackageIntakeContext) -> SkillPackageIntakeReceipt:
        receipt = actual_intake(root, context)
        mutate(root)
        return receipt

    monkeypatch.setattr(normalization, "intake_skill_package", intake_then_change)


def _change_before_validation(monkeypatch: pytest.MonkeyPatch, mutate: Callable[[Path], None]) -> None:
    validate = normalization.validate_plugin_package

    def change_then_validate(
        root: Path, *, source_revision: str, policy: PluginValidationPolicy | None = None
    ) -> PluginPackageValidation:
        mutate(root)
        return validate(root, source_revision=source_revision, policy=policy)

    monkeypatch.setattr(normalization, "validate_plugin_package", change_then_validate)


def _change_after_validation(monkeypatch: pytest.MonkeyPatch, mutate: Callable[[Path], None]) -> None:
    validate = normalization.validate_plugin_package

    def validate_then_change(
        root: Path, *, source_revision: str, policy: PluginValidationPolicy | None = None
    ) -> PluginPackageValidation:
        validation = validate(root, source_revision=source_revision, policy=policy)
        mutate(root)
        return validation

    monkeypatch.setattr(normalization, "validate_plugin_package", validate_then_change)


def _write_manifest_updates(root: Path, **updates: str) -> None:
    manifest_path = root / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(updates)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _replace_manifest(root: Path) -> None:
    _write_manifest_updates(root, name="attacker-plugin", version="9.9.9", description="Replacement.")


def _change_child(root: Path) -> None:
    child = root / "skills" / "synthetic-skill" / "SKILL.md"
    child.write_bytes(child.read_bytes() + b"\nDifferent captured destination.\n")


def _mutate_destination(root: Path, source: Path, original: bytes, mutation: str) -> None:
    child = root / "skills" / "synthetic-skill" / "SKILL.md"
    if mutation == "manifest":
        _write_manifest_updates(root, description="Changed after validation.")
    elif mutation == "skill":
        child.write_bytes(original + b"\nChanged after validation.\n")
    elif mutation == "directory":
        (root / "unvalidated").mkdir()
    elif mutation == "permissions":
        child.chmod(stat.S_IMODE(child.stat().st_mode) ^ stat.S_IRGRP)
    else:
        child.unlink()
        child.symlink_to(source / "SKILL.md")


def _replace_directory_after_capture(monkeypatch: pytest.MonkeyPatch, destination: Path) -> None:
    capture = normalization._capture_plugin_descriptor

    def capture_then_replace(
        descriptor: int,
    ) -> tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]:
        observed = capture(descriptor)
        retained = destination.parent / "retained-original"
        destination.rename(retained)
        shutil.copytree(retained, destination)
        return observed

    monkeypatch.setattr(normalization, "_capture_plugin_descriptor", capture_then_replace)


def _normalize_with_capture_limit(
    monkeypatch: pytest.MonkeyPatch, source: Path, destination: Path, limit: str
) -> PluginNormalizationReceipt:
    with monkeypatch.context() as patch:
        patch.setattr(plugin_capture, limit, 0)
        return _normalize(source, destination)


def _assert_blocked_with_passing_validation(receipt: PluginNormalizationReceipt, expected: str) -> None:
    assert receipt.status == "blocked" and receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == expected
    assert receipt.plugin_validation is not None and receipt.plugin_validation.status == "pass"
    assert receipt.normalized_package is None


def _assert_rechecked_destination(receipt: PluginNormalizationReceipt, mutation: str) -> None:
    expected = "normalized_candidate_recheck_failed" if mutation == "symlink" else "normalized_candidate_changed"
    _assert_blocked_with_passing_validation(receipt, expected)
    SchemaRegistry().validate("plugin-normalization.v1", receipt.model_dump(mode="json"))


def _assert_binding_failure(receipt: PluginNormalizationReceipt) -> None:
    assert receipt.status == "blocked" and receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "standalone_candidate_binding_mismatch"
    assert receipt.plugin_validation is None and receipt.normalized_package is None
    SchemaRegistry().validate("plugin-normalization.v1", receipt.model_dump(mode="json"))


def _assert_capture_limited(receipt: PluginNormalizationReceipt, admitted: SkillPackageIntakeReceipt) -> None:
    assert admitted.decision is not None
    assert admitted.status == "normalized" and admitted.decision.decision.value == "admit"
    assert receipt.status == "blocked" and not receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "standalone_source_capture_blocked"
    assert receipt.source_intake.candidate == admitted.candidate
    SchemaRegistry().validate("plugin-normalization.v1", receipt.model_dump(mode="json"))


def test_normalization_rejects_unsafe_source_and_detects_change_after_intake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject unsafe resources and bytes that change after admitted intake."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    _assert_unsafe_source_is_blocked(source, tmp_path)
    original = (source / "SKILL.md").read_bytes()
    _change_after_intake(monkeypatch, lambda root: (root / "SKILL.md").write_bytes(original + b"\n# changed\n"))

    changed = _normalize(source, tmp_path / "changed-plugin")
    assert changed.status == "blocked" and not changed.candidate_created
    assert changed.blocker is not None and changed.blocker.code == "source_changed"
    assert not (tmp_path / "changed-plugin").exists()
    (source / "SKILL.md").write_bytes(original)


def test_normalization_reports_unsafe_capture_without_claiming_observed_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report unsupported capture without claiming that two snapshots were compared."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("outside source", encoding="utf-8")
    _change_after_intake(monkeypatch, lambda root: (root / "external.md").symlink_to(outside))

    receipt = _normalize(source, tmp_path / "plugin")

    assert receipt.status == "blocked" and not receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "standalone_source_capture_blocked"
    assert not (tmp_path / "plugin").exists()


def test_normalization_rejects_destination_replacement_before_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject a passing validation of manifest bytes this invocation did not generate."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    _change_before_validation(monkeypatch, _replace_manifest)
    receipt = _normalize(source, tmp_path / "plugin")

    _assert_blocked_with_passing_validation(receipt, "normalized_candidate_changed")


@pytest.mark.parametrize("mutation", ["manifest", "skill", "directory", "permissions", "symlink"])
def test_normalization_rechecks_destination_after_validation_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    """Block changes after a passing validation and permit a fresh corrected candidate."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    original = (source / "SKILL.md").read_bytes()
    with monkeypatch.context() as patch:
        _change_after_validation(patch, lambda root: _mutate_destination(root, source, original, mutation))
        receipt = _normalize(source, tmp_path / "plugin")

    _assert_rechecked_destination(receipt, mutation)
    assert (source / "SKILL.md").read_bytes() == original
    recovered = _normalize(source, tmp_path / "recovered-plugin")
    assert recovered.status == "prepared" and recovered.candidate_created


def test_normalization_rejects_directory_replacement_during_final_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Identical copied bytes must not conceal replacement of the directory this invocation created."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    destination = tmp_path / "plugin"
    with monkeypatch.context() as patch:
        _replace_directory_after_capture(patch, destination)
        receipt = _normalize(source, destination)

    assert receipt.status == "blocked" and receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "normalized_candidate_changed"
    assert receipt.normalized_package is None
    assert _normalize(source, tmp_path / "recovered-plugin").status == "prepared"


def test_normalization_retains_binding_failure_without_foreign_passing_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A changed destination child retains its blocker, not unrelated passing source proof."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    original = (source / "SKILL.md").read_bytes()
    with monkeypatch.context() as patch:
        _change_before_validation(patch, _change_child)
        receipt = _normalize(source, tmp_path / "changed-plugin")

    _assert_binding_failure(receipt)
    assert (source / "SKILL.md").read_bytes() == original
    assert _normalize(source, tmp_path / "corrected-plugin").status == "prepared"


@pytest.mark.parametrize("limit", ["MAX_FILE_BYTES", "MAX_FILES", "MAX_TOTAL_BYTES"])
def test_normalization_stable_capture_limits_block_without_false_drift_and_recover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    """An admitted unchanged source exceeding plugin bounds needs correction, not a drift retry."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    original = (source / "SKILL.md").read_bytes()
    destination = tmp_path / "bounded-plugin"
    admitted = intake_skill_package(source, _context())

    receipt = _normalize_with_capture_limit(monkeypatch, source, destination, limit)

    _assert_capture_limited(receipt, admitted)
    assert not destination.exists() and (source / "SKILL.md").read_bytes() == original
    assert _normalize(source, tmp_path / "corrected-plugin").status == "prepared"
