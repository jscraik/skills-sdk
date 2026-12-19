"""One host-neutral invocation field, translated into the Claude and Codex settings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from skills_sdk.cli.main import main
from skills_sdk.host.invocation import (
    HostSettings,
    InvocationError,
    declared_mode,
    invocation_findings,
    prepare_invocation,
    read_host_settings,
    settings_for,
    translate_invocation,
)
from skills_sdk.validation.skill_ir import read_frontmatter

REVISION = "1" * 40
SKILL_TEXT = (
    '---\nname: demo-skill\ndescription: "Use for demos. Not for real work."\n{extra}---\n\n# Demo\n\nBody text.\n'
)
EXPLICIT = HostSettings(claude_disable_model_invocation=True, codex_allow_implicit_invocation=False)
IMPLICIT = HostSettings(claude_disable_model_invocation=False, codex_allow_implicit_invocation=True)


def _skill(tmp_path: Path, extra: str = "", codex: str | None = None) -> Path:
    skill = tmp_path / "demo-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(SKILL_TEXT.format(extra=extra), encoding="utf-8")
    if codex is not None:
        (skill / "agents").mkdir()
        (skill / "agents" / "openai.yaml").write_text(codex, encoding="utf-8")
    return skill


def _tree(root: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


def test_a_skill_without_the_field_is_implicit_in_both_hosts(tmp_path: Path) -> None:
    skill = _skill(tmp_path)
    assert (declared_mode(skill), translate_invocation(skill), read_host_settings(skill)) == (
        "implicit",
        IMPLICIT,
        IMPLICIT,
    )
    assert invocation_findings(skill) == []


@pytest.mark.parametrize(("mode", "settings"), [("implicit", IMPLICIT), ("explicit", EXPLICIT)])
def test_the_field_translates_to_both_host_settings(tmp_path: Path, mode: str, settings: HostSettings) -> None:
    skill = _skill(tmp_path, f'metadata:\n  invocation: "{mode}"\n')
    assert (declared_mode(skill), translate_invocation(skill), settings_for(mode)) == (mode, settings, settings)


def test_explicit_then_implicit_round_trip(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n  author: "A"\n')
    assert prepare_invocation(skill, apply=True).changed == ("SKILL.md", "agents/openai.yaml")
    assert read_host_settings(skill) == EXPLICIT
    assert invocation_findings(skill) == []
    (skill / "SKILL.md").write_text(
        (skill / "SKILL.md").read_text(encoding="utf-8").replace('"explicit"', '"implicit"'), encoding="utf-8"
    )
    assert invocation_findings(skill)
    prepare_invocation(skill, apply=True)
    assert read_host_settings(skill) == IMPLICIT
    assert invocation_findings(skill) == []
    assert "disable-model-invocation" not in (skill / "SKILL.md").read_text(encoding="utf-8")


def test_a_second_apply_changes_nothing(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    prepare_invocation(skill, apply=True)
    before = _tree(skill)
    assert prepare_invocation(skill, apply=True).changed == ()
    assert _tree(skill) == before


def test_other_policy_fields_and_the_skill_body_are_preserved(tmp_path: Path) -> None:
    codex = "interface:\n  display_name: Demo\npolicy:\n  products: [codex]\n  allow_implicit_invocation: true\n"
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\nlicense: MIT\n', codex)
    prepare_invocation(skill, apply=True)
    document = yaml.safe_load((skill / "agents" / "openai.yaml").read_text(encoding="utf-8"))
    assert document == {
        "interface": {"display_name": "Demo"},
        "policy": {"products": ["codex"], "allow_implicit_invocation": False},
    }
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    assert text.endswith("---\n\n# Demo\n\nBody text.\n")
    assert "---\ndisable-model-invocation: true\nname: demo-skill" in text


def test_crlf_frontmatter_keeps_its_line_endings(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    raw = (skill / "SKILL.md").read_bytes().replace(b"\n", b"\r\n")
    (skill / "SKILL.md").write_bytes(raw)
    prepare_invocation(skill, apply=True)
    assert b"\n" not in (skill / "SKILL.md").read_bytes().replace(b"\r\n", b"")
    assert read_host_settings(skill) == EXPLICIT


def test_preview_writes_nothing_and_names_the_files(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    before = _tree(skill)
    result = prepare_invocation(skill)
    assert (result.applied, result.changed) == (False, ("SKILL.md", "agents/openai.yaml"))
    assert _tree(skill) == before


def test_a_disagreement_is_flagged_per_host(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\ndisable-model-invocation: true\n')
    assert [(f.code, f.path) for f in invocation_findings(skill)] == [
        ("invocation_codex_disagrees", "agents/openai.yaml")
    ]


@pytest.mark.parametrize("value", ['"maybe"', '"Explicit"', "true", "[explicit]", '""'])
def test_a_malformed_field_value_is_a_typed_finding(tmp_path: Path, value: str) -> None:
    skill = _skill(tmp_path, f"metadata:\n  invocation: {value}\n")
    assert [(f.code, f.path) for f in invocation_findings(skill)] == [("invocation_field_invalid", "SKILL.md")]
    with pytest.raises(InvocationError):
        prepare_invocation(skill, apply=True)


@pytest.mark.parametrize("extra", ["metadata: explicit\n", "metadata: []\n"])
def test_metadata_that_is_not_a_mapping_is_a_typed_finding(tmp_path: Path, extra: str) -> None:
    assert [f.code for f in invocation_findings(_skill(tmp_path, extra))] == ["invocation_field_invalid"]


@pytest.mark.parametrize(
    "codex",
    [
        "policy: [unterminated\n",
        "[]\n",
        "null\n",
        "policy: false\n",
        "policy:\n  allow_implicit_invocation: no?\n",
        "policy: {}\npolicy: {}\n",
        "policy:\n  allow_implicit_invocation: true\n  allow_implicit_invocation: false\n",
        "defaults: &defaults {allow_implicit_invocation: true}\npolicy: *defaults\n",
    ],
)
def test_malformed_openai_yaml_is_a_typed_finding_and_is_never_overwritten(tmp_path: Path, codex: str) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n', codex)
    assert [(f.code, f.path) for f in invocation_findings(skill)] == [
        ("invocation_settings_invalid", "agents/openai.yaml")
    ]
    before = _tree(skill)
    with pytest.raises(InvocationError):
        prepare_invocation(skill, apply=True)
    assert _tree(skill) == before


@pytest.mark.parametrize("text", ["---\nname: [unclosed\n---\n", "---\nname: demo-skill\n", "no frontmatter\n"])
def test_unreadable_frontmatter_is_a_typed_finding(tmp_path: Path, text: str) -> None:
    skill = _skill(tmp_path)
    (skill / "SKILL.md").write_text(text, encoding="utf-8")
    assert [f.code for f in invocation_findings(skill)] == ["skill_frontmatter_invalid"]


def test_a_non_boolean_claude_key_is_a_typed_finding(tmp_path: Path) -> None:
    skill = _skill(tmp_path, "disable-model-invocation: yes-please\n")
    assert [f.code for f in invocation_findings(skill)] == ["invocation_claude_invalid"]


def test_a_linked_settings_file_is_refused(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    (skill / "agents").mkdir()
    target = tmp_path / "elsewhere.yaml"
    target.write_text("policy: {}\n", encoding="utf-8")
    (skill / "agents" / "openai.yaml").symlink_to(target)
    with pytest.raises(InvocationError, match="invocation_path_unsafe"):
        prepare_invocation(skill, apply=True)
    assert target.read_text(encoding="utf-8") == "policy: {}\n"


def test_validate_and_build_write_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    before = _tree(skill)
    assert main(["validate", str(skill), "--source-revision", REVISION, "--json"]) == 0
    assert main(["build", str(skill), "--source-revision", REVISION, "--json"]) == 0
    capsys.readouterr()
    assert _tree(skill) == before
    assert read_host_settings(skill) == IMPLICIT


def test_validation_accepts_the_claude_key_only_as_a_boolean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = _skill(tmp_path, "disable-model-invocation: true\n")
    assert main(["validate", str(good), "--source-revision", REVISION, "--json"]) == 0
    capsys.readouterr()
    (good / "SKILL.md").write_text(SKILL_TEXT.format(extra='disable-model-invocation: "true"\n'), encoding="utf-8")
    assert main(["validate", str(good), "--source-revision", REVISION, "--json"]) == 2
    codes = [item["code"] for item in json.loads(capsys.readouterr().out)["findings"]]
    assert codes == ["invalid_frontmatter_value"]


@pytest.mark.parametrize("value", ['"maybe"', '"explicit"', '"anything else"'])
def test_every_string_metadata_value_accepted_before_still_validates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    skill = _skill(tmp_path, f"metadata:\n  invocation: {value}\n")
    assert main(["validate", str(skill), "--source-revision", REVISION, "--json"]) == 0
    capsys.readouterr()


def test_the_cli_previews_by_default_and_writes_with_apply(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    before = _tree(skill)
    assert main(["prepare-invocation", str(skill)]) == 0
    captured = capsys.readouterr()
    assert "would write agents/openai.yaml" in captured.out + captured.err
    assert _tree(skill) == before
    assert main(["prepare-invocation", str(skill), "--apply"]) == 0
    assert read_host_settings(skill) == EXPLICIT


def test_the_cli_reports_a_blocker_with_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "maybe"\n')
    assert main(["prepare-invocation", str(skill), "--apply"]) == 2
    captured = capsys.readouterr()
    assert "invocation_field_invalid" in captured.out + captured.err


def test_a_multiline_claude_entry_is_removed_whole_and_other_fields_survive(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'disable-model-invocation:\n  true\nmetadata:\n  invocation: "implicit"\n')
    prepare_invocation(skill, apply=True)
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    assert "disable-model-invocation" not in text
    assert 'description: "Use for demos. Not for real work."' in text
    assert invocation_findings(skill) == []


def test_a_quoted_claude_key_is_reconciled(tmp_path: Path) -> None:
    skill = _skill(tmp_path, '"disable-model-invocation": true\n')
    assert prepare_invocation(skill, apply=True).changed == ("SKILL.md",)
    assert read_host_settings(skill) == IMPLICIT


def test_a_block_scalar_ending_the_frontmatter_keeps_its_value(tmp_path: Path) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\ntitle: >\n  a\n')
    prepare_invocation(skill, apply=True)
    assert read_frontmatter((skill / "SKILL.md").read_text(encoding="utf-8"))[0]["title"] == "a"


def test_an_edit_that_would_change_another_field_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import invocation

    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    monkeypatch.setattr(invocation, "_without_claude_entry", lambda block: block[:-1])
    before = _tree(skill)
    with pytest.raises(InvocationError, match="skill_frontmatter_unsupported"):
        prepare_invocation(skill, apply=True)
    assert _tree(skill) == before


@pytest.mark.parametrize("kind", ["agents-file", "settings-directory"])
def test_a_wrong_kind_of_settings_path_blocks_before_any_write(tmp_path: Path, kind: str) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    if kind == "agents-file":
        (skill / "agents").write_text("x", encoding="utf-8")
    else:
        (skill / "agents" / "openai.yaml").mkdir(parents=True)
    before = {p: p.read_bytes() for p in skill.rglob("SKILL.md")}
    with pytest.raises(InvocationError, match="invocation_path_unsafe"):
        prepare_invocation(skill, apply=True)
    assert {p: p.read_bytes() for p in skill.rglob("SKILL.md")} == before


@pytest.mark.parametrize("codex", ["", "# settings\n"])
def test_empty_openai_yaml_uses_defaults(tmp_path: Path, codex: str) -> None:
    skill = _skill(tmp_path, codex=codex)
    assert read_host_settings(skill) == IMPLICIT
    assert prepare_invocation(skill, apply=True).changed == ()


@pytest.mark.parametrize("apply", [False, True])
def test_unparseable_rendered_frontmatter_is_a_cli_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], apply: bool
) -> None:
    from skills_sdk.host import invocation

    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    monkeypatch.setattr(invocation, "_without_claude_entry", lambda block: [*block, "broken: [\n"])
    before = _tree(skill)
    args = ["prepare-invocation", str(skill)]
    assert main([*args, "--apply"] if apply else args) == 2
    captured = capsys.readouterr()
    assert "skill_frontmatter_unsupported: SKILL.md" in captured.out + captured.err
    assert _tree(skill) == before


def _edit_after_read(monkeypatch: pytest.MonkeyPatch, target: Path, edited: str) -> None:
    read_bytes = Path.read_bytes

    def read_then_edit(path: Path) -> bytes:
        content = read_bytes(path)
        if path == target:
            path.write_text(edited, encoding="utf-8")
        return content

    monkeypatch.setattr(Path, "read_bytes", read_then_edit)


def test_a_codex_edit_after_its_first_read_is_not_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n', "interface: {display_name: Demo}\n")
    target = skill / "agents/openai.yaml"
    original_skill = (skill / "SKILL.md").read_text(encoding="utf-8")
    edited = "interface: {display_name: Edited}\n"
    _edit_after_read(monkeypatch, target, edited)
    with pytest.raises(InvocationError) as error:
        prepare_invocation(skill, apply=True)
    assert (error.value.code, error.value.path, error.value.written) == (
        "invocation_source_changed",
        "agents/openai.yaml",
        (),
    )
    assert target.read_text(encoding="utf-8") == edited
    assert (skill / "SKILL.md").read_text(encoding="utf-8") == original_skill


def test_skill_edit_after_planning_blocks_every_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    target = skill / "SKILL.md"
    edited = "new skill text\n"
    _edit_after_read(monkeypatch, target, edited)
    with pytest.raises(InvocationError) as error:
        prepare_invocation(skill, apply=True)
    assert (error.value.code, error.value.path, error.value.written) == ("invocation_source_changed", "SKILL.md", ())
    assert target.read_text(encoding="utf-8") == edited
    assert not (skill / "agents").exists()


def _fail_staging_of_skill(monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import invocation

    stage = invocation._stage

    def failing_stage(directory: int, name: str, text: str, mode: int) -> str:
        if name == "SKILL.md":
            raise OSError("simulated failure")
        return stage(directory, name, text, mode)

    monkeypatch.setattr(invocation, "_stage", failing_stage)


def test_a_failed_second_write_reports_the_files_already_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    _fail_staging_of_skill(monkeypatch)
    code = main(["prepare-invocation", str(skill), "--apply"])
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert code == 2
    assert "invocation_write_partial: SKILL.md" in output
    assert "already written: agents/openai.yaml" in output
    assert read_host_settings(skill) == HostSettings(False, False)


def test_a_failed_stage_leaves_no_temporary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\n')
    monkeypatch.setattr(os, "fchmod", lambda *_: (_ for _ in ()).throw(OSError("simulated")))
    with pytest.raises(InvocationError):
        prepare_invocation(skill, apply=True)
    assert [p.name for p in skill.rglob(".*") if p.is_file()] == []


def _edit_declaration_after_planning(monkeypatch: pytest.MonkeyPatch, skill: Path) -> None:
    from skills_sdk.host import invocation

    real = invocation._planned

    def planned_then_edit(*args: Any) -> Any:
        result = real(*args)
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        (skill / "SKILL.md").write_text(text.replace('"explicit"', '"implicit"'), encoding="utf-8")
        return result

    monkeypatch.setattr(invocation, "_planned", planned_then_edit)


def test_a_declaration_changed_after_planning_blocks_every_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill = _skill(tmp_path, 'metadata:\n  invocation: "explicit"\ndisable-model-invocation: true\n')
    _edit_declaration_after_planning(monkeypatch, skill)
    with pytest.raises(InvocationError, match="invocation_source_changed"):
        prepare_invocation(skill, apply=True)
    assert not (skill / "agents").exists()


def test_a_directory_at_the_codex_path_is_malformed_not_absent(tmp_path: Path) -> None:
    skill = _skill(tmp_path, "")
    (skill / "agents" / "openai.yaml").mkdir(parents=True)
    assert [(f.code, f.path) for f in invocation_findings(skill)] == [
        ("invocation_settings_invalid", "agents/openai.yaml")
    ]


def test_a_complex_key_form_of_the_claude_entry_is_a_typed_blocker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    skill = _skill(tmp_path, '? disable-model-invocation\n: true\nmetadata:\n  invocation: "explicit"\n')
    before = _tree(skill)
    assert main(["prepare-invocation", str(skill), "--apply"]) == 2
    captured = capsys.readouterr()
    assert "skill_frontmatter_unsupported: SKILL.md" in captured.out + captured.err
    assert _tree(skill) == before
