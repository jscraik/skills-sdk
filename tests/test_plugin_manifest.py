"""Verify plugin manifest parsing, settings selection and policy recovery."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import pytest
from test_plugin_package import REVISION, _fixture, _manifest, _valid

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI, PluginValidationPolicy, PortablePluginManifest
from skills_sdk.validation.plugin_package import validate_plugin_package


def test_optional_metadata_and_explicit_release_policy_recovery(tmp_path: Path) -> None:
    """Require optional metadata only under explicit policy and accept corrected input."""
    root, payload = _fixture(tmp_path)
    _valid(root)
    policy = PluginValidationPolicy(require_version=True, require_description=True)
    rejected = validate_plugin_package(root, source_revision=REVISION, policy=policy)
    assert rejected.status == "blocked"
    assert {item.code for item in rejected.findings} == {
        "sdk_plugin_version_required",
        "sdk_plugin_description_required",
    }
    payload.update(version="1.0.0", description="Synthetic release fixture.")
    _manifest(root, payload)
    recovered = validate_plugin_package(root, source_revision=REVISION, policy=policy)
    assert recovered.status == "pass" and recovered.policy == policy


@pytest.mark.parametrize(
    "payload",
    [
        b"{}",
        b"[]",
        b"\xff",
        b'{"$schema":"wrong","name":"fixture"}',
        b'{"$schema":"' + PLUGIN_SCHEMA_URI.encode() + b'","name":"fixture","name":"other"}',
        b'{"$schema":"' + PLUGIN_SCHEMA_URI.encode() + b'","name":"fixture","unknown":NaN}',
        b"[" * 1000 + b"0" + b"]" * 1000,
    ],
)
def test_malformed_root_rejection_and_recovery(tmp_path: Path, payload: bytes) -> None:
    """Block malformed root manifests and accept restored valid metadata."""
    root, metadata = _fixture(tmp_path)
    (root / "plugin.json").write_bytes(payload)
    result = validate_plugin_package(root, source_revision=REVISION)
    assert result.status == "blocked" and result.findings[0].code == "plugin_input_invalid"
    _manifest(root, metadata)
    _valid(root)


def test_unknown_metadata_extensions_and_mcp_are_not_clearance(tmp_path: Path) -> None:
    """Verify ignored metadata and unassessed MCP content produce warnings without authority."""
    root, metadata = _fixture(tmp_path)
    metadata.update(unknown={"ignored": True}, extensions="not-an-object")
    _manifest(root, metadata)
    (root / "mcp.json").write_text("not configuration proof", encoding="utf-8")
    result = _valid(root)
    assert {item.code for item in result.findings} == {
        "plugin_unknown_fields_ignored",
        "plugin_extensions_ignored",
        "plugin_mcp_not_assessed",
    }
    assert result.manifest is not None and result.manifest.openai_settings_source == "none"
    assert not result.execution_authorized and not result.release_ready


def test_openai_selection_replaces_overlay_without_merging(tmp_path: Path) -> None:
    """Verify inline settings replace fallback settings and their digest ignores key order."""
    root, metadata = _fixture(tmp_path)
    fallback = {"fallback": True}
    overlay = _write_overlay(root, json.dumps(fallback))
    _assert_settings(root, "compatibility", dict(fallback))
    inline = {"notAdapterValidated": {"second": 2, "first": 1}}
    metadata["extensions"] = {"com.openai": inline}
    _manifest(root, metadata)
    overlay.write_text("malformed unused fallback", encoding="utf-8")
    result = _assert_settings(root, "inline", dict(inline))
    assert not _valid(root).execution_authorized
    metadata["extensions"] = {"com.openai": {"notAdapterValidated": {"first": 1, "second": 2}}}
    _manifest(root, metadata)
    assert _valid(root).manifest == _updated_root_digest(result, root)


def _updated_root_digest(manifest: PortablePluginManifest, root: Path) -> PortablePluginManifest:
    digest = hashlib.sha256((root / "plugin.json").read_bytes()).hexdigest()
    return manifest.model_copy(update={"source_sha256": digest})


def _write_overlay(root: Path, text: str) -> Path:
    overlay = root / ".codex-plugin" / "plugin.json"
    overlay.parent.mkdir()
    overlay.write_text(text, encoding="utf-8")
    return overlay


def _assert_settings(
    root: Path, source: Literal["inline", "compatibility"], expected: dict[str, object]
) -> PortablePluginManifest:
    manifest = _valid(root).manifest
    assert manifest is not None and manifest.openai_settings_source == source
    assert manifest.openai_settings_sha256 == canonical_json_sha256(expected)
    return manifest


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", None),
        ("version", 1),
        ("description", None),
        ("description", []),
        ("homepage", None),
        ("homepage", {}),
        ("repository", None),
        ("repository", 3),
        ("license", None),
        ("license", False),
        ("author", None),
        ("author", "name"),
        ("author", {"name": "Synthetic", "unknown": True}),
        ("author", {"email": []}),
        ("keywords", None),
        ("keywords", "one"),
        ("keywords", ["one", 2]),
    ],
)
def test_known_metadata_wrong_types_reject_and_recover(tmp_path: Path, field: str, value: object) -> None:
    """Block wrongly typed known fields and accept the manifest after removing them."""
    root, payload = _fixture(tmp_path)
    payload[field] = value
    _manifest(root, payload)
    assert validate_plugin_package(root, source_revision=REVISION).status == "blocked"
    del payload[field]
    _manifest(root, payload)
    _valid(root)


@pytest.mark.parametrize("name", ["UPPER", "unicode-é", "two--parts", "two..parts", "-edge", "edge.", ""])
def test_invalid_names_reject_and_recover(tmp_path: Path, name: str) -> None:
    """Reject nonportable plugin names and accept a valid name after correction."""
    root, payload = _fixture(tmp_path)
    payload["name"] = name
    _manifest(root, payload)
    assert validate_plugin_package(root, source_revision=REVISION).status == "blocked"
    payload["name"] = "fixture-.plugin"
    _manifest(root, payload)
    _valid(root)


def test_openai_empty_inline_and_nonobject_fallback_selection(tmp_path: Path) -> None:
    root, payload = _fixture(tmp_path)
    overlay = _write_overlay(root, "malformed unused fallback")
    payload["extensions"] = {"com.openai": {}, "opaque.namespace": [1, 2]}
    _manifest(root, payload)
    _assert_settings(root, "inline", {})
    fallback = {"opaque": {"nested": True}}
    overlay.write_text(json.dumps(fallback), encoding="utf-8")
    payload["extensions"] = {"com.openai": False, "opaque.namespace": None}
    _manifest(root, payload)
    _assert_settings(root, "compatibility", dict(fallback))
    overlay.write_text("malformed selected fallback", encoding="utf-8")
    assert validate_plugin_package(root, source_revision=REVISION).status == "blocked"
    overlay.write_text(json.dumps(fallback), encoding="utf-8")
    _valid(root)
