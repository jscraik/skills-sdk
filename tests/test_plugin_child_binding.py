"""Candidate binding regressions for blocked portable-plugin children."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from test_plugin_package import _fixture as _complete_plugin_fixture
from test_plugin_package import _valid

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.plugin import (
    PLUGIN_SCHEMA_URI,
    PluginPackageValidation,
    PluginSkillBinding,
    PortablePluginManifest,
)
from skills_sdk.validation.plugin_package import validate_plugin_package

REVISION = "1" * 40


def _fixture(tmp_path: Path, child_name: str = "fixture-skill") -> tuple[Path, Path]:
    """Create a plugin containing a child with malformed frontmatter."""
    root = tmp_path.resolve() / "plugin"
    child = root / "skills" / child_name
    child.mkdir(parents=True)
    (root / "plugin.json").write_text(
        json.dumps({"$schema": PLUGIN_SCHEMA_URI, "name": "fixture-plugin"}),
        encoding="utf-8",
    )
    (child / "SKILL.md").write_text("---\nname: [\n", encoding="utf-8")
    return root, child


def _blocked(root: Path) -> PluginPackageValidation:
    """Return the bound plugin result for a blocked child without losing its record."""
    result = validate_plugin_package(root, source_revision=REVISION)
    assert result.status == "blocked"
    assert {item.code for item in result.findings} == {"plugin_child_blocked"}
    assert len(result.skills) == 1
    return result


@pytest.mark.parametrize("child_name", ["fixture-skill", "Invalid_Name"])
def test_blocked_child_candidate_is_canonical_and_roundtrips(tmp_path: Path, child_name: str) -> None:
    """Preserve canonical or fallback child IDs through typed and schema roundtrips."""
    root, _ = _fixture(tmp_path, child_name)
    blocked = _blocked(root)
    child = blocked.skills[0].validation
    assert child.identity is None and child.candidate is not None
    assert child.candidate.source_revision == REVISION
    assert child.candidate.content_sha256 == candidate_content_sha256(child.files)
    assert child.candidate.package_id == _expected_child_id(child_name, child.candidate.content_sha256)
    assert isinstance(blocked.manifest, PortablePluginManifest)
    assert PluginPackageValidation.model_validate(blocked) == blocked
    SchemaRegistry().validate("plugin-package-validation.v1", blocked.model_dump(mode="json"))


def _expected_child_id(child_name: str, digest: str) -> str:
    if child_name == "fixture-skill":
        return child_name
    root_digest = hashlib.sha256(child_name.encode()).hexdigest()[:6]
    return f"invalid-package-{root_digest}-{digest[:12]}"


@pytest.mark.parametrize("form", ["raw", "copy", "construct"])
@pytest.mark.parametrize("child_name", ["fixture-skill", "Invalid_Name"])
def test_blocked_child_candidate_id_forgery_is_rejected(tmp_path: Path, form: str, child_name: str) -> None:
    """Reject replaced child IDs without relying on parsed identity or passing status."""
    root, _ = _fixture(tmp_path, child_name)
    blocked = _blocked(root)
    forged = _forge_child_binding(blocked, form)
    with pytest.raises(ValueError):
        PluginPackageValidation.model_validate(forged)
    payload = forged if isinstance(forged, dict) else forged.model_dump(mode="json")
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-package-validation.v1", payload)
    assert PluginPackageValidation.model_validate(blocked) == blocked


def _forged_child_binding(blocked: PluginPackageValidation) -> PluginSkillBinding:
    binding = blocked.skills[0]
    candidate = binding.validation.candidate
    assert candidate is not None
    forged_candidate = candidate.model_copy(update={"package_id": "forged-child"})
    forged_validation = binding.validation.model_copy(update={"candidate": forged_candidate})
    forged_binding = binding.model_copy(update={"validation": forged_validation})
    assert forged_candidate.source_revision == candidate.source_revision
    assert forged_candidate.content_sha256 == candidate.content_sha256
    return forged_binding


def _forge_child_binding(blocked: PluginPackageValidation, form: str) -> Any:
    if form == "raw":
        payload = blocked.model_dump(mode="json")
        payload["skills"][0]["validation"]["candidate"]["package_id"] = "forged-child"
        return payload
    binding = _forged_child_binding(blocked)
    if form == "copy":
        return blocked.model_copy(update={"skills": (binding,)})
    return PluginPackageValidation.model_construct(None, **{**blocked.__dict__, "skills": (binding,)})


def test_corrected_child_recovers_with_typed_manifest(tmp_path: Path) -> None:
    """Accept corrected skill metadata while retaining typed manifest compatibility."""
    root, child = _fixture(tmp_path)
    _blocked(root)
    _repair_child_entrypoint(child)
    recovered = validate_plugin_package(root, source_revision=REVISION)
    assert recovered.status == "pass"
    assert isinstance(recovered.manifest, PortablePluginManifest)
    assert recovered.skills[0].validation.identity is not None
    assert recovered.skills[0].validation.candidate is not None
    assert recovered.skills[0].validation.candidate.package_id == "fixture-skill"
    assert not recovered.execution_authorized and not recovered.release_ready and not recovered.mutation_performed
    assert PluginPackageValidation.model_validate(recovered) == recovered
    SchemaRegistry().validate("plugin-package-validation.v1", recovered.model_dump(mode="json"))


def _repair_child_entrypoint(child: Path) -> None:
    (child / "SKILL.md").write_text(
        "---\nname: fixture-skill\ndescription: Synthetic fixture.\n---\n# Fixture\n",
        encoding="utf-8",
    )


def test_plugin_child_frontmatter_alias_is_blocked_and_recovers(tmp_path: Path) -> None:
    root, _ = _complete_plugin_fixture(tmp_path)
    skill = root / "skills" / "fixture-skill" / "SKILL.md"
    valid = skill.read_bytes()
    skill.write_text(
        "---\nname: fixture-skill\ndescription: Safe fixture.\n"
        "metadata: {one: &shared value, two: *shared}\n---\nDo work.\n",
        encoding="utf-8",
    )
    _assert_blocked_child(root)
    skill.write_bytes(valid)
    _valid(root)


def _assert_blocked_child(root: Path) -> None:
    rejected = validate_plugin_package(root, source_revision=REVISION)
    assert rejected.status == "blocked"
    assert "plugin_child_blocked" in {finding.code for finding in rejected.findings}
    assert "invalid_frontmatter" in {finding.code for finding in rejected.skills[0].validation.findings}
    SchemaRegistry().validate("plugin-package-validation.v1", rejected.model_dump(mode="json"))


def test_immediate_discovery_and_child_recovery(tmp_path: Path) -> None:
    """Discover only direct skills, block invalid child metadata and accept its repair."""
    root, _ = _complete_plugin_fixture(tmp_path)
    nested = root / "skills" / "group" / "nested"
    nested.mkdir(parents=True)
    (nested / "SKILL.md").write_text("not a discovered skill", encoding="utf-8")
    result = _valid(root)
    assert tuple(item.path for item in result.skills) == ("skills/fixture-skill",)
    skill = root / "skills" / "fixture-skill" / "SKILL.md"
    original = skill.read_bytes()
    skill.write_bytes(original.replace(b"fixture-skill", b"wrong-name"))
    rejected = validate_plugin_package(root, source_revision=REVISION)
    assert rejected.status == "blocked" and "plugin_child_blocked" in {item.code for item in rejected.findings}
    skill.write_bytes(original)
    _valid(root)
