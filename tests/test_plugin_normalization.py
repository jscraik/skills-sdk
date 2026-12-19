"""Explicit standalone-skill to complete-plugin candidate preparation."""

from __future__ import annotations

import json
import shutil
import stat
from pathlib import Path
from typing import Any

import pytest

from skills_sdk.cli.main import main
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.intake import normalize_standalone_skill_package
from skills_sdk.models import (
    PluginNormalizationMetadata,
    PluginNormalizationReceipt,
)
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.package import IntakeChecks, PackageOwner, PackageSourceKind

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "synthetic-skill"


_OWNER_EVIDENCE = {
    "owner": "sdk-tests",
    "maintainer": "sdk-tests",
    "ownership_state": "canonical",
    "rights": {"basis": "authored", "license": "Apache-2.0", "evidence_ref": "source/SKILL.md"},
}
_REFERENCE_TEXT = "Reference material.\n"
_SCENARIOS_JSON = '{"cases": []}\n'
_CLI_OPTIONS = [
    "--plugin-name",
    "synthetic-plugin",
    "--plugin-version",
    "1.0.0",
    "--plugin-description",
    "Synthetic one-skill plugin fixture.",
    "--json",
    "--robot",
]


def _copy_source(root: Path) -> Path:
    source = root / "synthetic-skill"
    shutil.copytree(FIXTURE_ROOT, source)
    return source


def _source_with_resources(root: Path) -> Path:
    source = _copy_source(root)
    (source / "references").mkdir()
    (source / "references" / "guide.md").write_text(_REFERENCE_TEXT, encoding="utf-8")
    (source / "evals").mkdir()
    (source / "evals" / "scenarios.json").write_text(_SCENARIOS_JSON, encoding="utf-8")
    return source


def _source_snapshot(source: Path) -> dict[Path, tuple[bytes, int]]:
    return {
        path.relative_to(source): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
        for path in source.rglob("*")
        if path.is_file()
    }


def _assert_prepared_identity(receipt: PluginNormalizationReceipt) -> None:
    assert receipt.status == "prepared" and receipt.candidate_created
    assert receipt.source_mutated is receipt.network_used is False
    assert receipt.execution_performed is receipt.release_ready is False
    assert receipt.plugin_validation is not None and receipt.plugin_validation.status == "pass"
    assert receipt.normalized_package is not None
    assert receipt.normalized_package.identity.name == "synthetic-plugin"
    assert len(receipt.plugin_validation.skills) == 1
    assert receipt.plugin_validation.skills[0].validation.candidate == receipt.source_intake.candidate


def _assert_prepared_files(destination: Path, original: dict[Path, tuple[bytes, int]]) -> None:
    manifest = json.loads((destination / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "synthetic-plugin"
    child = destination / "skills" / "synthetic-skill"
    skill = child / "SKILL.md"
    assert skill.read_bytes() == original[Path("SKILL.md")][0]
    assert stat.S_IMODE(skill.stat().st_mode) == original[Path("SKILL.md")][1]
    assert (child / "references" / "guide.md").read_text(encoding="utf-8") == _REFERENCE_TEXT
    assert (child / "evals" / "scenarios.json").read_text(encoding="utf-8") == _SCENARIOS_JSON


def _assert_cli_receipt(payload: dict[str, Any]) -> None:
    assert payload["schema_version"] == "plugin-normalization/v1"
    assert payload["status"] == "prepared" and payload["release_ready"] is False
    assert payload["plugin_validation"]["skills"][0]["validation"]["candidate"] == payload["source_intake"]["candidate"]


def _context(*, rights: bool = True) -> SkillPackageIntakeContext:
    """Create synthetic ownership evidence with an explicit rights decision."""
    return SkillPackageIntakeContext(
        source_repository="jscraik/skills-sdk",
        source_revision="1" * 40,
        source_path="synthetic-skill",
        source_kind=PackageSourceKind.GIT,
        owner=PackageOwner.model_validate(_OWNER_EVIDENCE),
        checks=IntakeChecks(identity=True, provenance=True, rights=rights, owner_unchanged=True),
    )


def _normalize(source: Path, destination: Path, *, rights: bool = True) -> PluginNormalizationReceipt:
    """Prepare a synthetic one-skill plugin through the public API."""
    return normalize_standalone_skill_package(
        source,
        destination,
        _context(rights=rights),
        PluginNormalizationMetadata(
            name="synthetic-plugin",
            version="1.0.0",
            description="Synthetic one-skill plugin fixture.",
        ),
    )


def test_normalization_creates_bound_complete_plugin_without_changing_source(tmp_path: Path) -> None:
    """Bind the copied child and manifest while preserving every source file and mode."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _source_with_resources(tmp_path)
    original = _source_snapshot(source)
    destination = tmp_path / "plugin"

    receipt = _normalize(source, destination)

    _assert_prepared_identity(receipt)
    _assert_prepared_files(destination, original)
    assert _source_snapshot(source) == original
    SchemaRegistry().validate("plugin-normalization.v1", receipt.model_dump(mode="json"))


def test_normalization_blocks_unapproved_rights_without_creating_candidate(tmp_path: Path) -> None:
    """Reject unconfirmed rights before creating any destination."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    destination = tmp_path / "plugin"

    receipt = _normalize(source, destination, rights=False)

    assert receipt.status == "blocked" and not receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "rights_unconfirmed"
    assert not destination.exists()
    SchemaRegistry().validate("plugin-normalization.v1", receipt.model_dump(mode="json"))


def test_normalize_plugin_cli_emits_bound_receipt_and_preserves_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Return source-bound CLI evidence without altering the standalone input."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    source_skill = (source / "SKILL.md").read_bytes()
    context = tmp_path / "intake-context.json"
    context.write_text(_context().model_dump_json(), encoding="utf-8")

    result = main(["normalize-plugin", str(source), str(tmp_path / "plugin"), "--context", str(context), *_CLI_OPTIONS])
    assert result == 0
    _assert_cli_receipt(json.loads(capsys.readouterr().out))
    assert (source / "SKILL.md").read_bytes() == source_skill


def test_normalization_retains_standalone_validation_findings(tmp_path: Path) -> None:
    """Preserve the original validation blocker instead of preparing invalid source."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    (source / "SKILL.md").write_text("---\nname: other-skill\ndescription: Fixture.\n---\n", encoding="utf-8")

    receipt = _normalize(source, tmp_path / "plugin")

    assert receipt.status == "blocked" and not receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "name_mismatch"
    assert not (tmp_path / "plugin").exists()


def test_normalization_does_not_overwrite_an_existing_destination(tmp_path: Path) -> None:
    """Reject an occupied destination without replacing its caller-owned contents."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    destination = tmp_path / "plugin"
    destination.mkdir()
    sentinel = destination / "keep.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    receipt = _normalize(source, destination)

    assert receipt.status == "blocked" and not receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "candidate_destination_exists"
    assert sentinel.read_text(encoding="utf-8") == "preserve"
    assert tuple(path.name for path in destination.iterdir()) == ("keep.txt",)


def test_normalization_rejects_a_symlinked_destination_parent(tmp_path: Path) -> None:
    """Reject destination-parent symlinks before writing through them."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    real_parent = tmp_path / "real"
    linked_parent = tmp_path / "linked"
    real_parent.mkdir()
    linked_parent.symlink_to(real_parent, target_is_directory=True)

    receipt = _normalize(source, linked_parent / "plugin")

    assert receipt.status == "blocked" and not receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "candidate_normalization_failed"
    assert not (real_parent / "plugin").exists()


def test_normalization_rejects_output_inside_source_and_recovers(tmp_path: Path) -> None:
    """Block nested output and permit a corrected separate destination."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    nested = _normalize(source, source / "plugin")

    assert nested.status == "blocked" and not nested.candidate_created
    assert nested.blocker is not None and nested.blocker.code == "candidate_normalization_failed"
    assert not (source / "plugin").exists()
    recovered = _normalize(source, tmp_path / "recovered-plugin")
    assert recovered.status == "prepared" and recovered.candidate_created
