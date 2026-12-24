"""Run row 11 of the managed plugin checklist: every reference file carries a reading note.

Split from test_managed_plugin_checklist.py to keep each test module under the size limit.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from test_managed_plugin_checklist import _hygiene, _licensed_copy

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
        (GOOD_NOTE.replace("references/", "./references/"), []),
        (GOOD_NOTE.replace("references/", "docs/references/"), ["reference_unlinked"]),
        (GOOD_NOTE.replace("references/", "../references/"), ["reference_unlinked"]),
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
        ("See `references/guide.md` when needed; about 30 lines. Read the file in full.\n", []),
        ("See `references/guide.md` when needed; about 30 lines. Read the full file.\n", []),
        ("See `references/guide.md` when needed; about 30 lines. Read the file once.\n", []),
    ],
)
def test_row_11_requires_a_reading_note_on_every_reference(
    tmp_path: Path, note: str | None, expected: list[str]
) -> None:
    assert _row_11(_with_reference(tmp_path, note)) == [(code, GUIDE) for code in expected]


@pytest.mark.parametrize("relative", ["skills", "skills/example-skill", "skills/example-skill/SKILL.md"])
def test_rows_reject_linked_skill_inputs(tmp_path: Path, relative: str) -> None:
    root = _with_reference(tmp_path, GOOD_NOTE)
    path = root / relative
    target = path.rename(tmp_path / "outside")
    path.symlink_to(target)
    findings = _hygiene(root)
    for row in (10, 11):
        assert (row, "skill_path_unsafe", relative) in findings


@pytest.mark.parametrize("relative", ["skills/example-skill/references", GUIDE])
def test_row_11_rejects_linked_references(tmp_path: Path, relative: str) -> None:
    root = _with_reference(tmp_path, GOOD_NOTE)
    path = root / relative
    path.symlink_to(path.rename(tmp_path / "outside"))
    assert _row_11(root) == [("reference_path_unsafe", relative)]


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
    note = "[Guide](references/guide.md): when a migration request arrives; about 1,500 words; read the entire file.\n"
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
        # A condition opens with when, if, before, after, until, unless, while or during.
        ("Read `references/guide.md` if migrating; about 1,500 words; read in full.\n", []),
        ("Read `references/guide.md` before you migrate; about 1,500 words; read in full.\n", []),
        # A bare 'once', 'for' or 'search for' is not a condition.
        ("Read `references/guide.md`; about 1,500 words; read once.\n", ["reference_condition_missing"]),
        ("Read `references/guide.md`; about 1,500 words; read once carefully.\n", ["reference_condition_missing"]),
        ("Read `references/guide.md`; about 1,500 words; read once and for all.\n", ["reference_condition_missing"]),
        (
            "Read `references/guide.md`; about 1,500 words; search for headings.\n",
            ["reference_condition_missing", "reference_read_mode_missing"],
        ),
        (
            "Read `references/guide.md` for migration; about 1,500 words; read in full.\n",
            ["reference_condition_missing"],
        ),
        (
            "Read `references/guide.md`; about 1,500 words; read in full; formatting notes.\n",
            ["reference_condition_missing"],
        ),
        # A reading mode is a whole read or a search by heading; timing words are not a mode.
        (
            "Read `references/guide.md` when migrating; about 1,500 words; read only if needed.\n",
            ["reference_read_mode_missing"],
        ),
        (
            "Read `references/guide.md` when migrating; about 1,500 words; read only the first time.\n",
            ["reference_read_mode_missing"],
        ),
        (
            "Read `references/guide.md` when migrating; about 1,500 words; scanner settings.\n",
            ["reference_read_mode_missing"],
        ),
        ("Read `references/guide.md` when migrating; about 1,500 words; search by heading.\n", []),
        ("Read `references/guide.md` when migrating; about 1,500 words; read once in full.\n", []),
    ],
)
def test_row_11_accepts_a_condition_clause_and_a_whole_or_searched_read(
    tmp_path: Path, note: str, expected: list[str]
) -> None:
    assert _row_11(_with_reference(tmp_path, note)) == [(code, GUIDE) for code in expected]


def test_row_11_ignores_a_condition_word_in_the_file_name(tmp_path: Path) -> None:
    root = _with_reference(tmp_path, "Read `references/when.md`; about 1,500 words; read in full.\n")
    skill = root / "skills" / "example-skill"
    (skill / "references" / "guide.md").rename(skill / "references" / "when.md")
    assert _row_11(root) == [("reference_condition_missing", "skills/example-skill/references/when.md")]
