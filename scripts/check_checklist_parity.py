"""Check that the managed plugin checklist agrees with the files that restate it.

The SOP-03 checklist is restated in the author-managed-plugin skill and in the
row numbers of its packaged checklist. This read-only check compares
the three, so a row changed in one place fails here instead of drifting.
It compares row numbers, the command each row names and which rows use the
repository script. It does not compare prose. Exit 0 means they agree; exit 2
lists each disagreement.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOP = ROOT / "gitbook" / "skills-sdk-sop-library" / "author" / "check-package.md"
SKILL = ROOT / "plugins" / "skills-sdk-authoring" / "skills" / "author-managed-plugin" / "SKILL.md"
SCRIPT = ROOT / "scripts" / "check_managed_plugin.py"

CHECKLIST = ROOT / "src" / "skills_sdk" / "host" / "managed_checklist.py"
SCRIPT_NAME = "check_managed_plugin.py"
ROW_LINE = re.compile(r"^\| *(\d+(?:, *\d+)*) *\|", re.MULTILINE)
BACKTICKED = re.compile(r"`([^`]*)`")
COMMAND = re.compile(r"\b(?:validate|check)-[a-z0-9-]+(?:\.[a-z0-9]+)?|check_managed_plugin\.py|Codestyle verifier")
SCRIPT_SENTENCE = re.compile(r"Rows ([\d, and]+?) use a repository script")
SCRIPT_ROWS = re.compile(r"Finding\(\s*(\d+)\s*,")
SCRIPT_HELP = re.compile(r'description="Check managed plugin checklist rows ([^"]+?)\."')
ROW_ONE_ONLY = 1  # check_managed_plugin.py also reports an unreadable root plugin.json as row 1.


@dataclass(frozen=True, slots=True)
class Disagreement:
    """One place where the checklist and a restatement of it differ."""

    code: str
    detail: str


def _numbers(text: str) -> set[int]:
    return {int(number) for number in re.findall(r"\d+", text)}


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table(text: str, command_column: int) -> list[tuple[set[int], str]]:
    """Each checklist table row as its row numbers and command cell, in table order."""
    entries = []
    for line in text.splitlines():
        if ROW_LINE.match(line):
            cells = _cells(line)
            entries.append((_numbers(cells[0]), cells[command_column]))
    return entries


def _rows(text: str, command_column: int) -> dict[int, str]:
    """Map each row number in a checklist table to its command cell; a row group shares one cell."""
    return {number: cell for numbers, cell in _table(text, command_column) for number in numbers}


def _duplicate_findings(label: str, table: list[tuple[set[int], str]]) -> list[Disagreement]:
    """A row number defined twice would let the later cell hide the earlier one."""
    seen: set[int] = set()
    repeated: set[int] = set()
    for numbers, _ in table:
        repeated |= numbers & seen
        seen |= numbers
    return [Disagreement("duplicate_row", f"{label} row {number}") for number in sorted(repeated)]


def _commands(cell: str) -> set[str]:
    """The command names a cell points to: backticked commands, or the Codestyle verifier by name."""
    spans = " ".join(BACKTICKED.findall(cell)) + " " + ("Codestyle verifier" if "Codestyle verifier" in cell else "")
    return set(COMMAND.findall(spans))


def _inherit_same_command(table: list[tuple[set[int], str]]) -> dict[int, set[str]]:
    """Resolve each row's commands in table order; 'the same command' adds the row group before it."""
    resolved: dict[int, set[str]] = {}
    previous: set[str] = set()
    for numbers, cell in table:
        found = _commands(cell) | (previous if "the same command" in cell else set())
        resolved.update(dict.fromkeys(numbers, found))
        previous = found
    return resolved


def _row_set_findings(sop_rows: dict[int, str], skill_rows: dict[int, str]) -> list[Disagreement]:
    missing = sorted(set(sop_rows) - set(skill_rows))
    extra = sorted(set(skill_rows) - set(sop_rows))
    return [Disagreement("skill_missing_row", str(number)) for number in missing] + [
        Disagreement("skill_extra_row", str(number)) for number in extra
    ]


def _command_findings(
    sop_rows: dict[int, str], skill_rows: dict[int, str], skill_table: list[tuple[set[int], str]]
) -> list[Disagreement]:
    skill_commands = _inherit_same_command(skill_table)
    return [
        Disagreement("row_command_differs", f"row {number}")
        for number in sorted(set(sop_rows) & set(skill_rows))
        if _commands(sop_rows[number]) != skill_commands[number]
    ]


def _script_rows(sop_text: str, sop_rows: dict[int, str]) -> dict[str, set[int]]:
    """The rows that use the repository script, as each restatement of the checklist names them."""
    sentence = SCRIPT_SENTENCE.search(sop_text)
    return {
        "SOP sentence": _numbers(sentence.group(1)) if sentence else set(),
        "SOP table": {number for number, cell in sop_rows.items() if SCRIPT_NAME in cell},
    }


def _source_rows(script_text: str) -> dict[str, set[int]]:
    code = {int(number) for number in SCRIPT_ROWS.findall(script_text)} - {ROW_ONE_ONLY}
    help_text = SCRIPT_HELP.search(script_text)
    return {"script findings": code, "script help": _numbers(help_text.group(1)) if help_text else set()}


def _script_row_findings(
    sop_text: str, sop_rows: dict[int, str], skill_rows: dict[int, str], script_text: str
) -> list[Disagreement]:
    named = {**_script_rows(sop_text, sop_rows), **_source_rows(script_text)}
    named["skill table"] = {number for number, cell in skill_rows.items() if SCRIPT_NAME in cell}
    expected = named["SOP sentence"]
    return [
        Disagreement("script_rows_differ", f"{source}: {sorted(rows)} but the SOP sentence names {sorted(expected)}")
        for source, rows in named.items()
        if rows != expected
    ]


def disagreements(sop_text: str, skill_text: str, script_text: str) -> list[Disagreement]:
    """Every place the checklist, the authoring skill and the script disagree."""
    sop_table, skill_table = _table(sop_text, 2), _table(skill_text, 2)
    sop_rows, skill_rows = _rows(sop_text, 2), _rows(skill_text, 2)
    return [
        *_duplicate_findings("SOP", sop_table),
        *_duplicate_findings("skill", skill_table),
        *_row_set_findings(sop_rows, skill_rows),
        *_command_findings(sop_rows, skill_rows, skill_table),
        *_script_row_findings(sop_text, sop_rows, skill_rows, script_text),
    ]


def checker_source() -> str:
    """Include the legacy command help and the implementation that emits findings."""
    return SCRIPT.read_text(encoding="utf-8") + "\n" + CHECKLIST.read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="Check the managed plugin checklist against its restatements.").parse_args(argv)
    found = disagreements(SOP.read_text(encoding="utf-8"), SKILL.read_text(encoding="utf-8"), checker_source())
    for item in found:
        print(f"{item.code}: {item.detail}")
    print(f"check-checklist-parity: {'blocked' if found else 'pass'}", file=sys.stderr)
    return 2 if found else 0


if __name__ == "__main__":
    sys.exit(main())
