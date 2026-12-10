"""Portable whole-plugin intake, closure and corrected-input recovery."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.plugin import (
    PLUGIN_SCHEMA_URI,
    PluginCapturedFile,
    PluginPackageValidation,
    PluginValidationPolicy,
)
from skills_sdk.validation import plugin_capture
from skills_sdk.validation import plugin_package as service
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.skill_package import validate_skill_package

REVISION = "1" * 40


def _fixture(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    """Create a plugin containing one skill and an asset, returning its root and metadata."""
    root = tmp_path.resolve() / "arbitrary-source-directory"
    child = root / "skills" / "fixture-skill"
    child.mkdir(parents=True)
    (child / "SKILL.md").write_text(
        "---\nname: fixture-skill\ndescription: Inspect synthetic examples.\n---\n# Example\n", encoding="utf-8"
    )
    (root / "assets").mkdir()
    (root / "assets" / "icon.txt").write_text("Synthetic icon\n", encoding="utf-8")
    payload: dict[str, object] = {"$schema": PLUGIN_SCHEMA_URI, "name": "fixture-.plugin"}
    _manifest(root, payload)
    return root, payload


def _manifest(root: Path, payload: dict[str, object]) -> None:
    """Write the supplied metadata as the root plugin.json fixture."""
    (root / "plugin.json").write_text(json.dumps(payload), encoding="utf-8")


def _valid(root: Path) -> PluginPackageValidation:
    """Validate the fixture at the fixed revision and assert a passing result."""
    result = validate_plugin_package(root, source_revision=REVISION)
    assert result.status == "pass", result.model_dump(mode="json")
    return result


def _reject(value: object) -> None:
    """Assert that the plugin validation model rejects the supplied envelope."""
    with pytest.raises(ValueError):
        PluginPackageValidation.model_validate(value)


def _assert_no_authority(result: PluginPackageValidation) -> None:
    assert not result.mutation_performed and not result.execution_authorized and not result.release_ready


def test_complete_capture_schema_and_standalone_compatibility(tmp_path: Path) -> None:
    """Verify complete capture, schema acceptance and equivalence to standalone child validation."""
    root, _ = _fixture(tmp_path)
    result = _valid(root)
    assert result.candidate is not None and result.manifest is not None
    assert result.candidate.package_id == "plugin-" + hashlib.sha256(b"fixture-.plugin").hexdigest()
    assert result.manifest.version is None and result.manifest.description is None
    assert {item.path for item in result.files} == {"plugin.json", "assets/icon.txt", "skills/fixture-skill/SKILL.md"}
    _assert_no_authority(result)
    SchemaRegistry().validate("plugin-package-validation.v1", result.model_dump(mode="json"))
    assert PluginPackageValidation.model_validate(result) == result
    standalone = validate_skill_package(root / "skills" / "fixture-skill", source_revision=REVISION)
    assert result.skills[0].validation == standalone


@pytest.mark.parametrize(
    "path,replacement",
    [
        (("skills",), ()),
        (("skills", 0, "validation", "candidate", "source_revision"), "2" * 40),
        (("skills", 0, "validation", "identity", "name"), "other-skill"),
        (("candidate", "package_id"), "other-plugin"),
        (("files", 0, "permission_mode"), 0o755),
        (("manifest", "source_sha256"), "0" * 64),
        (("execution_authorized",), True),
    ],
)
def test_raw_and_copied_nested_forgery_rejected(
    tmp_path: Path, path: tuple[str | int, ...], replacement: object
) -> None:
    """Reject tampered bindings and authority across raw, copied, constructed and registry inputs."""
    root, _ = _fixture(tmp_path)
    good = _valid(root)
    raw = _replace_binding(good.model_dump(mode="json"), path, replacement)
    copied = _replace_binding(good, path, replacement)
    _reject(raw)
    _reject(PluginPackageValidation.model_construct(**raw))
    _reject(copied)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-package-validation.v1", raw)
    assert PluginPackageValidation.model_validate(good) == good


def _replace_binding(value: Any, path: tuple[str | int, ...], replacement: object) -> Any:
    if not path:
        return replacement
    member, *tail = path
    if isinstance(value, BaseModel):
        assert isinstance(member, str)
        updated = _replace_binding(getattr(value, member), tuple(tail), replacement)
        return value.model_copy(update={member: updated})
    updated = _replace_binding(value[member], tuple(tail), replacement)
    return _replace_member(value, member, updated)


def _replace_member(value: Any, member: str | int, updated: object) -> Any:
    if isinstance(value, tuple):
        assert isinstance(member, int)
        items = list(value)
        items[member] = updated
        return tuple(items)
    value[member] = list(updated) if isinstance(updated, tuple) else updated
    return value


def test_extra_copied_members_and_closure_rejected(tmp_path: Path) -> None:
    """Reject extra copied fields, incomplete child files and unsorted capture records."""
    root, _ = _fixture(tmp_path)
    good = _valid(root)
    forged = good.files[0].model_copy(update={"undeclared": True})
    _reject(good.model_copy(update={"files": (forged, *good.files[1:])}))
    _reject(_replace_binding(good, ("skills", 0, "validation", "files"), ()))
    _reject(good.model_copy(update={"files": tuple(reversed(good.files))}))
    assert PluginPackageValidation.model_validate(good) == good


def test_ordinary_modes_bound_separately(tmp_path: Path) -> None:
    """Verify permission changes affect the mode digest while preserving the content candidate."""
    root, _ = _fixture(tmp_path)
    before = _valid(root)
    resource = root / "assets" / "icon.txt"
    resource.chmod(0o755)
    after = _valid(root)
    assert before.candidate == after.candidate
    assert before.mode_manifest_sha256 != after.mode_manifest_sha256
    assert next(item for item in after.files if item.path == "assets/icon.txt").permission_mode == 0o755


@pytest.mark.parametrize("kind", ["symlink", "credential", "fifo", "special_mode"])
def test_unsafe_resource_rejection_and_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    """Block unsafe files or modes and accept the plugin after removing the offending resource."""
    root, _ = _fixture(tmp_path)
    resource = root / "assets" / (".env" if kind == "credential" else "unsafe")
    _create_unsafe_resource(resource, kind, monkeypatch)
    assert validate_plugin_package(root, source_revision=REVISION).status == "blocked"
    monkeypatch.undo()
    resource.unlink()
    _valid(root)


def _create_unsafe_resource(resource: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if kind == "symlink":
        resource.symlink_to("icon.txt")
    elif kind == "fifo":
        os.mkfifo(resource)
    else:
        resource.write_text("Synthetic fixture", encoding="utf-8")
        if kind == "special_mode":
            _simulate_special_mode(monkeypatch)


def _simulate_special_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    original = plugin_capture._metadata

    def special_metadata(descriptor: int) -> tuple[int, ...]:
        """Simulate a setuid bit on a regular file."""
        value = original(descriptor)
        return (*value[:2], value[2] | 0o4000, *value[3:]) if stat.S_ISREG(value[2]) else value

    monkeypatch.setattr(plugin_capture, "_metadata", special_metadata)


def test_second_capture_observes_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject source changes observed during confirming capture and accept a stable retry."""
    root, _ = _fixture(tmp_path)
    with monkeypatch.context() as patched:
        _mutate_second_capture(root, patched)
        rejected = validate_plugin_package(root, source_revision=REVISION)
    assert rejected.status == "blocked" and rejected.findings[0].code == "plugin_source_changed"
    _valid(root)


def _mutate_second_capture(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = service.capture_plugin_source
    calls = count(1)

    def capture(path: Path) -> tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]:
        if next(calls) == 2:
            (root / "assets" / "icon.txt").write_text("changed", encoding="utf-8")
        return original(path)

    monkeypatch.setattr(service, "capture_plugin_source", capture)


def test_sparse_oversized_file_blocks_without_unbounded_read(tmp_path: Path) -> None:
    """Reject a sparse file beyond the per-file budget and accept its removal."""
    root, _ = _fixture(tmp_path)
    oversized = root / "assets" / "oversized.bin"
    with oversized.open("wb") as stream:
        stream.truncate(16 * 1024 * 1024 + 1)
    assert validate_plugin_package(root, source_revision=REVISION).status == "blocked"
    oversized.unlink()
    _valid(root)


def test_invalid_filename_rejects_and_recovers(tmp_path: Path) -> None:
    """Reject a nonportable resource path and accept the plugin after removing it."""
    root, _ = _fixture(tmp_path)
    resource = root / "assets" / "invalid\\path"
    resource.write_bytes(b"synthetic")
    assert validate_plugin_package(root, source_revision=REVISION).status == "blocked"
    resource.unlink()
    _valid(root)


@pytest.mark.parametrize("bound", ["MAX_FILES", "MAX_RESOURCES", "MAX_DEPTH", "MAX_TOTAL_BYTES", "MAX_FILE_BYTES"])
def test_capture_limits_reject_and_recover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
) -> None:
    """Enforce each capture budget and accept the fixture when normal limits are restored."""
    root, _ = _fixture(tmp_path)
    monkeypatch.setattr(plugin_capture, bound, 1)
    assert validate_plugin_package(root, source_revision=REVISION).status == "blocked"
    monkeypatch.undo()
    _valid(root)


def test_cli_policy_rejection_and_recovery(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify CLI metadata policy blockers, corrected-input success and absence of release authority."""
    root, payload = _fixture(tmp_path)
    command = ["validate-plugin", str(root), "--source-revision", REVISION, "--json", "--robot"]
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"
    policy_command = [*command, "--require-version", "--require-description"]
    assert main(policy_command) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    payload.update(version="1.0.0", description="Synthetic fixture.")
    _manifest(root, payload)
    assert main(policy_command) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "pass" and not result["release_ready"]


def test_failed_capture_retains_valid_policy_without_coercing_forged_policy(tmp_path: Path) -> None:
    """Retain valid policy on capture failure and reject copied policy with nonboolean values."""
    root, metadata = _fixture(tmp_path)
    policy = PluginValidationPolicy(require_version=True)
    (root / "plugin.json").write_text("{}", encoding="utf-8")
    rejected = validate_plugin_package(root, source_revision=REVISION, policy=policy)
    assert rejected.status == "blocked" and rejected.policy == policy
    _manifest(root, metadata)
    forged = policy.model_copy(update={"require_version": 1})
    assert validate_plugin_package(root, source_revision=REVISION, policy=forged).status == "blocked"
    _valid(root)


def test_invalid_revision_retains_valid_policy_before_source_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retain valid policy while rejecting the revision before source capture."""
    root, metadata = _fixture(tmp_path)
    metadata.update(version="1.0.0", description="Synthetic fixture.")
    _manifest(root, metadata)
    policy = PluginValidationPolicy(require_version=True, require_description=True)

    result = _validate_without_capture(root, policy, monkeypatch)
    assert result.status == "blocked" and result.policy == policy
    assert result.findings[0].code == "plugin_input_invalid"
    _assert_no_authority(result)
    recovered = validate_plugin_package(root, source_revision=REVISION, policy=policy)
    assert recovered.status == "pass" and recovered.policy == policy


def _validate_without_capture(
    root: Path, policy: PluginValidationPolicy, monkeypatch: pytest.MonkeyPatch
) -> PluginPackageValidation:
    def unexpected_capture(*args: object) -> None:
        pytest.fail("invalid source revision must fail before capture")

    with monkeypatch.context() as patch:
        patch.setattr(service, "capture_plugin_source", unexpected_capture)
        return validate_plugin_package(root, source_revision="invalid", policy=policy)


@pytest.mark.parametrize("flag", ["mutation_performed", "execution_authorized", "release_ready"])
def test_authority_flags_cannot_coerce_zero(tmp_path: Path, flag: str) -> None:
    """Reject integer zero in top-level and nested authority flags instead of coercing it to false."""
    root, _ = _fixture(tmp_path)
    value = _valid(root).model_dump(mode="json")
    value[flag] = 0
    _reject(value)
    value[flag] = False
    value["skills"][0]["validation"]["mutation_performed"] = 0
    _reject(value)
