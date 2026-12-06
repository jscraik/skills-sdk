"""Check package metadata against a caller-selected developer profile.

The check is read-only and scoped to the selected metadata format. It does
not grant authorship, establish listing visibility, or replace validation of
the package itself.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal

import yaml

from skills_sdk.validation.plugin_manifest import (
    _object,
    inline_openai_settings,
    parse_portable_manifest_object,
)
from skills_sdk.validation.skill_ir import read_frontmatter

_SKILL: Final = "SKILL.md"
_PORTABLE: Final = "plugin.json"
_CODEX: Final = ".codex-plugin/plugin.json"

type ReadMetadata = Callable[[Path], bytes]
type FindingCode = Literal["required", "mismatch", "unreadable", "invalid"]


class DeveloperMetadataFormat(StrEnum):
    """Metadata contract the caller wants to check."""

    SKILL = "skill"
    AGENT_PLUGIN = "agent-plugin"
    OPENAI_PLUGIN = "openai-plugin"


@dataclass(frozen=True, slots=True)
class DeveloperProfile:
    """Expected values for one package, including its selected category."""

    name: str
    email: str
    url: str
    category: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.name, "author")
        _require_text(self.email, "email")
        _require_text(self.url, "url")
        if self.category is not None:
            _require_text(self.category, "category")


@dataclass(frozen=True, slots=True)
class DeveloperMetadataFinding:
    """Safe location and reason for a mismatch, without the supplied value."""

    file: str
    field: str
    code: FindingCode


@dataclass(frozen=True, slots=True)
class DeveloperMetadataCheck:
    """Outcome of the selected package metadata check."""

    findings: tuple[DeveloperMetadataFinding, ...]
    category_supported: bool

    @property
    def passed(self) -> bool:
        """Whether every applicable field met the profile."""
        return not self.findings


class _UnreadableMetadata(ValueError):
    def __init__(self, source: str, code: FindingCode) -> None:
        super().__init__(source)
        self.finding = DeveloperMetadataFinding(source, "", code)


def _require_text(value: str, field: str) -> None:
    if type(value) is not str or not value or value != value.strip() or not value.isprintable():
        raise ValueError(f"{field} must be nonempty text without surrounding whitespace or control characters")


def _read_bytes(root: Path, source: str, read: ReadMetadata) -> bytes:
    try:
        return read(root / source)
    except FileNotFoundError:
        raise
    except (OSError, ValueError):
        raise _UnreadableMetadata(source, "unreadable") from None


def _read_manifest(root: Path, source: str, read: ReadMetadata) -> dict[str, object]:
    payload = _read_bytes(root, source, read)
    try:
        if source == _PORTABLE:
            return parse_portable_manifest_object(payload)
        return _object(payload)
    except (ValueError, RecursionError):
        raise _UnreadableMetadata(source, "invalid") from None


def _skill_fields(root: Path, read: ReadMetadata) -> object:
    payload = _read_bytes(root, _SKILL, read)
    try:
        frontmatter, _, closed = read_frontmatter(payload.decode("utf-8"))
    except (ValueError, yaml.YAMLError, RecursionError, OverflowError):
        raise _UnreadableMetadata(_SKILL, "invalid") from None
    if not closed:
        raise _UnreadableMetadata(_SKILL, "invalid")
    return frontmatter.get("metadata")


def _differences(
    source: str, prefix: str, fields: object, expected: Mapping[str, str | None]
) -> tuple[DeveloperMetadataFinding, ...]:
    found = fields if type(fields) is dict else {}
    return tuple(
        DeveloperMetadataFinding(source, f"{prefix}.{key}", "required" if found.get(key) in (None, "") else "mismatch")
        for key, value in expected.items()
        if found.get(key) != value
    )


def _author(
    source: str, document: dict[str, object], profile: DeveloperProfile
) -> tuple[DeveloperMetadataFinding, ...]:
    expected = {"name": profile.name, "email": profile.email, "url": profile.url}
    return _differences(source, "author", document.get("author"), expected)


def _read_required(root: Path, source: str, read: ReadMetadata) -> dict[str, object]:
    try:
        return _read_manifest(root, source, read)
    except FileNotFoundError:
        raise _UnreadableMetadata(source, "required") from None


def _openai_findings(root: Path, profile: DeveloperProfile, read: ReadMetadata) -> tuple[DeveloperMetadataFinding, ...]:
    try:
        portable = _read_manifest(root, _PORTABLE, read)
    except FileNotFoundError:
        codex = _read_required(root, _CODEX, read)
        return _author(_CODEX, codex, profile) + _listing(_CODEX, "interface", codex, profile)
    author = _author(_PORTABLE, portable, profile)
    inline = inline_openai_settings(portable.get("extensions"))
    if inline is not None:
        return author + _listing(_PORTABLE, "extensions.com.openai.interface", inline, profile)
    codex = _read_required(root, _CODEX, read)
    return author + _listing(_CODEX, "interface", codex, profile)


def _listing(
    source: str, prefix: str, document: dict[str, object], profile: DeveloperProfile
) -> tuple[DeveloperMetadataFinding, ...]:
    expected = {"developerName": profile.name, "websiteURL": profile.url, "category": profile.category}
    return _differences(source, prefix, document.get("interface"), expected)


def _check_format(
    root: Path, package_format: DeveloperMetadataFormat, profile: DeveloperProfile, read: ReadMetadata
) -> tuple[DeveloperMetadataFinding, ...]:
    if package_format is DeveloperMetadataFormat.SKILL:
        try:
            fields = _skill_fields(root, read)
        except FileNotFoundError:
            raise _UnreadableMetadata(_SKILL, "required") from None
        expected = {"author": profile.name, "email": profile.email, "url": profile.url, "category": profile.category}
        return _differences(_SKILL, "metadata", fields, expected)
    if package_format is DeveloperMetadataFormat.AGENT_PLUGIN:
        return _author(_PORTABLE, _read_required(root, _PORTABLE, read), profile)
    return _openai_findings(root, profile, read)


def check_developer_metadata(
    root: Path, package_format: DeveloperMetadataFormat, profile: DeveloperProfile, *, read: ReadMetadata
) -> DeveloperMetadataCheck:
    """Compare supported metadata with the profile using a bounded, no-follow reader."""
    if not isinstance(package_format, DeveloperMetadataFormat):
        raise ValueError("unrecognised developer metadata format")
    category_supported = package_format is not DeveloperMetadataFormat.AGENT_PLUGIN
    if category_supported and profile.category is None:
        raise ValueError("an expected category is required for this metadata format")
    try:
        findings = _check_format(root, package_format, profile, read)
    except _UnreadableMetadata as error:
        findings = (error.finding,)
    return DeveloperMetadataCheck(findings, category_supported)
