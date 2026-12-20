"""Enforce the mechanical SOP writing rules in reference/governance.md#write-sop-text."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "gitbook" / "skills-sdk-sop-library"
SOPS = sorted(
    path for folder in ("author", "evaluate") for path in (LIBRARY / folder).glob("*.md") if path.name != "README.md"
)
# A numbered step with its continuation: indented lines, and blank lines that precede an indented line.
STEP = re.compile(r"^(\d+)\. \*\*(.+?)\*\*(.*(?:\n(?:[ \t]+\S.*|[ \t]*(?=\n[ \t]+\S)))*)", re.M)
DATED_EXAMPLE_LIMIT = 60


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"missing section: {heading}"
    return match.group(1)


def _steps(section: str) -> list[tuple[str, str]]:
    steps = [(match.group(2), match.group(3)) for match in STEP.finditer(section)]
    # Any top-level ordered-list item counts, whatever its delimiter or spacing, so a step the parser
    # cannot read (such as `2.\t**Skip.**` or `2) **Skip.**`) fails instead of being skipped.
    numbered = re.findall(r"^\d+[.)][ \t]", section, re.M)
    assert len(steps) == len(numbered), "a numbered step does not start with a bold label"
    return steps


def _ends_in_result(body: str) -> bool:
    """A step ends in a result when its last non-blank line carries the Result marker."""
    lines = [line for line in body.splitlines() if line.strip()]
    return bool(lines) and "**Result:**" in lines[-1]


def _ids(paths: list[Path]) -> list[str]:
    return [path.relative_to(LIBRARY).as_posix() for path in paths]


def test_step_parser_reads_continuation_lines() -> None:
    section = (
        "1. **Run.** Do it.\n   More.\n\n   **Result:** done.\n2. **Check.** **Result:** ok.\n   Then also edit.\n"
    )
    steps = _steps(section)
    assert [label for label, _ in steps] == ["Run.", "Check."]
    assert [_ends_in_result(body) for _, body in steps] == [True, False]


def test_step_parser_keeps_asterisks_and_rejects_unlabelled_steps() -> None:
    assert [label for label, _ in _steps("1. **Check `*.json`.** **Result:** ok.\n")] == ["Check `*.json`."]
    with pytest.raises(AssertionError):
        _steps("1. Unlabelled step.\n")


@pytest.mark.parametrize("unreadable", ["2.\t**Skip.** No result.\n", "2) **Skip.** No result.\n"])
def test_step_parser_rejects_other_ordered_list_forms(unreadable: str) -> None:
    with pytest.raises(AssertionError):
        _steps("1. **Run.** **Result:** done.\n" + unreadable)


def test_every_sop_is_checked() -> None:
    assert len(SOPS) == 11


@pytest.mark.parametrize("page", SOPS, ids=_ids(SOPS))
def test_every_procedure_step_ends_in_a_result(page: Path) -> None:
    steps = _steps(_section(page.read_text(encoding="utf-8"), "Procedure"))
    assert steps, "the procedure has no numbered steps"
    missing = [label for label, body in steps if not _ends_in_result(body)]
    assert missing == [], f"steps without a Result: {missing}"


@pytest.mark.parametrize("page", SOPS, ids=_ids(SOPS))
def test_at_a_glance_lists_every_procedure_step(page: Path) -> None:
    text = page.read_text(encoding="utf-8")
    glance = [label for label, _ in _steps(_section(text, "At a glance"))]
    procedure = [label for label, _ in _steps(_section(text, "Procedure"))]
    assert [label for label in glance if label in procedure] == procedure


@pytest.mark.parametrize("page", SOPS, ids=_ids(SOPS))
def test_how_to_pages_hold_no_long_dated_examples(page: Path) -> None:
    text = page.read_text(encoding="utf-8")
    blocks = re.findall(r"^#+ Dated example[^\n]*\n(.*?)(?=^#|\Z)", text, re.M | re.S)
    long_blocks = [len(block.split()) for block in blocks if len(block.split()) > DATED_EXAMPLE_LIMIT]
    assert long_blocks == [], "move long dated examples to a reference page and link to them"


def test_every_r_rule_has_a_name() -> None:
    register = (LIBRARY / "reference" / "active-rules.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| (R\d+)\s*\| ([^|]*)\|", register, re.M)
    assert len(rows) == 40
    assert [rule for rule, name in rows if not name.strip() or name.strip().startswith("Active")] == []


@pytest.mark.parametrize("page", SOPS, ids=_ids(SOPS))
def test_every_sop_says_how_to_tell_it_is_working(page: Path) -> None:
    bullets = [
        line
        for line in _section(page.read_text(encoding="utf-8"), "It's working if").splitlines()
        if line.startswith("* ")
    ]
    assert len(bullets) >= 2


DOCUMENT_TYPES = {"Tutorial", "How-to", "Reference", "Explanation"}


def _declares_one_type(page: Path) -> bool:
    found = re.findall(r"^\*\*Form:\*\* (.+)$", page.read_text(encoding="utf-8"), re.M)
    return len(found) == 1 and found[0] in DOCUMENT_TYPES


def test_every_page_declares_one_document_type() -> None:
    pages = sorted(path for path in LIBRARY.rglob("*.md") if path.name not in {"README.md", "SUMMARY.md"})
    assert [path.relative_to(LIBRARY).as_posix() for path in pages if not _declares_one_type(path)] == []


AUTHORING_SKILL = ROOT / "plugins" / "skills-sdk-authoring" / "skills" / "author-managed-plugin"


def _advertised_tasks(surface: str) -> set[str]:
    return {verb.title() for verb in re.findall(r"\b(create|update|check)s?\b", surface, re.I)}


def test_authoring_listing_and_task_branches_agree() -> None:
    manifest = json.loads((AUTHORING_SKILL.parents[1] / "plugin.json").read_text(encoding="utf-8"))
    interface = manifest["extensions"]["com.openai"]["interface"]
    skill = (AUTHORING_SKILL / "SKILL.md").read_text(encoding="utf-8")
    branches = set(re.findall(r"^\* \*\*(\w+)\*\*", _section(skill, "Choose the task"), re.M))
    assert branches == {"Create", "Update", "Check"}
    assert {prompt.split()[0] for prompt in interface["defaultPrompt"]} == branches
    description = next(line for line in skill.splitlines() if line.startswith("description:"))
    surfaces = [manifest["description"], interface["shortDescription"], interface["longDescription"], description]
    for surface in surfaces:
        assert _advertised_tasks(surface) == branches


def test_authoring_skill_preserves_review_and_update_boundaries() -> None:
    skill = (AUTHORING_SKILL / "SKILL.md").read_text(encoding="utf-8")
    routes = _section(skill, "Choose the task")
    assert "leave the candidate unchanged" in routes.split("**Create**")[0]
    assert "Never stage, publish, install or run an evaluation" in skill
    update = routes.split("**Update**")[1]
    sop = (LIBRARY / "author" / "update-plugin.md").read_text(encoding="utf-8")
    for term in ("unchanged membership", "--baseline-root", "ordered skill paths"):
        assert term in update and term in sop


def test_authoring_skill_keeps_manual_decisions_after_a_clean_script_run() -> None:
    skill = (AUTHORING_SKILL / "SKILL.md").read_text(encoding="utf-8")
    evidence = _section(skill, "Interpret evidence")
    assert "Exit `0` is pass and exit `2` is blocked" not in skill
    assert "manifest_unreadable" in evidence and "row 2 unassessed" in evidence
    for row, decision in [(8, "archive closure"), (9, "licence permits"), (11, "stated size")]:
        assert any(line.startswith(f"* **Row {row}**") and decision in line for line in evidence.splitlines())


def _plain(item: str) -> str:
    """Keep every word of a list item; only the link target, a presentation detail, is dropped."""
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", item)


def _list_items(text: str, heading: str) -> list[str]:
    section = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert section, f"missing section: {heading}"
    items = re.findall(r"^(?:\d+\.|\*) (.+)$", section.group(1), re.M)
    return [_plain(item) for item in items]


@pytest.mark.parametrize(
    ("sop_heading", "skill_heading"), [("Blocking findings", "Blocks on sight"), ("Not a finding", "Not a finding")]
)
def test_authoring_skill_findings_match_sop_03(sop_heading: str, skill_heading: str) -> None:
    sop = (LIBRARY / "author" / "check-package.md").read_text(encoding="utf-8")
    skill = (AUTHORING_SKILL / "references" / "findings.md").read_text(encoding="utf-8")
    assert _list_items(skill, skill_heading) == _list_items(sop, sop_heading)


def test_authoring_skill_keeps_row_11_open_until_the_size_review_is_recorded() -> None:
    """SOP-03 row 11 needs a recorded review of stated sizes, which the script cannot establish."""
    skill = " ".join((AUTHORING_SKILL / "SKILL.md").read_text(encoding="utf-8").split())
    assert "each stated size is roughly right" in skill
    assert "row 11 has not passed until that review is recorded" in skill


def test_authoring_skill_names_every_checklist_row() -> None:
    sop = (LIBRARY / "author" / "check-package.md").read_text(encoding="utf-8")
    skill = (AUTHORING_SKILL / "SKILL.md").read_text(encoding="utf-8")
    sop_rows = {int(row) for row in re.findall(r"^\| (\d+) \|", sop, re.M)}
    skill_rows = {int(row) for cell in re.findall(r"^\| ([\d, ]+) \|", skill, re.M) for row in cell.split(",")}
    assert skill_rows == sop_rows


def test_findings_comparison_keeps_the_whole_item() -> None:
    page = "## Not a finding\n\n* Length alone. Report a [disclosure problem](a.md#x) instead.\n"
    assert _list_items(page, "Not a finding") == ["Length alone. Report a disclosure problem instead."]
    assert _plain("See [the check](../x.md#y), then stop.") == "See the check, then stop."


EXPLICIT_ONLY = re.compile(r"explicit-only|explicit invocation", re.I)
INVOCATION_FIELD = "metadata.invocation"
STALE_WORDING = ("Blocked at row 10", "in both `SKILL.md` and `agents/openai.yaml`")


def _invocation_guidance_gaps(text: str) -> list[str]:
    """A page on explicit-only invocation must name the single field and not the retired blocker."""
    if not EXPLICIT_ONLY.search(text):
        return []
    gaps = [] if INVOCATION_FIELD in text else ["does not name metadata.invocation"]
    return gaps + [f"keeps the retired wording: {phrase}" for phrase in STALE_WORDING if phrase in text]


@pytest.mark.parametrize("name", ["draft-skill.md", "create-plugin.md"])
def test_invocation_guidance_names_the_single_field(name: str) -> None:
    assert _invocation_guidance_gaps((LIBRARY / "author" / name).read_text(encoding="utf-8")) == []


def test_invocation_guidance_check_fails_on_the_old_wording() -> None:
    old = f"Record the explicit-only choice {STALE_WORDING[1]}. It is {STALE_WORDING[0]}."
    assert len(_invocation_guidance_gaps(old)) == 3
    assert _invocation_guidance_gaps("Nothing about invocation here.") == []
