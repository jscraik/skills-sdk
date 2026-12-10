"""Parse captured Agent Plugins metadata without reading paths or executing it."""

from __future__ import annotations

import hashlib
import json
import math
from itertools import chain
from typing import Literal, cast

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.plugin import PLUGIN_MANIFEST_MAX_BYTES, PLUGIN_SCHEMA_URI, PortablePluginManifest
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity

_KNOWN = frozenset(
    {
        "$schema",
        "name",
        "version",
        "description",
        "author",
        "homepage",
        "repository",
        "license",
        "keywords",
        "extensions",
    }
)


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object while rejecting duplicate member names."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate plugin JSON member")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    """Reject nonstandard JSON constants such as NaN and Infinity."""
    raise ValueError("plugin metadata requires standard JSON constants")


def _check_json_budget(value: object) -> None:
    """Reject excessive nesting, oversized value counts, invalid Unicode and nonfinite numbers."""
    stack, remaining = [(value, 0)], 65536
    while stack:
        item, depth = stack.pop()
        remaining -= 1
        if remaining < 0 or depth > 32:
            raise ValueError("plugin metadata exceeds parsing budget")
        _validate_json_scalar(item)
        _queue_json_members(stack, item, depth + 1)


def _validate_json_scalar(item: object) -> None:
    if isinstance(item, str):
        item.encode("utf-8")
    elif isinstance(item, float) and not math.isfinite(item):
        raise ValueError("plugin metadata number exceeds finite range")


def _queue_json_members(stack: list[tuple[object, int]], item: object, depth: int) -> None:
    if isinstance(item, dict):
        stack.extend((member, depth) for member in chain.from_iterable(item.items()))
    elif isinstance(item, list):
        stack.extend((member, depth) for member in item)


def _object(payload: bytes) -> dict[str, object]:
    """Decode a bounded UTF-8 JSON object with unique keys and standard finite values."""
    if len(payload) > PLUGIN_MANIFEST_MAX_BYTES:
        raise ValueError("plugin metadata exceeds one MiB")
    parsed = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_reject_constant)
    _check_json_budget(parsed)
    if not isinstance(parsed, dict):
        raise ValueError("plugin metadata must be an object")
    return parsed


def _known_fields(value: dict[str, object]) -> None:
    """Require the supported schema and name and validate known optional metadata types."""
    if value.get("$schema") != PLUGIN_SCHEMA_URI or type(value.get("name")) is not str:
        raise ValueError("plugin requires its supported schema and name")
    _validate_metadata_text(value)
    if "author" in value:
        _validate_author(value["author"])
    if "keywords" in value:
        _validate_keywords(value["keywords"])


def _validate_metadata_text(value: dict[str, object]) -> None:
    for key in ("version", "description", "homepage", "repository", "license"):
        if key in value and type(value[key]) is not str:
            raise ValueError("plugin metadata has a wrongly typed known field")


def _validate_author(author: object) -> None:
    if type(author) is not dict or set(author) - {"name", "email", "url"}:
        raise ValueError("plugin author must be a closed object of strings")
    if not all(map(_is_string, author.values())):
        raise ValueError("plugin author must be a closed object of strings")


def _validate_keywords(keywords: object) -> None:
    if type(keywords) is not list or not all(map(_is_string, keywords)):
        raise ValueError("plugin keywords must be an array of strings")


def _is_string(value: object) -> bool:
    return type(value) is str


def parse_plugin_manifest(payloads: dict[str, bytes]) -> tuple[PortablePluginManifest, tuple[SkillPackageFinding, ...]]:
    """Retain root identity and the digest of the selected OpenAI settings."""
    payload = payloads["plugin.json"]
    value = parse_portable_manifest_object(payload)
    warnings = _manifest_warnings(value)
    source, selected = _selected_settings(value.get("extensions", {}), payloads)
    manifest = _project_manifest(value, payload, source, selected)
    return manifest, warnings


def parse_portable_manifest_object(payload: bytes) -> dict[str, object]:
    """Read the portable identity and its declared metadata."""
    value = _object(payload)
    _known_fields(value)
    return value


def _manifest_warnings(value: dict[str, object]) -> tuple[SkillPackageFinding, ...]:
    warnings: list[SkillPackageFinding] = []
    if unknown := sorted(set(value) - _KNOWN):
        message = "unknown root manifest fields were ignored: " + json.dumps(unknown, ensure_ascii=True)
        warnings.append(_warning("plugin_unknown_fields_ignored", message))
    if type(value.get("extensions", {})) is not dict:
        warnings.append(_warning("plugin_extensions_ignored", "non-object extensions were ignored"))
    return tuple(warnings)


def _warning(code: str, message: str) -> SkillPackageFinding:
    return SkillPackageFinding(
        code=code,
        severity=ValidationSeverity.WARNING,
        message=message,
        evidence_refs=("plugin.json",),
    )


_SettingsSource = Literal["none", "inline", "compatibility"]


def _selected_settings(
    extensions: object, payloads: dict[str, bytes]
) -> tuple[_SettingsSource, dict[str, object] | None]:
    inline = inline_openai_settings(extensions)
    if inline is not None:
        return "inline", inline
    if ".codex-plugin/plugin.json" in payloads:
        return "compatibility", _object(payloads[".codex-plugin/plugin.json"])
    return "none", None


def inline_openai_settings(extensions: object) -> dict[str, object] | None:
    """Select the OpenAI extension when it is an object."""
    inline = extensions.get("com.openai") if type(extensions) is dict else None
    return cast(dict[str, object], inline) if type(inline) is dict else None


def _project_manifest(
    value: dict[str, object], payload: bytes, source: _SettingsSource, selected: dict[str, object] | None
) -> PortablePluginManifest:
    return PortablePluginManifest.model_validate(
        {
            "name": value["name"],
            "version": value.get("version"),
            "description": value.get("description"),
            "source_sha256": hashlib.sha256(payload).hexdigest(),
            "openai_settings_source": source,
            "openai_settings_sha256": canonical_json_sha256(selected) if selected is not None else None,
        }
    )
