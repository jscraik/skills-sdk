"""Parse captured skill source and safely render its diagnostic identifiers."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from skills_sdk.models.safety import _public_text_is_redaction_safe
from skills_sdk.validation.yaml_cache import load_closed_yaml


class UnclosedFrontmatterError(ValueError):
    """The entrypoint lacks a closed leading frontmatter block."""


@dataclass(frozen=True, slots=True)
class SkillIR:
    """Fields derived from one parsed ``SKILL.md`` source."""

    name: str
    name_declared: bool
    version: str
    description: str
    frontmatter: dict[str, Any]
    body: str


def read_frontmatter(text: str) -> tuple[dict[str, Any], str, bool]:
    """Return strictly parsed frontmatter, body, and closure state."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip(), False
    closing_index = _closing_frontmatter_line(lines)
    if closing_index is None:
        return {}, "", False
    frontmatter = _parse_frontmatter("\n".join(lines[1:closing_index]))
    return frontmatter, "\n".join(lines[closing_index + 1 :]).strip(), True


def _closing_frontmatter_line(lines: list[str]) -> int | None:
    return next((index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"), None)


def _parse_frontmatter(text: str) -> dict[str, Any]:
    loaded = load_closed_yaml(text) if text.strip() else {}
    if not isinstance(loaded, dict) or not _keys_are_strings(loaded):
        raise ValueError("SKILL.md frontmatter must be a string-keyed mapping")
    return loaded


def _keys_are_strings(value: dict[object, object]) -> bool:
    return all(isinstance(key, str) for key in value)


def build_skill_ir(skill_md: Path, *, text: str) -> SkillIR:
    """Build conservative identity fields from one captured source snapshot."""
    frontmatter, body, closed = read_frontmatter(text)
    if not closed:
        raise UnclosedFrontmatterError("SKILL.md requires a closed leading frontmatter block")
    name, name_declared = _source_name(frontmatter, skill_md)
    return SkillIR(
        name=name,
        name_declared=name_declared,
        version=_source_version(frontmatter),
        description=_source_description(frontmatter),
        frontmatter=frontmatter,
        body=body,
    )


def _source_name(frontmatter: dict[str, Any], skill_md: Path) -> tuple[str, bool]:
    name = frontmatter.get("name")
    declared = isinstance(name, str) and bool(name.strip())
    return str(name or skill_md.parent.name).strip(), declared


def _source_version(frontmatter: dict[str, Any]) -> str:
    metadata = frontmatter.get("metadata")
    metadata_version = metadata.get("version") if isinstance(metadata, dict) else None
    version = str(frontmatter.get("version") or metadata_version or "0.1.0").strip()
    return version or "0.1.0"


def _source_description(frontmatter: dict[str, Any]) -> str:
    value = frontmatter.get("description")
    return value.strip() if isinstance(value, str) else ""


_MAX_IDENTIFIER_DIAGNOSTIC_CHARS = 4096
_REDACTED_IDENTIFIER = "<redacted identifier>"


def _visible_escape(character: str) -> str:
    codepoint = ord(character)
    if codepoint <= 0xFF:
        return f"\\x{codepoint:02x}"
    if codepoint <= 0xFFFF:
        return f"\\u{codepoint:04x}"
    return f"\\U{codepoint:08x}"


def _visible_identifier(value: str) -> str:
    return "".join(
        character
        if character.isprintable() and unicodedata.category(character) not in {"Cc", "Cf"}
        else _visible_escape(character)
        for character in value
    )


def _render_identifier(value: str) -> str:
    public_value = value if _public_text_is_redaction_safe(value) else _REDACTED_IDENTIFIER
    return json.dumps(_visible_identifier(public_value), ensure_ascii=True)


def render_untrusted_identifiers(values: Iterable[str]) -> str:
    """Return a bounded JSON-style list without retaining active or private text."""
    rendered = tuple(_render_identifier(value) for value in values)
    return "[" + ", ".join(_bounded_identifiers(rendered)) + "]"


def _bounded_identifiers(rendered: tuple[str, ...]) -> list[str]:
    parts: list[str] = []
    rendered_length = 2
    for index, item in enumerate(rendered):
        item_length = _identifier_part_length(item, parts)
        if rendered_length + item_length > _MAX_IDENTIFIER_DIAGNOSTIC_CHARS:
            _append_omission(parts, rendered_length, len(rendered) - index)
            break
        parts.append(item)
        rendered_length += item_length
    return parts


def _append_omission(parts: list[str], rendered_length: int, omitted: int) -> None:
    marker = _omission_marker(omitted)
    while parts and rendered_length + len(marker) + 2 > _MAX_IDENTIFIER_DIAGNOSTIC_CHARS:
        removed = parts.pop()
        rendered_length -= _identifier_part_length(removed, parts)
        omitted += 1
        marker = _omission_marker(omitted)
    parts.append(marker)


def _identifier_part_length(item: str, previous: list[str]) -> int:
    return len(item) + (2 if previous else 0)


def _omission_marker(omitted: int) -> str:
    return json.dumps(f"<{omitted} identifiers omitted>")


def safe_diagnostic_identifier(value: str) -> str | None:
    """Retain a short ordinary identifier for attribution, otherwise omit it."""
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        return None
    if len(encoded) > _MAX_IDENTIFIER_DIAGNOSTIC_CHARS or not _public_text_is_redaction_safe(value):
        return None
    return value if _visible_identifier(value) == value else None


__all__: list[str] = []
