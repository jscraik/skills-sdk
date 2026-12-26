"""Run the SDK rows of the managed plugin checklist against the template and a known-bad plugin.

The known-bad plugin reproduces manifest-level defects found on 18 December 2026 in a
private plugin candidate. Only the defect shapes are reproduced; no private content is.
Rerun this module whenever the SOP checklist or the commands it names change.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import check_managed_plugin
from skills_sdk.cli.main import main
from skills_sdk.host.invocation import prepare_invocation

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "examples" / "managed-plugin-template"
REVISION = "1" * 40
PROFILE = ["--author", "Jamie Scott Craik", "--email", "jscraik@brainwav.io", "--url", "https://jscraik.com"]
CATEGORY = ["--category", "Developer Tools"]


def _validate_plugin(root: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, object]]:
    arguments = ["validate-plugin", str(root), "--source-revision", REVISION]
    code = main([*arguments, "--require-version", "--require-description", "--json", "--robot"])
    return code, json.loads(capsys.readouterr().out)


def _metadata(root: Path, package_format: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(["check-developer-metadata", str(root), "--format", package_format, *PROFILE, *CATEGORY])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _skill_dirs(root: Path) -> list[Path]:
    return sorted(path for path in (root / "skills").iterdir() if path.is_dir())


def _break_manifest(root: Path) -> dict[str, object]:
    """Drop the schema, author contact fields and listing website and icons."""
    manifest = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    del manifest["$schema"]
    manifest["author"] = {"name": "Jamie Scott Craik"}
    interface = manifest["extensions"]["com.openai"]["interface"]
    for field in ("websiteURL", "logo", "composerIcon"):
        del interface[field]
    (root / "plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return interface


def _strip_skill_metadata(root: Path) -> None:
    skill = root / "skills" / "example-skill" / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    start = text.index("metadata:\n")
    skill.write_text(text[:start] + text[text.index("---\n", start) :], encoding="utf-8")


def _add_manual_row_defects(root: Path, interface: dict[str, object]) -> None:
    """Rows 2 and 8 are manual; keep their defects present so a reviewer can practise on them."""
    (root / ".codex-plugin").mkdir()
    (root / ".codex-plugin" / "plugin.json").write_text(json.dumps({"interface": interface}), encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_placeholder.py").write_text('"""Maintenance file in the payload."""\n', encoding="utf-8")


@pytest.fixture
def known_bad(tmp_path: Path) -> Path:
    """Copy the template, then apply the defects the checklist must catch."""
    root = tmp_path / "known-bad"
    shutil.copytree(TEMPLATE, root)
    interface = _break_manifest(root)
    _strip_skill_metadata(root)
    _add_manual_row_defects(root, interface)
    return root


def test_template_passes_row_1_manifest_and_layout(capsys: pytest.CaptureFixture[str]) -> None:
    code, result = _validate_plugin(TEMPLATE, capsys)
    assert (code, result["status"], result["findings"]) == (0, "pass", [])


def test_template_passes_row_3_plugin_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    assert _metadata(TEMPLATE, "openai-plugin", capsys)[0] == 0


def test_template_passes_row_4_skill_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    skills = _skill_dirs(TEMPLATE)
    assert skills
    assert [_metadata(skill, "skill", capsys)[0] for skill in skills] == [0] * len(skills)


def test_template_declares_icon_fields_for_row_5() -> None:
    manifest = json.loads((TEMPLATE / "plugin.json").read_text(encoding="utf-8"))
    interface = manifest["extensions"]["com.openai"]["interface"]
    assert {"logo", "composerIcon"} <= set(interface)
    # The template ships no artwork: row 5 must fail until approved artwork is added.
    assert not (TEMPLATE / "assets").exists()


def test_known_bad_blocks_row_1_on_missing_schema(known_bad: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, result = _validate_plugin(known_bad, capsys)
    assert code == 2
    assert result["status"] == "blocked"
    findings = result["findings"]
    assert isinstance(findings, list)
    assert [finding["code"] for finding in findings] == ["plugin_input_invalid"]


def test_known_bad_row_3_hides_metadata_gaps_behind_invalid_manifest(
    known_bad: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, output = _metadata(known_bad, "openai-plugin", capsys)
    assert code == 2
    assert "plugin.json: invalid" in output


def test_known_bad_row_3_reports_each_missing_field_once_schema_is_fixed(
    known_bad: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = json.loads((known_bad / "plugin.json").read_text(encoding="utf-8"))
    manifest = {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", **manifest}
    (known_bad / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    code, output = _metadata(known_bad, "openai-plugin", capsys)
    assert code == 2
    for field in ("author.email", "author.url", "extensions.com.openai.interface.websiteURL"):
        assert f"plugin.json {field}: required" in output


def test_known_bad_blocks_row_4_on_missing_skill_metadata(known_bad: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, output = _metadata(known_bad / "skills" / "example-skill", "skill", capsys)
    assert code == 2
    for field in ("author", "email", "url", "category"):
        assert f"SKILL.md metadata.{field}: required" in output


def _hygiene(root: Path) -> list[tuple[int, str, str]]:
    return [(finding.row, finding.code, finding.path) for finding in check_managed_plugin.check(root)]


def test_template_fails_only_row_9_until_a_licence_is_chosen() -> None:
    assert _hygiene(TEMPLATE) == [(9, "licence_missing", "plugin.json")]


def test_known_bad_reports_duplicate_listing_and_maintenance_payload(known_bad: Path) -> None:
    assert _hygiene(known_bad) == [
        (2, "duplicate_listing_manifest", ".codex-plugin/plugin.json"),
        (8, "maintenance_file_in_payload", "tests"),
        (9, "licence_missing", "plugin.json"),
    ]


def test_licence_file_clears_row_9(tmp_path: Path) -> None:
    root = tmp_path / "licensed"
    shutil.copytree(TEMPLATE, root)
    (root / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    assert _hygiene(root) == []


def _declare(skill: Path, mode: str | None, claude: bool, implicit: bool | None) -> None:
    """Write the single field and each host setting independently, so a test can make them disagree."""
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    field = f'  invocation: "{mode}"\n' if mode is not None else ""
    text = text.replace('  invocation: "implicit"\n', field, 1)
    if claude:
        text = text.replace("metadata:", "disable-model-invocation: true\nmetadata:", 1)
    (skill / "SKILL.md").write_text(text, encoding="utf-8")
    if implicit is not None:
        (skill / "agents").mkdir()
        (skill / "agents" / "openai.yaml").write_text(
            f"policy:\n  allow_implicit_invocation: {str(implicit).lower()}\n"
        )


@pytest.mark.parametrize(
    ("mode", "claude", "implicit", "expected"),
    [
        (None, False, None, []),
        ("implicit", False, True, []),
        ("explicit", True, False, []),
        ("explicit", False, False, ["invocation_claude_disagrees"]),
        ("explicit", True, True, ["invocation_codex_disagrees"]),
        ("explicit", False, None, ["invocation_claude_disagrees", "invocation_codex_disagrees"]),
        ("implicit", True, True, ["invocation_claude_disagrees"]),
        (None, False, False, ["invocation_codex_disagrees"]),
        (None, True, None, ["invocation_claude_disagrees"]),
    ],
)
def test_row_10_compares_each_host_setting_with_the_field(
    tmp_path: Path, mode: str | None, claude: bool, implicit: bool | None, expected: list[str]
) -> None:
    root = _licensed_copy(tmp_path)
    _declare(root / "skills" / "example-skill", mode, claude, implicit)
    assert [code for _, code, _ in _hygiene(root)] == expected


_VERDICT = "check-managed-plugin: {} (checked rows 2, 8, 9, 10 and 11; this script does not validate any other row)"


def test_verdict_line_names_the_rows_it_checked(capsys: pytest.CaptureFixture[str]) -> None:
    """A pass must say which rows it covers, so a checkout that checks fewer rows cannot read as a full pass."""
    assert check_managed_plugin.main([str(TEMPLATE)]) == 2
    verdict = capsys.readouterr().err.strip()
    assert verdict == _VERDICT.format("blocked")


def test_verdict_line_names_the_rows_on_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_managed_plugin.main([str(_licensed_copy(tmp_path))]) == 0
    verdict = capsys.readouterr().err.strip()
    assert verdict == _VERDICT.format("pass")


def test_missing_check_never_counts_as_a_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check_managed_plugin, "check_rows", lambda _: {2: [], 8: [], 9: [], 10: []})
    assert check_managed_plugin.main([str(tmp_path), "--json"]) == 2
    output = capsys.readouterr()
    assert json.loads(output.out) == []
    assert "blocked (checked rows 2, 8, 9 and 10;" in output.err


def test_authoring_plugin_passes_mechanical_checks() -> None:
    assert check_managed_plugin.check(ROOT / "plugins" / "skills-sdk-authoring") == []


def test_usage_error_has_no_candidate_verdict(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        check_managed_plugin.main(["--json"])
    assert error.value.code == 2
    report = capsys.readouterr()
    assert report.out == ""
    assert "checked rows" not in report.err


def test_bad_manifest_preserves_independent_findings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _licensed_copy(tmp_path)
    (root / "plugin.json").write_text("{", encoding="utf-8")
    (root / "tests").mkdir()
    assert check_managed_plugin.main([str(root), "--json"]) == 2
    report = capsys.readouterr()
    assert [(item["row"], item["code"]) for item in json.loads(report.out)] == [
        (1, "manifest_unreadable"),
        (8, "maintenance_file_in_payload"),
    ]
    assert "checked rows 8, 9, 10 and 11" in report.err


def test_hygiene_check_reports_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_managed_plugin.main([str(TEMPLATE), "--json"]) == 2
    assert json.loads(capsys.readouterr().out) == [{"row": 9, "code": "licence_missing", "path": "plugin.json"}]


def _licensed_copy(tmp_path: Path) -> Path:
    root = tmp_path / "candidate"
    shutil.copytree(TEMPLATE, root)
    (root / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    return root


@pytest.fixture
def explicit_only(tmp_path: Path) -> Path:
    """A skill declared explicit-only and prepared for both hosts through the SDK."""
    root = _licensed_copy(tmp_path)
    skill = root / "skills" / "example-skill"
    _declare(skill, "explicit", False, None)
    prepare_invocation(skill, apply=True)
    return root


def test_explicit_only_skill_passes_row_10(explicit_only: Path) -> None:
    assert _hygiene(explicit_only) == []


def test_explicit_only_skill_is_no_longer_blocked_by_row_1(
    explicit_only: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, result = _validate_plugin(explicit_only, capsys)
    assert (code, result["findings"]) == (0, [])


def test_explicit_only_skill_validates_standalone(explicit_only: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skill = explicit_only / "skills" / "example-skill"
    code = main(["validate", str(skill), "--source-revision", REVISION, "--json"])
    assert (code, json.loads(capsys.readouterr().out)["findings"]) == (0, [])


def test_malformed_host_settings_keep_other_findings(tmp_path: Path) -> None:
    root = tmp_path / "malformed"
    shutil.copytree(TEMPLATE, root)
    skill = root / "skills" / "example-skill"
    (skill / "agents").mkdir()
    (skill / "agents" / "openai.yaml").write_text("policy: [unterminated\n", encoding="utf-8")
    assert _hygiene(root) == [
        (9, "licence_missing", "plugin.json"),
        (10, "invocation_settings_invalid", "skills/example-skill/agents/openai.yaml"),
    ]


def test_unreadable_manifest_is_a_located_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _licensed_copy(tmp_path)
    (root / "plugin.json").write_text("[]", encoding="utf-8")
    assert check_managed_plugin.main([str(root), "--json"]) == 2
    report = capsys.readouterr()
    assert json.loads(report.out) == [{"row": 1, "code": "manifest_unreadable", "path": "plugin.json"}]
    assert report.err.strip() == (
        "check-managed-plugin: blocked (checked rows 8, 9, 10 and 11; this script does not validate any other row)"
    )


def test_active_fallback_manifest_is_not_a_duplicate(tmp_path: Path) -> None:
    root = _licensed_copy(tmp_path)
    manifest = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    manifest["extensions"]["com.openai"] = False
    (root / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / ".codex-plugin").mkdir()
    (root / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    assert _hygiene(root) == []


@pytest.mark.parametrize(
    ("declared", "file_name", "content", "expected"),
    [("  ", None, "", 1), (None, "LICENCE.txt", "Licence text\n", 0), (None, "LICENSE", " \n", 1)],
)
def test_row_9_needs_a_substantive_licence(
    tmp_path: Path, declared: str | None, file_name: str | None, content: str, expected: int
) -> None:
    root = tmp_path / "licence"
    shutil.copytree(TEMPLATE, root)
    if declared is not None:
        manifest = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
        (root / "plugin.json").write_text(json.dumps({**manifest, "license": declared}), encoding="utf-8")
    if file_name is not None:
        (root / file_name).write_text(content, encoding="utf-8")
    assert _hygiene(root) == [(9, "licence_missing", "plugin.json")] * expected


def test_row_8_finds_nested_maintenance_folders(tmp_path: Path) -> None:
    root = _licensed_copy(tmp_path)
    nested = root / "skills" / "example-skill" / "scripts" / "tests"
    nested.mkdir(parents=True)
    (nested / "test_helper.py").write_text("", encoding="utf-8")
    assert _hygiene(root) == [(8, "maintenance_file_in_payload", "skills/example-skill/scripts/tests")]


def test_row_8_reports_unreadable_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _licensed_copy(tmp_path)
    payload = root / "assets" / "unreadable"
    payload.mkdir(parents=True, exist_ok=True)
    scandir = os.scandir
    denied = Mock(side_effect=PermissionError(13, "Permission denied", str(payload)))
    monkeypatch.setattr(os, "scandir", lambda path: denied(path) if path == str(payload) else scandir(path))
    assert _hygiene(root) == [(8, "maintenance_payload_unreadable", "assets/unreadable")]
    denied.assert_called_once_with(str(payload))


def test_row_8_leaves_version_control_to_the_archive_check(tmp_path: Path) -> None:
    root = _licensed_copy(tmp_path)
    (root / ".git" / "tests").mkdir(parents=True)
    assert _hygiene(root) == []


@pytest.mark.parametrize("frontmatter", ["---\nname: [unclosed\n---\n", "---\nname: example-skill\n"])
def test_row_10_reports_unreadable_skill_frontmatter(tmp_path: Path, frontmatter: str) -> None:
    root = _licensed_copy(tmp_path)
    (root / "skills" / "example-skill" / "SKILL.md").write_text(frontmatter, encoding="utf-8")
    assert _hygiene(root) == [(10, "skill_frontmatter_invalid", "skills/example-skill/SKILL.md")]


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ("interface: {}\n", []),
        ("", []),
        ("# comment only\n", []),
        ("null\n", ["invocation_settings_invalid"]),
        ("~\n", ["invocation_settings_invalid"]),
        ("---\n", ["invocation_settings_invalid"]),
        ("false\n", ["invocation_settings_invalid"]),
        ("[]\n", ["invocation_settings_invalid"]),
        ("0\n", ["invocation_settings_invalid"]),
        ('""\n', ["invocation_settings_invalid"]),
        ("policy: false\n", ["invocation_settings_invalid"]),
        ("policy: []\n", ["invocation_settings_invalid"]),
        ("policy:\n", ["invocation_settings_invalid"]),
        ("policy:\n  allow_implicit_invocation: maybe\n", ["invocation_settings_invalid"]),
    ],
)
def test_row_10_rejects_a_present_policy_that_is_not_a_mapping(
    tmp_path: Path, settings: str, expected: list[str]
) -> None:
    root = _licensed_copy(tmp_path)
    agents = root / "skills" / "example-skill" / "agents"
    agents.mkdir()
    (agents / "openai.yaml").write_text(settings, encoding="utf-8")
    assert [code for _, code, _ in _hygiene(root)] == expected
