"""Verify the explicit developer profile through the installed CLI entry point."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skills_sdk.cli.main import main
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI

AUTHOR = {"name": "Example Publisher", "email": "team@example.com", "url": "https://example.com"}
CATEGORY = "Developer Tools"
INTERFACE = {"developerName": AUTHOR["name"], "websiteURL": AUTHOR["url"], "category": CATEGORY}
OVERLAY = ".codex-plugin/plugin.json"


def _write_manifest(root: Path, path: str, manifest: dict[str, object]) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest), encoding="utf-8")


def _portable(**fields: object) -> dict[str, object]:
    return {"$schema": PLUGIN_SCHEMA_URI, "name": "example", "author": AUTHOR, **fields}


def _arguments(root: Path, package_format: str, category: str | None = CATEGORY) -> list[str]:
    arguments = ["check-developer-metadata", str(root.resolve()), "--format", package_format]
    arguments.extend(["--author", AUTHOR["name"], "--email", AUTHOR["email"], "--url", AUTHOR["url"]])
    if category is not None:
        arguments.extend(["--category", category])
    return arguments


def _skill(root: Path, **fields: str) -> Path:
    source = root / "SKILL.md"
    lines = ["---", "name: example", "description: Check developer metadata.", "metadata:"]
    lines.extend(f"  {key}: {json.dumps(value)}" for key, value in fields.items())
    source.write_text("\n".join([*lines, "---", "", "# Example", ""]), encoding="utf-8")
    return source


def _skill_metadata() -> dict[str, str]:
    return {"author": AUTHOR["name"], "email": AUTHOR["email"], "url": AUTHOR["url"], "category": CATEGORY}


def test_original_skill_passes_without_mutation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = _skill(tmp_path, **_skill_metadata())
    before = source.read_bytes()
    assert main(_arguments(tmp_path, "skill")) == 0
    assert capsys.readouterr().out == "check-developer-metadata: pass\n"
    assert source.read_bytes() == before


@pytest.mark.parametrize("key", ["author", "email", "url", "category"])
def test_skill_requires_profile_fields(tmp_path: Path, capsys: pytest.CaptureFixture[str], key: str) -> None:
    metadata = _skill_metadata()
    del metadata[key]
    _skill(tmp_path, **metadata)
    assert main(_arguments(tmp_path, "skill")) == 2
    assert f"SKILL.md metadata.{key}: required" in capsys.readouterr().out


def test_skill_checks_category_against_package_expectation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _skill(tmp_path, **_skill_metadata())
    assert main(_arguments(tmp_path, "skill", "Productivity")) == 2
    assert "metadata.category: mismatch" in capsys.readouterr().out


def test_skill_requires_expected_category(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _skill(tmp_path, **_skill_metadata())
    assert main(_arguments(tmp_path, "skill", None)) == 2
    assert "an expected category is required" in capsys.readouterr().out


def test_portable_plugin_has_no_category_field(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_manifest(tmp_path, "plugin.json", _portable())
    assert main(_arguments(tmp_path, "agent-plugin", None)) == 0
    assert "category: not supported by the portable plugin manifest" in capsys.readouterr().out


def test_wrong_author_blocks_without_echoing_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_manifest(tmp_path, "plugin.json", _portable(author={**AUTHOR, "email": "wrong@example.com"}))
    assert main(_arguments(tmp_path, "agent-plugin", None)) == 2
    out = capsys.readouterr().out
    assert "plugin.json author.email: mismatch" in out
    assert "wrong@example.com" not in out


@pytest.mark.parametrize("layout", ["inline", "compatibility", "codex"])
def test_openai_uses_the_effective_manifest(tmp_path: Path, layout: str) -> None:
    if layout == "inline":
        _write_manifest(tmp_path, "plugin.json", _portable(extensions={"com.openai": {"interface": INTERFACE}}))
        _write_manifest(tmp_path, OVERLAY, {"author": {}, "interface": {}})
    elif layout == "compatibility":
        _write_manifest(tmp_path, "plugin.json", _portable())
        _write_manifest(tmp_path, OVERLAY, {"author": {}, "interface": INTERFACE})
    else:
        _write_manifest(tmp_path, OVERLAY, {"author": AUTHOR, "interface": INTERFACE})
    assert main(_arguments(tmp_path, "openai-plugin")) == 0


def test_overlay_does_not_supply_missing_inline_category(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    listing = {"developerName": AUTHOR["name"], "websiteURL": AUTHOR["url"]}
    _write_manifest(tmp_path, "plugin.json", _portable(extensions={"com.openai": {"interface": listing}}))
    _write_manifest(tmp_path, OVERLAY, {"interface": INTERFACE})
    assert main(_arguments(tmp_path, "openai-plugin")) == 2
    assert "plugin.json extensions.com.openai.interface.category: required" in capsys.readouterr().out


def test_openai_target_requires_listing_metadata(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_manifest(tmp_path, "plugin.json", _portable())
    assert main(_arguments(tmp_path, "openai-plugin")) == 2
    assert f"{OVERLAY}: required" in capsys.readouterr().out


def test_codex_listing_checks_developer_website_and_category(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_manifest(tmp_path, OVERLAY, {"author": AUTHOR, "interface": {"category": "Productivity"}})
    assert main(_arguments(tmp_path, "openai-plugin")) == 2
    output = capsys.readouterr().out
    assert "interface.developerName: required" in output
    assert "interface.websiteURL: required" in output
    assert "interface.category: mismatch" in output


def test_invalid_root_is_not_replaced_by_compatibility_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "plugin.json").write_text('{"name":"example","name":"duplicate"}', encoding="utf-8")
    _write_manifest(tmp_path, OVERLAY, {"author": AUTHOR, "interface": INTERFACE})
    assert main(_arguments(tmp_path, "openai-plugin")) == 2
    assert "plugin.json: invalid" in capsys.readouterr().out


def test_metadata_never_follows_symlinked_overlay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_manifest(tmp_path, "separate/plugin.json", {"author": AUTHOR, "interface": INTERFACE})
    (tmp_path / ".codex-plugin").symlink_to(tmp_path / "separate", target_is_directory=True)
    assert main(_arguments(tmp_path, "openai-plugin")) == 2
    assert f"{OVERLAY}: unreadable" in capsys.readouterr().out


@pytest.mark.parametrize(
    "source",
    [
        "---\nname: example\n",
        "---\nname: example\nmetadata: [\n---\n",
        "---\nname: example\nmetadata:\n  author: first\n  author: second\n---\n",
    ],
    ids=["unclosed", "syntax-error", "duplicate-key"],
)
def test_invalid_skill_frontmatter_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], source: str
) -> None:
    (tmp_path / "SKILL.md").write_text(source, encoding="utf-8")
    assert main(_arguments(tmp_path, "skill")) == 2
    output = capsys.readouterr()
    assert output.out == "check-developer-metadata: blocked\n  SKILL.md: invalid\n"
    assert output.err == ""


def test_frontmatter_conversion_overflow_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def overflow(_source: str) -> None:
        raise OverflowError("synthetic parser diagnostic")

    _skill(tmp_path, **_skill_metadata())
    monkeypatch.setattr("skills_sdk.validation.developer_metadata.read_frontmatter", overflow)
    assert main(_arguments(tmp_path, "skill")) == 2
    output = capsys.readouterr()
    assert output.out == "check-developer-metadata: blocked\n  SKILL.md: invalid\n"
    assert output.err == ""


def test_ordinary_validation_does_not_apply_developer_profile(tmp_path: Path) -> None:
    chosen = tmp_path / "example"
    chosen.mkdir()
    _skill(chosen, author="Another author")
    assert main(["validate", str(chosen.resolve()), "--source-revision", "1" * 40]) == 0
