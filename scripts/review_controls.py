"""Recognise pre-review CodeRabbit controls in authenticated, newest-first edit history."""

import re
from typing import Any

Row = dict[str, Any]
_LABEL = "Keep fixing CodeRabbit findings and required CI, and resolving merge conflicts"
_BOX = r'- \[ \] <!-- \{"checkboxId":"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"\} --> '
_MANUAL = re.compile(rf"^> {_BOX}Trigger a manual review$", re.MULTILINE)
_AUTOFIX = re.compile(rf'^{_BOX}<strong title="{_LABEL}">Autofix</strong> · {_LABEL}$', re.MULTILINE)
_HEADER = (
    "<!-- coderabbit-ai-generated:v1 -->\n\n<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
)
_END = "<!-- verify_invitation_end -->"


def bot_edit(row: Row) -> bool:
    return row["editor"] == {"databaseId": 136622811}


def verify_editors(rows: list[Row]) -> None:
    if not bot_edit(rows[0]) or not bot_edit(rows[-1]):
        raise ValueError("untrusted CodeRabbit edit")
    boundary = 0
    for index, row in enumerate(rows[1:], 1):
        if bot_edit(row):
            _verify_group(rows[boundary : index + 1])
            boundary = index


def _verify_group(group: list[Row]) -> None:
    if len(group) == 2:
        return
    if len(group) > 4 or not _one_user(group[1:-1]):
        raise ValueError("untrusted CodeRabbit edit")
    if not _valid_sequence(group):
        raise ValueError("untrusted CodeRabbit edit")


def _valid_sequence(group: list[Row]) -> bool:
    return len({row["editedAt"] for row in group}) == len(group) and _transitions(group)


def _one_user(edits: list[Row]) -> bool:
    editor = edits[0]["editor"]
    user = editor.get("userId") if isinstance(editor, dict) else None
    return type(user) is int and user > 0 and all(row["editor"] == editor for row in edits)


def _transitions(group: list[Row]) -> bool:
    # GitHub returns change summaries. Never rebuild a review panel from them.
    texts = _summaries(group)
    before = texts[0]
    if not _recognised(before):
        return False
    if len(texts) == 2:
        return any(_toggled(control, before, texts[1]) for control in (_MANUAL, _AUTOFIX))
    return _toggled(_MANUAL, before, texts[1]) and _toggled(_AUTOFIX, texts[1], texts[2])


def _summaries(group: list[Row]) -> list[str]:
    return [row["diff"].replace("\r\n", "\n") for row in reversed(group[1:])]


def _recognised(text: str) -> bool:
    if not all((text.startswith(_HEADER), text.endswith(_END))):
        return False
    if "recent_review_" in text or text.count(_END) != 1:
        return False
    return _control_layout(text)


def _control_layout(text: str) -> bool:
    start, end = "<!-- autopilot:start -->", "<!-- autopilot:end -->"
    if text.count(start) != 1 or text.count(end) != 1:
        return False
    _, _, rest = text.partition(start)
    block, _, suffix = rest.partition(end)
    return all((suffix, _AUTOFIX.fullmatch(block.strip("\n")), not _MANUAL.search(suffix)))


def _toggled(control: re.Pattern[str], before: str, after: str) -> bool:
    expected, count = control.subn(lambda match: match[0].replace("[ ]", "[x]"), before)
    return count == 1 and after == expected
