#!/usr/bin/env python3
"""Validate that a pull-request body preserves the SDK template contract."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ADVISORY_EVIDENCE = frozenset({"PR structure", "Evidence categories", "PR artifacts"})
SECTION_RE = re.compile(r"^## (?P<title>.+?)\s*$", re.MULTILINE)
CHECKBOX_RE = re.compile(r"^- \[(?P<state>[ xX])\] (?P<label>.+?)\s*$", re.MULTILINE)
FIELD_LINE_RE = re.compile(
    r"^- (?P<label>[^:\n]+):(?P<value>.*)$",
    re.MULTILINE,
)
STATUS_RE = re.compile(r"^\*\*\((?:pending|n\.a\.|n/a|not applicable)\)\*\*\s*", re.IGNORECASE)
BARE_NOT_APPLICABLE_RE = re.compile(r"^(?:n\.a\.|n/a|not applicable)\.?$", re.IGNORECASE)
FENCE_START_RE = re.compile(r"^[ \t]*(?P<fence>`{3,}|~{3,})[^\n]*$")
INDENTED_CODE_RE = re.compile(r"^(?: {4}|\t)")
PLACEHOLDER_RE = re.compile(
    r"<(?:[A-Z][A-Z0-9_]*(?:[- ][A-Z0-9_]+)*|"
    r"(?i:(?:describe|enter|fill|provide|replace|todo|your)\b[^<>\n]*))>"
)
LOCAL_ABSOLUTE_PATH_RE = re.compile(
    r"(?<![\w:/])(?:/(?:Users|home|private|tmp|var/folders|workspace)(?:/[^\s`),;]+)+|[A-Za-z]:[\\/][^\s`),;]+)"
)
COMMAND_RE = re.compile(
    r"^-\s*Command:\s*(?:`[^\n`]+`|(?=\S).*?\S)\s*->\s*"
    r"(?:(?:pass|fail)(?:\s*\([^)]+\)\.?)?|(?:blocked|not run)\s*\([^)]+\))\s*$",
    re.IGNORECASE,
)
PASS_DETAIL_RE = re.compile(r"->\s*pass\s*\((?P<detail>[^)]*)\)\.?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class TemplateContract:
    sections: tuple[str, ...]
    checklist_by_section: dict[str, tuple[str, ...]]
    fields_by_section: dict[str, tuple[str, ...]]


def _visible(markdown: str) -> str:
    return "".join(_visible_lines(markdown))


def _visible_lines(markdown: str) -> list[str]:
    visible: list[str] = []
    inside_comment = False
    fence = ""
    for line in markdown.splitlines(keepends=True):
        raw = line.rstrip("\r\n")
        if fence:
            fence = _open_fence(fence, raw)
            continue
        content, inside_comment = _without_html_comments(raw, inside_comment)
        fence = _opening_fence(content)
        if _is_visible_content(fence, content):
            visible.append(content + line[len(raw) :])
    return visible


def _is_visible_content(fence: str, content: str) -> bool:
    return not fence and not INDENTED_CODE_RE.match(content)


def _open_fence(fence: str, content: str) -> str:
    closing = re.fullmatch(rf"[ \t]*{re.escape(fence[0])}{{{len(fence)},}}[ \t]*", content)
    return "" if closing else fence


def _opening_fence(content: str) -> str:
    if INDENTED_CODE_RE.match(content):
        return ""
    opening = FENCE_START_RE.fullmatch(content)
    return opening.group("fence") if opening else ""


def _without_html_comments(content: str, inside_comment: bool) -> tuple[str, bool]:
    visible: list[str] = []
    cursor = 0
    while cursor < len(content):
        if inside_comment:
            comment_end = content.find("-->", cursor)
            if comment_end < 0:
                return "".join(visible), True
            cursor, inside_comment = comment_end + 3, False
        else:
            text, cursor, inside_comment = _before_comment(content, cursor)
            visible.append(text)
    return "".join(visible), inside_comment


def _before_comment(content: str, cursor: int) -> tuple[str, int, bool]:
    opening = content.find("<!--", cursor)
    if opening < 0:
        return content[cursor:], len(content), False
    return content[cursor:opening], opening + 4, True


def _section_blocks(markdown: str) -> dict[str, str]:
    matches = list(SECTION_RE.finditer(markdown))
    return {
        match.group("title").strip(): markdown[
            match.end() : matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        ]
        for index, match in enumerate(matches)
    }


def _normalize_checklist_label(label: str) -> str:
    return STATUS_RE.sub("", label.strip()).strip()


def _template_contract(template: str) -> TemplateContract:
    visible = _visible(template)
    blocks = _section_blocks(visible)
    fields = {section: _declared_fields(block) for section, block in blocks.items()}
    checklists = {section: _checklist_labels(block) for section, block in blocks.items()}
    return TemplateContract(_section_names(visible), checklists, fields)


def _declared_fields(block: str) -> tuple[str, ...]:
    labels = (match.group("label").strip() for match in FIELD_LINE_RE.finditer(block))
    return tuple(label for label in labels if label != "Command")


def _section_names(visible: str) -> tuple[str, ...]:
    return tuple(match.group("title").strip() for match in SECTION_RE.finditer(visible))


def _checklist_labels(block: str) -> tuple[str, ...]:
    return tuple(_normalize_checklist_label(match.group("label")) for match in CHECKBOX_RE.finditer(block))


def _field_values(block: str) -> tuple[dict[str, str], Counter[str]]:
    block = CHECKBOX_RE.sub("", block)
    matches = list(FIELD_LINE_RE.finditer(block))
    values: dict[str, str] = {}
    counts: Counter[str] = Counter()
    for index, match in enumerate(matches):
        next_start = matches[index + 1].start() if index + 1 < len(matches) else len(block)
        label = match.group("label").strip()
        if label == "Command":
            continue
        continuation = block[match.end() : next_start].strip()
        counts[label] += 1
        values[label] = f"{match.group('value').strip()}\n{continuation}".strip()
    return values, counts


def _structure_errors(contract: TemplateContract, body: str) -> list[str]:
    visible = _visible(body)
    actual = _section_names(visible)
    errors: list[str] = []
    if actual != contract.sections:
        errors.append(
            f"PR body sections must match the template exactly: expected={contract.sections!r} actual={actual!r}"
        )
    blocks = _section_blocks(visible)
    for section, fields in contract.fields_by_section.items():
        block = blocks.get(section, "")
        errors.extend(_section_field_errors(section, fields, block))
        errors.extend(_checklist_errors(block, contract.checklist_by_section[section]))
    return errors


def _section_field_errors(section: str, expected: tuple[str, ...], block: str) -> list[str]:
    values, counts = _field_values(block)
    if section == "Evidence":
        expected = _evidence_labels(expected, values)
    return [
        *_field_count_errors(section, expected, counts),
        *_empty_field_errors(section, expected, values),
        *_unexplained_field_errors(section, expected, values),
        *(f"Unexpected field in ## {section}: {field}:" for field in values if field not in expected),
    ]


def _evidence_labels(expected: tuple[str, ...], values: dict[str, str]) -> tuple[str, ...]:
    omitted = ADVISORY_EVIDENCE.difference(values)
    return tuple(field for field in expected if field not in omitted)


def _field_count_errors(section: str, expected: tuple[str, ...], counts: Counter[str]) -> list[str]:
    return [
        *(f"Missing required field in ## {section}: {field}:" for field in expected if counts[field] == 0),
        *(f"Duplicate field in ## {section}: {field}:" for field in expected if counts[field] > 1),
    ]


def _empty_field_errors(section: str, expected: tuple[str, ...], values: dict[str, str]) -> list[str]:
    return [
        f"Required field in ## {section} is empty: {field}:"
        for field in expected
        if field in values and not values[field]
    ]


def _unexplained_field_errors(section: str, expected: tuple[str, ...], values: dict[str, str]) -> list[str]:
    return [
        f"Not-applicable field in ## {section} requires a concrete reason: {field}:"
        for field in expected
        if field in values and BARE_NOT_APPLICABLE_RE.fullmatch(values[field])
    ]


def _checklist_errors(block: str, labels: tuple[str, ...]) -> list[str]:
    errors: list[str] = []
    if _checklist_labels(block) != labels:
        errors.append("Checklist item text and order must match the template exactly.")
    errors.extend(
        f"Unchecked checklist item requires an explicit Pending or N/A marker: {line}"
        for line in _checklist_conflicts(block, checked=False)
    )
    errors.extend(
        f"Checked checklist item cannot use a Pending or N/A marker: {line}"
        for line in _checklist_conflicts(block, checked=True)
    )
    return errors


def _checklist_conflicts(block: str, *, checked: bool) -> list[str]:
    matches = (match for match in CHECKBOX_RE.finditer(block) if (match.group("state").casefold() == "x") == checked)
    return [
        match.group(0).strip() for match in matches if bool(STATUS_RE.match(match.group("label").lstrip())) == checked
    ]


def _command_errors(contract: TemplateContract, body: str) -> list[str]:
    commands = _command_lines(contract, body)
    if not commands:
        return ["Validation must include at least one Command evidence line."]
    errors = _command_line_errors(commands)
    if not _has_aggregate_command(commands):
        errors.append("Validation must include Command evidence for bash scripts/validate-repository.sh.")
    return errors


def _command_lines(contract: TemplateContract, body: str) -> list[str]:
    section = "Evidence" if "Evidence" in contract.sections else "Validation"
    validation = _section_blocks(_visible(body)).get(section, "")
    return [line.strip() for line in validation.splitlines() if line.strip().lower().startswith("- command:")]


def _command_line_errors(commands: list[str]) -> list[str]:
    return [
        *(f"Invalid Command evidence: {line}" for line in commands if COMMAND_RE.fullmatch(line) is None),
        *(
            f"Passing Command evidence cannot contradict the execution result: {line}"
            for line in commands
            if _passing_command_contradicts_execution(line)
        ),
    ]


def _has_aggregate_command(commands: list[str]) -> bool:
    pattern = re.compile(r"^-\s*Command:\s*`?bash scripts/validate-repository\.sh`?\s*->", re.IGNORECASE)
    return any(pattern.match(line) for line in commands)


def _passing_command_contradicts_execution(line: str) -> bool:
    match = PASS_DETAIL_RE.search(line)
    if match is None:
        return False
    words = re.findall(r"[a-z]+", match.group("detail").casefold())
    return any(_contradictory_word(words, index, word) for index, word in enumerate(words))


def _contradictory_word(words: list[str], index: int, word: str) -> bool:
    previous = words[index - 1] if index else None
    following = words[index + 1] if index + 1 < len(words) else None
    if word in {"blocked", "error", "errors", "fail", "failed", "failure", "unexecuted"}:
        return previous not in {"no", "not", "zero"}
    return word == "not" and following in {"executed", "run"}


def validate_pr_body(template: str, body: str) -> list[str]:
    if not body.strip():
        return ["PR body is empty. Fill out the repository template."]
    contract = _template_contract(template)
    errors = _structure_errors(contract, body)
    errors.extend(_command_errors(contract, body))
    errors.extend(f"Replace unresolved placeholder token: {token}" for token in PLACEHOLDER_RE.findall(_visible(body)))
    if LOCAL_ABSOLUTE_PATH_RE.search(_visible(body)):
        errors.append("PR body must not contain local absolute paths.")
    return errors


_DEPENDENCIES = {"pyproject.toml", "uv.lock", ".python-version"}
_EXEMPT = "Changelog exempt (internal): "
_PLACEHOLDER = re.compile(r"^(?:todo|tbd|fixme|placeholder|pending|n a|na|none|not applicable)\b")


def _git(*arguments: str) -> bytes:
    """Read committed objects only. Git failures must block the contract."""
    return subprocess.run(["git", *arguments], check=True, stdout=subprocess.PIPE).stdout


def _commit(revision: str) -> str:
    return _git("rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}").decode("ascii").strip()


def _affected(base: str, head: str) -> set[str]:
    # Disabling rename detection preserves both sides of a move out of the package.
    paths = _git("diff", "--name-only", "--no-renames", "-z", base, head, "--")
    return {path for path in os.fsdecode(paths).split("\0") if path.startswith("src/") or path in _DEPENDENCIES}


def _changelog(revision: str) -> str:
    record = _git("ls-tree", revision, "--", "CHANGELOG.md")
    if not record.startswith(b"100644 blob "):
        raise ValueError("CHANGELOG.md must be a tracked regular file.")
    return _visible(_git("show", f"{revision}:CHANGELOG.md").decode("utf-8"))


def _note_text(line: str) -> str:
    # Ignore link destinations, issue numbers and presentation-only changes.
    plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    plain = re.sub(r"<[^>]*>|#\d+", "", plain)
    return " ".join(re.findall(r"\w+", plain.casefold()))


def _substantive(text: str) -> bool:
    words = _note_text(text)
    return len(words.split()) >= 3 and not _PLACEHOLDER.search(words) and not PLACEHOLDER_RE.search(text)


def _bullets(markdown: str) -> list[str]:
    return [line[2:] for line in markdown.splitlines() if line.startswith("- ")]


def _complete_notes(markdown: str) -> Counter[str]:
    """Preserve the full text of wrapped entries even when promoted to a release."""
    notes = re.findall(r"^- (.*(?:\n[ \t]+[^\n]*)*)", markdown, re.MULTILINE)
    return Counter(" ".join(note.split()) for note in notes)


def _release_history(markdown: str) -> str:
    """The first version heading starts the published record, including wrapped lines."""
    for match in SECTION_RE.finditer(markdown):
        if match.group("title").strip() != "Unreleased":
            return markdown[match.start() :].rstrip()
    return ""


def _check_preservation(before: str, after: str) -> None:
    """A release can move existing notes into a new version without losing them."""
    if not _release_history(after).endswith(_release_history(before)):
        raise ValueError("Preserve published CHANGELOG.md sections below ## Unreleased.")
    if _complete_notes(before) - _complete_notes(after):
        raise ValueError("Retain existing Unreleased notes or move them into a new release.")


def _new_entries(before: str, after: str) -> list[str]:
    """Require a fresh top-level bullet, excluding historical and hidden examples."""
    if _section_names(after).count("Unreleased") != 1:
        raise ValueError("Keep exactly one ## Unreleased section in CHANGELOG.md.")
    _check_preservation(before, after)
    previous = set(map(_note_text, _bullets(before)))
    bullets = _bullets(_section_blocks(after)["Unreleased"])
    return [line for line in filter(_substantive, bullets) if _note_text(line) not in previous]


def _internal_only(paths: set[str], impact: str) -> bool:
    """Require an explicit justification for reviewers in the compatibility field."""
    if not impact.startswith(_EXEMPT) or not _substantive(impact[len(_EXEMPT) :]):
        return False
    return all(_internal_path(path) for path in paths)


def _internal_path(path: str) -> bool:
    public = ("/__init__.py", "/cli/", "/models/", "/schemas/")
    return path.endswith(".py") and not any(part in path for part in public)


def _changelog_result(base: str, head: str, body: str) -> str:
    paths = _affected(base, head)
    fields, _ = _field_values(_section_blocks(_visible(body)).get("Impact and risk", ""))
    impact = fields.get("Compatibility", "")
    if not paths and not impact.casefold().startswith(("breaking:", "security:")):
        _check_preservation(_changelog(base), _changelog(head))
        return "no package or dependency changes"
    entries = _new_entries(_changelog(base), _changelog(head))
    if entries:
        return _check_migration(entries, impact)
    if _internal_only(paths, impact):
        return "internal exemption declared in Compatibility, verify during review"
    raise ValueError("Add a new descriptive '- ' bullet to ## Unreleased in CHANGELOG.md. See CONTRIBUTING.md.")


def _check_migration(entries: list[str], impact: str) -> str:
    if impact.casefold().startswith("breaking:") and not any(_migration_note(entry) for entry in entries):
        raise ValueError("Breaking changes need a new 'Migration: <action>' bullet under ## Unreleased.")
    return "new entry"


def _migration_note(entry: str) -> bool:
    return entry.startswith("Migration: ") and _substantive(entry.removeprefix("Migration: "))


def _check_range(args: argparse.Namespace, body: str) -> list[str]:
    if (args.base, args.head) == (None, None):
        return []
    if not args.base or not args.head:
        return ["Changelog verification requires both --base and --head."]
    try:
        result = _changelog_result(_commit(args.base), _commit(args.head), body)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        return [f"Changelog check failed: {error}"]
    print(f"Changelog: {result}")
    return []


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", type=Path, default=Path(".github/PULL_REQUEST_TEMPLATE.md"))
    parser.add_argument("--base", default=os.environ.get("SDK_CHANGELOG_BASE"))
    parser.add_argument("--head", default=os.environ.get("SDK_CHANGELOG_HEAD"))
    body_group = parser.add_mutually_exclusive_group()
    body_group.add_argument("--body-file", type=Path)
    body_group.add_argument("--body-env")
    return parser.parse_args()


def _read_body(args: argparse.Namespace) -> str:
    if args.body_file:
        return args.body_file.read_text(encoding="utf-8")
    if args.body_env:
        return os.environ.get(args.body_env, "")
    return sys.stdin.read()


def main() -> int:
    args = _parse_args()
    body = _read_body(args)
    errors = validate_pr_body(args.template.read_text(encoding="utf-8"), body)
    if not errors:
        errors.extend(_check_range(args, body))
    if errors:
        print("PR template validation failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("PR template validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
