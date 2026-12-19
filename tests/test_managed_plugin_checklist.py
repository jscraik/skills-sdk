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

import pytest

from scripts import check_managed_plugin
from skills_sdk.cli.main import main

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


@pytest.mark.parametrize(
    ("user_invoked", "implicit", "expected"), [(False, False, 1), (True, True, 1), (True, False, 0)]
)
def test_row_10_requires_matching_invocation_settings(
    tmp_path: Path, user_invoked: bool, implicit: bool, expected: int
) -> None:
    root = tmp_path / "invocation"
    shutil.copytree(TEMPLATE, root)
    (root / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    skill = root / "skills" / "example-skill"
    if user_invoked:
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        (skill / "SKILL.md").write_text(text.replace("metadata:", "disable-model-invocation: true\nmetadata:", 1))
    (skill / "agents").mkdir()
    (skill / "agents" / "openai.yaml").write_text(f"policy:\n  allow_implicit_invocation: {str(implicit).lower()}\n")
    assert [code for _, code, _ in _hygiene(root)] == ["invocation_settings_disagree"] * expected


def test_hygiene_check_reports_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_managed_plugin.main([str(TEMPLATE), "--json"]) == 2
    assert json.loads(capsys.readouterr().out) == [{"row": 9, "code": "licence_missing", "path": "plugin.json"}]


def _licensed_copy(tmp_path: Path) -> Path:
    root = tmp_path / "candidate"
    shutil.copytree(TEMPLATE, root)
    (root / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    return root


def _make_explicit_only(skill: Path) -> None:
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    explicit = text.replace("metadata:", "disable-model-invocation: true\nmetadata:", 1)
    (skill / "SKILL.md").write_text(explicit, encoding="utf-8")


def test_row_10_applies_the_codex_default_when_settings_are_absent(tmp_path: Path) -> None:
    root = _licensed_copy(tmp_path)
    _make_explicit_only(root / "skills" / "example-skill")
    assert _hygiene(root) == [(10, "invocation_settings_disagree", "skills/example-skill")]


@pytest.fixture
def explicit_only(tmp_path: Path) -> Path:
    """A skill that is explicit-only in both hosts, so row 10 agrees and only row 1 can block it."""
    root = _licensed_copy(tmp_path)
    skill = root / "skills" / "example-skill"
    _make_explicit_only(skill)
    (skill / "agents").mkdir()
    (skill / "agents" / "openai.yaml").write_text("policy:\n  allow_implicit_invocation: false\n", encoding="utf-8")
    return root


def test_explicit_only_skill_passes_row_10(explicit_only: Path) -> None:
    assert _hygiene(explicit_only) == []


def test_explicit_only_skill_is_blocked_by_row_1(explicit_only: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, result = _validate_plugin(explicit_only, capsys)
    findings = result["findings"]
    assert isinstance(findings, list)
    assert (code, [finding["code"] for finding in findings]) == (2, ["plugin_child_blocked"])


def test_explicit_only_skill_fails_on_unknown_frontmatter(
    explicit_only: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    skill = explicit_only / "skills" / "example-skill"
    code = main(["validate", str(skill), "--source-revision", REVISION, "--json"])
    codes = [finding["code"] for finding in json.loads(capsys.readouterr().out)["findings"]]
    assert (code, codes) == (2, ["unknown_frontmatter"])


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
    assert json.loads(capsys.readouterr().out) == [{"row": 1, "code": "manifest_unreadable", "path": "plugin.json"}]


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


GOOD_NOTE = "Read `references/guide.md` when the request names a migration; about 1,500 words; search by heading.\n"


def _with_reference(tmp_path: Path, note: str | None) -> Path:
    """A licensed copy with one reference file and, when given, one SKILL.md line about it."""
    root = _licensed_copy(tmp_path)
    skill = root / "skills" / "example-skill"
    (skill / "references").mkdir()
    (skill / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    if note is not None:
        with (skill / "SKILL.md").open("a", encoding="utf-8") as handle:
            handle.write(f"\n{note}")
    return root


def _row_11(root: Path) -> list[tuple[str, str]]:
    return [(code, path) for row, code, path in _hygiene(root) if row == 11]


GUIDE = "skills/example-skill/references/guide.md"


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        (GOOD_NOTE, []),
        (None, ["reference_unlinked"]),
        ("Read `references/guide.md`; about 1,500 words; search by heading.\n", ["reference_condition_missing"]),
        (
            "Read `references/guide.md` when the request names a migration; search by heading.\n",
            ["reference_size_missing"],
        ),
        (
            "Read `references/guide.md` when the request names a migration; about 1,500 words.\n",
            ["reference_read_mode_missing"],
        ),
        (
            "See `references/guide.md`.\n",
            ["reference_condition_missing", "reference_size_missing", "reference_read_mode_missing"],
        ),
        ("Read `references/guide.md` when needed; ~5,000 tokens; read once in full.\n", []),
    ],
)
def test_row_11_requires_a_reading_note_on_every_reference(
    tmp_path: Path, note: str | None, expected: list[str]
) -> None:
    assert _row_11(_with_reference(tmp_path, note)) == [(code, GUIDE) for code in expected]


def test_row_11_ignores_a_skill_without_references(tmp_path: Path) -> None:
    assert _row_11(_licensed_copy(tmp_path)) == []


def test_row_11_checks_nested_reference_files(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, GOOD_NOTE)
    nested = root / "skills" / "example-skill" / "references" / "deep"
    nested.mkdir()
    (nested / "more.md").write_text("# More\n", encoding="utf-8")
    assert _row_11(root) == [("reference_unlinked", "skills/example-skill/references/deep/more.md")]


def _add_reference_note(root: Path, lines: list[str]) -> None:
    with (root / "skills" / "example-skill" / "SKILL.md").open("a", encoding="utf-8") as handle:
        handle.write("\n" + "\n".join(lines) + "\n")


def test_row_11_does_not_credit_a_longer_path_to_a_shorter_one(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, "Read `references/guide.md.bak` when migrating; about 1,500 words; read once.\n")
    (root / "skills" / "example-skill" / "references" / "guide.md.bak").write_text("# Old\n", encoding="utf-8")
    assert _row_11(root) == [("reference_unlinked", GUIDE)]


def test_row_11_needs_the_whole_note_on_one_line(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, None)
    _add_reference_note(
        root,
        [
            "Read `references/guide.md` when migrating.",
            "`references/guide.md` is about 1,500 words.",
            "`references/guide.md`: search by heading.",
        ],
    )
    assert _row_11(root) == [("reference_size_missing", GUIDE), ("reference_read_mode_missing", GUIDE)]


def test_row_11_accepts_a_complete_second_line(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, "Read `references/guide.md`.\n")
    _add_reference_note(root, [GOOD_NOTE.strip()])
    assert _row_11(root) == []


def test_row_11_accepts_a_markdown_link_with_ordinary_wording(tmp_path: Path) -> None:
    note = "[Guide](references/guide.md): for migration requests; about 1,500 words; read the entire file.\n"
    assert _row_11(_with_reference(tmp_path, note)) == []


def test_row_11_reports_a_reference_folder_it_cannot_list(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, GOOD_NOTE)
    folder = root / "skills" / "example-skill" / "references"
    folder.chmod(0)
    try:
        if os.access(folder, os.R_OK):
            pytest.skip("permissions are not enforced for this user")
        assert _row_11(root) == [("reference_dir_unreadable", "skills/example-skill/references")]
    finally:
        folder.chmod(0o755)


def test_row_11_reports_a_skill_file_it_cannot_read(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, None)
    (root / "skills" / "example-skill" / "SKILL.md").write_bytes(b"\xff\xfe not utf-8")
    assert _row_11(root) == [("skill_unreadable", "skills/example-skill/SKILL.md")]


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("Read `references/guide.md`; about 1,500 words; read once.\n", ["reference_condition_missing"]),
        ("Read `references/guide.md`; about 1,500 words; read once in full.\n", ["reference_condition_missing"]),
        ("Read `references/guide.md` once migration begins; about 1,500 words; read in full.\n", []),
    ],
)
def test_row_11_does_not_take_read_once_for_a_reading_condition(tmp_path: Path, note: str, expected: list[str]) -> None:
    assert _row_11(_with_reference(tmp_path, note)) == [(code, GUIDE) for code in expected]


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("Read `references/guide.md`; about 1,500 words; read once carefully.\n", ["reference_condition_missing"]),
        ("Read `references/guide.md`; about 1,500 words; read once completely.\n", ["reference_condition_missing"]),
        (
            "Read `references/guide.md`; about 1,500 words; read once carefully and take notes.\n",
            ["reference_condition_missing"],
        ),
        (
            "Read `references/guide.md`; about 1,500 words; search by heading; formatting notes.\n",
            ["reference_condition_missing"],
        ),
        (
            "Read `references/guide.md` when migrating; about 1,500 words; scanner settings.\n",
            ["reference_read_mode_missing"],
        ),
        ("Read references/guide.md once migration begins; about 1,500 words; read in full.\n", []),
        ("Read `references/guide.md`; about 1,500 words; search for headings.\n", ["reference_condition_missing"]),
        ("Read `references/guide.md` for migration; about 1,500 words; search for headings.\n", []),
        (
            "Read `references/guide.md` when migrating; about 1,500 words; read only if needed.\n",
            ["reference_read_mode_missing"],
        ),
        ("Read `references/guide.md` when migrating; about 1,500 words; read only the relevant section.\n", []),
        (
            "Read references/guide.md once carefully and take notes; about 1,500 words; read in full.\n",
            ["reference_condition_missing"],
        ),
        ("Read references/guide.md once; about 1,500 words; read in full.\n", ["reference_condition_missing"]),
        ("Read `references/guide.md` once fully automated checks pass; about 1,500 words; read in full.\n", []),
        ("Read `references/guide.md` once migration begins; about 1,500 words; read once in full.\n", []),
    ],
)
def test_row_11_matches_whole_words_and_real_once_clauses(tmp_path: Path, note: str, expected: list[str]) -> None:
    assert _row_11(_with_reference(tmp_path, note)) == [(code, GUIDE) for code in expected]


def test_row_11_ignores_a_condition_word_in_the_file_name(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, "Read `references/when.md`; about 1,500 words; read in full.\n")
    skill = root / "skills" / "example-skill"
    (skill / "references" / "guide.md").rename(skill / "references" / "when.md")
    assert _row_11(root) == [("reference_condition_missing", "skills/example-skill/references/when.md")]
