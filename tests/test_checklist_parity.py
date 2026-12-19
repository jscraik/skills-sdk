"""Run the checklist parity check on the real files, then on copies with one place changed.

The second half proves the check is not vacuous: change a row in one file only and it must fail.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_checklist_parity as parity

SOP_TEXT = parity.SOP.read_text(encoding="utf-8")
SKILL_TEXT = parity.SKILL.read_text(encoding="utf-8")
SCRIPT_TEXT = parity.SCRIPT.read_text(encoding="utf-8")


def _codes(sop: str = SOP_TEXT, skill: str = SKILL_TEXT, script: str = SCRIPT_TEXT) -> list[str]:
    return [item.code for item in parity.disagreements(sop, skill, script)]


def _without_line(text: str, starts_with: str) -> str:
    kept = [line for line in text.splitlines() if not line.startswith(starts_with)]
    assert len(kept) < len(text.splitlines()), f"no line starts with {starts_with!r}"
    return "\n".join(kept)


def _replaced(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"{old!r} must occur exactly once"
    return text.replace(old, new)


def test_the_checklist_and_its_restatements_agree() -> None:
    assert parity.disagreements(SOP_TEXT, SKILL_TEXT, SCRIPT_TEXT) == []


def test_the_command_line_passes(capsys: pytest.CaptureFixture[str]) -> None:
    assert parity.main([]) == 0
    assert "check-checklist-parity: pass" in capsys.readouterr().err


def test_the_command_line_fails_with_exit_2_and_prints_each_disagreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = tmp_path / "SKILL.md"
    changed.write_text(_without_line(SKILL_TEXT, "| 7 |"), encoding="utf-8")
    monkeypatch.setattr(parity, "SKILL", changed)
    assert parity.main([]) == 2
    captured = capsys.readouterr()
    assert "skill_missing_row" in captured.out
    assert "check-checklist-parity: blocked" in captured.err


def test_reads_every_sop_row_and_expands_the_skill_row_group() -> None:
    assert set(parity._rows(SOP_TEXT, 2)) == set(range(1, max(parity._rows(SOP_TEXT, 2)) + 1))
    assert {2, 8, 9, 10, 11} <= set(parity._rows(SKILL_TEXT, 2))


def test_a_row_missing_from_the_skill_is_found() -> None:
    assert _codes(skill=_without_line(SKILL_TEXT, "| 7 |")) == ["skill_missing_row"]


def test_a_row_only_the_skill_has_is_found() -> None:
    extra = _replaced(SKILL_TEXT, "| 7 | Per-skill disclosure record", "| 99 | Per-skill disclosure record")
    assert _codes(skill=extra) == ["skill_missing_row", "skill_extra_row"]


def test_a_different_command_in_the_skill_is_found() -> None:
    changed = _replaced(SKILL_TEXT, "skills-sdk check-plugin-quality", "skills-sdk check-plugin-presentation")
    assert _codes(skill=changed) == ["row_command_differs"]


def test_a_different_command_in_the_sop_is_found() -> None:
    changed = _replaced(SOP_TEXT, "`check-plugin-quality ROOT", "`check-plugin-quality-v2 ROOT")
    assert _codes(sop=changed) == ["row_command_differs"]


def test_the_same_command_cell_inherits_the_previous_row() -> None:
    assert "the same command" in SKILL_TEXT
    assert _codes(skill=_replaced(SKILL_TEXT, "the same command with", "a different tool with")) == [
        "row_command_differs"
    ]


def test_a_script_row_missing_from_the_sop_sentence_is_found() -> None:
    changed = _replaced(SOP_TEXT, "Rows 2, 8, 9, 10 and 11 use", "Rows 2, 8, 9 and 10 use")
    assert set(_codes(sop=changed)) == {"script_rows_differ"}


def test_a_new_script_finding_row_without_documentation_is_found() -> None:
    changed = SCRIPT_TEXT + '\nFinding(12, "example", "path")\n'
    assert _codes(script=changed) == ["script_rows_differ"]


def test_the_script_help_must_name_the_same_rows() -> None:
    changed = _replaced(SCRIPT_TEXT, "checklist rows 2, 8, 9, 10 and 11.", "checklist rows 2, 8, 9 and 10.")
    assert _codes(script=changed) == ["script_rows_differ"]


def test_the_skill_row_group_must_name_the_same_script_rows() -> None:
    changed = _replaced(SKILL_TEXT, "| 2, 8, 9, 10, 11 |", "| 2, 8, 9, 10 |")
    assert "script_rows_differ" in _codes(skill=changed)


def test_a_complete_command_name_is_compared() -> None:
    changed = _replaced(SOP_TEXT, "`check-plugin-quality ROOT", "`check-plugin-quality.py ROOT")
    assert _codes(sop=changed) == ["row_command_differs"]


def test_a_row_defined_twice_in_the_skill_is_found() -> None:
    row = next(line for line in SKILL_TEXT.splitlines() if line.startswith("| 7 |"))
    conflicting = row.replace("the pinned Codestyle verifier", "`skills-sdk check-plugin-quality`")
    assert conflicting != row
    assert _codes(skill=_replaced(SKILL_TEXT, row, f"{conflicting}\n{row}")) == ["duplicate_row"]


def test_an_extra_command_beside_the_same_command_text_is_found() -> None:
    row = next(line for line in SKILL_TEXT.splitlines() if "the same command" in line)
    changed = row.rstrip(" |") + "; also run `skills-sdk check-plugin-quality` |"
    assert _codes(skill=_replaced(SKILL_TEXT, row, changed)) == ["row_command_differs"]


def test_the_same_command_follows_table_order() -> None:
    row = next(line for line in SKILL_TEXT.splitlines() if "the same command" in line)
    previous = SKILL_TEXT.splitlines()[SKILL_TEXT.splitlines().index(row) - 1]
    swapped = _replaced(SKILL_TEXT, f"{previous}\n{row}", f"{row}\n{previous}")
    assert "row_command_differs" in _codes(skill=swapped)


def test_a_wrapped_finding_call_still_counts_as_script_coverage() -> None:
    wrapped = _replaced(SCRIPT_TEXT, "Finding(9,", "Finding(\n        9,")
    assert _codes(script=wrapped) == []
    assert _codes(script=SCRIPT_TEXT + '\nFinding(\n    12, "example", "path"\n)\n') == ["script_rows_differ"]
