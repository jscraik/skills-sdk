"""Resolve only explicitly supplied profile dependencies, never ambient state."""

from __future__ import annotations

import hashlib
import json
import math
import tomllib
from dataclasses import dataclass
from typing import TypeGuard, cast

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.providers._codex_profile import _parse_codex_profile, _ParsedCodexProfile, _providers, _text

_CATALOGUE_FIELDS = {
    "slug",
    "display_name",
    "description",
    "default_reasoning_level",
    "supported_reasoning_levels",
    "shell_type",
    "visibility",
    "supported_in_api",
    "priority",
    "upgrade",
    "base_instructions",
    "model_messages",
    "supports_reasoning_summaries",
    "default_reasoning_summary",
    "support_verbosity",
    "default_verbosity",
    "apply_patch_tool_type",
    "web_search_tool_type",
    "truncation_policy",
    "supports_parallel_tool_calls",
    "supports_image_detail_original",
    "context_window",
    "max_context_window",
    "experimental_supported_tools",
    "input_modalities",
    "service_tiers",
    "additional_speed_tiers",
    "availability_nux",
    "use_responses_lite",
    "supports_search_tool",
    "minimal_client_version",
    "guardian",
    "default_service_tier",
    "available_access_programs",
    "include_skills_usage_instructions",
    "include_plugin_usage_instructions",
    "include_apps_usage_instructions",
    "supports_reasoning_summary_parameter",
    "auto_compact_token_limit",
    "comp_hash",
    "effective_context_window_percent",
    "supports_experimental_context",
    "supports_reasoning_effort_updates",
    "node_repl_auto_review_required",
    "node_repl_disabled",
    "auto_review_model_override",
    "model_specialty",
    "tool_mode",
    "multi_agent_version",
    "multi_agent_reasoning_effort",
}

_CATALOGUE_BOOLEANS = {
    "supported_in_api",
    "supports_reasoning_summaries",
    "support_verbosity",
    "supports_parallel_tool_calls",
    "supports_image_detail_original",
    "use_responses_lite",
    "supports_search_tool",
    "include_skills_usage_instructions",
    "include_plugin_usage_instructions",
    "include_apps_usage_instructions",
    "supports_reasoning_summary_parameter",
    "supports_experimental_context",
    "supports_reasoning_effort_updates",
    "node_repl_auto_review_required",
    "node_repl_disabled",
}
_CATALOGUE_NUMBERS = {
    "priority",
    "context_window",
    "max_context_window",
    "auto_compact_token_limit",
    "effective_context_window_percent",
}
_CATALOGUE_ARRAYS = {
    "supported_reasoning_levels",
    "experimental_supported_tools",
    "input_modalities",
    "service_tiers",
    "additional_speed_tiers",
    "minimal_client_version",
}
_CATALOGUE_OBJECTS = {"model_messages", "truncation_policy"}
_CATALOGUE_OPTIONAL = {"availability_nux", "upgrade", "guardian", "available_access_programs"}
_CATALOGUE_NULLABLE = _CATALOGUE_OPTIONAL | {
    "description",
    "default_reasoning_level",
    "default_verbosity",
    "apply_patch_tool_type",
    "model_messages",
    "context_window",
    "max_context_window",
    "auto_compact_token_limit",
    "comp_hash",
    "default_service_tier",
    "auto_review_model_override",
    "model_specialty",
    "tool_mode",
    "multi_agent_version",
    "multi_agent_reasoning_effort",
}


def _json_values_are_bounded(value: object) -> None:
    """Reject non-finite or excessively nested JSON before canonical hashing."""
    pending = [(value, 0)]
    remaining = 32768
    while pending:
        item, depth = pending.pop()
        remaining -= 1
        if remaining < 0 or depth > 32:
            raise _dependency_error()
        _queue_json_children(item, depth, pending)


def _queue_json_children(item: object, depth: int, pending: list[tuple[object, int]]) -> None:
    if type(item) is dict:
        pending.extend(_json_mapping_members(cast(dict[object, object], item), depth))
    elif type(item) is list:
        pending.extend((member, depth + 1) for member in item)
    else:
        _require_safe_json_scalar(item)


def _json_mapping_members(item: dict[object, object], depth: int) -> list[tuple[object, int]]:
    return [(member, depth + 1) for pair in item.items() for member in pair]


def _require_safe_json_scalar(item: object) -> None:
    if type(item) is float and not math.isfinite(item):
        raise _dependency_error()
    if type(item) is str:
        try:
            item.encode("utf-8")
        except UnicodeError:
            raise _dependency_error() from None


def _validate_catalogue_entry(entry: object) -> None:
    """Check supported field shapes without assuming how a running Codex uses them."""
    fields = _catalogue_entry_fields(entry)
    for key, value in fields.items():
        if not _valid_catalogue_field(key, value):
            raise _dependency_error()
    if "supported_reasoning_levels" in fields:
        _reasoning_levels(fields["supported_reasoning_levels"])


def _catalogue_entry_fields(entry: object) -> dict[str, object]:
    if type(entry) is not dict or set(entry) - _CATALOGUE_FIELDS:
        raise _dependency_error()
    return cast(dict[str, object], entry)


def _valid_catalogue_field(key: str, value: object) -> bool:
    if value is None and key in _CATALOGUE_NULLABLE:
        return True
    if key in _CATALOGUE_BOOLEANS:
        return type(value) is bool
    if key in _CATALOGUE_NUMBERS:
        return _valid_catalogue_number(key, value)
    return _catalogue_collection_or_text(key, value)


def _valid_catalogue_number(key: str, value: object) -> bool:
    minimum = 0 if key == "priority" else 1
    return type(value) is int and value >= minimum


def _catalogue_collection_or_text(key: str, value: object) -> bool:
    if key in _CATALOGUE_ARRAYS:
        return type(value) is list and len(value) <= 256
    if key in _CATALOGUE_OBJECTS or key in _CATALOGUE_OPTIONAL:
        return type(value) is dict
    return type(value) is str


def _reasoning_levels(value: object) -> tuple[str, ...]:
    """Read explicit advertised effort records."""
    if type(value) is not list or not 1 <= len(value) <= 256:
        raise _dependency_error()
    efforts: list[str] = []
    for item in value:
        effort = _reasoning_level(item)
        if effort in efforts:
            raise _dependency_error()
        efforts.append(effort)
    return tuple(efforts)


def _reasoning_level(value: object) -> str:
    if type(value) is not dict or set(value) != {"effort", "description"}:
        raise _dependency_error()
    fields = cast(dict[str, object], value)
    effort = fields["effort"]
    if not _text(effort) or not _text(fields["description"]):
        raise _dependency_error()
    return effort


@dataclass(frozen=True, slots=True)
class _ResolvedProfileDependencies:
    """Digests of supplied transport/catalogue data, not verified provider truth."""

    provider_sha256: str
    provider_source_sha256: str
    catalogue_sha256: str | None
    selected_model_sha256: str | None


def _dependency_error(code: str = "model_profile_dependency_invalid") -> ContractError:
    return ContractError(code, "supply matching, bounded profile dependencies explicitly; no host discovery is used")


def _bounded(payload: object) -> bytes:
    if type(payload) is not bytes or not 0 < len(payload) <= 1_048_576:
        raise _dependency_error()
    return payload


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _dependency_error()
        result[key] = value
    return result


def _reject_constant(value: str) -> object:
    del value
    raise _dependency_error()


def _catalogue(payload: object, model: str) -> tuple[str, str]:
    blob = _bounded(payload)
    data = json.loads(blob.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_reject_constant)
    _json_values_are_bounded(data)
    models = _catalogue_models(data)
    selected = _select_catalogue_model(models, model)
    return hashlib.sha256(blob).hexdigest(), canonical_json_sha256(selected)


def _catalogue_models(data: object) -> list[object]:
    if type(data) is not dict or "models" not in data or set(data) - {"client_version", "models"}:
        raise _dependency_error()
    fields = cast(dict[str, object], data)
    _validate_client_version(fields)
    models = fields["models"]
    if not _bounded_models_list(models):
        raise _dependency_error()
    return models


def _validate_client_version(data: dict[str, object]) -> None:
    if "client_version" in data:
        value = data["client_version"]
        if type(value) is not str or not value.strip():
            raise _dependency_error()


def _bounded_models_list(models: object) -> TypeGuard[list[object]]:
    return type(models) is list and 1 <= len(models) <= 256


def _select_catalogue_model(models: list[object], model: str) -> dict[str, object]:
    slugs: set[str] = set()
    selected: dict[str, object] | None = None
    for entry in models:
        record, slug = _registered_model(entry, slugs)
        if slug == model:
            selected = record
    if selected is None:
        raise _dependency_error("model_profile_catalogue_mismatch")
    return selected


def _registered_model(entry: object, slugs: set[str]) -> tuple[dict[str, object], str]:
    _validate_catalogue_entry(entry)
    record = cast(dict[str, object], entry)
    slug = record.get("slug")
    if type(slug) is not str or not slug.strip() or slug in slugs:
        raise _dependency_error()
    slugs.add(slug)
    return record, slug


def _transport(profile: _ParsedCodexProfile, data: dict[str, object], payload: object) -> str:
    providers = _supplied_providers(profile, data, payload)
    if not _providers(providers, profile.provider):
        raise _dependency_error("model_profile_provider_mismatch")
    return canonical_json_sha256(cast(dict[str, object], providers)[profile.provider])


def _supplied_providers(profile: _ParsedCodexProfile, data: dict[str, object], payload: object) -> object:
    if profile.declares_provider:
        if payload is not None:
            raise _dependency_error("model_profile_dependency_ambiguous")
        return data["model_providers"]
    if payload is None:
        raise _dependency_error("model_profile_dependency_missing")
    root = tomllib.loads(_bounded(payload).decode("utf-8"))
    if set(root) != {"model_providers"}:
        raise _dependency_error()
    return root["model_providers"]


def _resolve_profile_dependencies(
    profile: _ParsedCodexProfile, profile_bytes: bytes, provider_bytes: bytes | None, catalogue_bytes: bytes | None
) -> _ResolvedProfileDependencies:
    """Bind supplied transport and catalogue bytes, including the selected model record."""
    try:
        return _resolve_supplied_dependencies(profile, profile_bytes, provider_bytes, catalogue_bytes)
    except ContractError:
        raise
    except (ValueError, TypeError, RecursionError, KeyError, OverflowError):
        raise _dependency_error() from None


def _resolve_supplied_dependencies(
    profile: _ParsedCodexProfile, profile_bytes: bytes, provider_bytes: bytes | None, catalogue_bytes: bytes | None
) -> _ResolvedProfileDependencies:
    _require_unchanged_profile(profile, profile_bytes)
    data = tomllib.loads(profile_bytes.decode("utf-8"))
    transport = _transport(profile, data, provider_bytes)
    provider_source = profile_bytes if profile.declares_provider else _bounded(provider_bytes)
    provider_digest = hashlib.sha256(provider_source).hexdigest()
    catalogue, selected = _resolve_optional_catalogue(profile, catalogue_bytes)
    return _ResolvedProfileDependencies(transport, provider_digest, catalogue, selected)


def _require_unchanged_profile(profile: _ParsedCodexProfile, payload: bytes) -> None:
    if type(profile) is not _ParsedCodexProfile or _parse_codex_profile(payload, profile.lane) != profile:
        raise _dependency_error("model_profile_input_changed")


def _resolve_optional_catalogue(profile: _ParsedCodexProfile, payload: bytes | None) -> tuple[str | None, str | None]:
    if not profile.requires_catalogue:
        if payload is not None:
            raise _dependency_error("model_profile_dependency_ambiguous")
        return None, None
    if payload is None:
        raise _dependency_error("model_profile_dependency_missing")
    return _catalogue(payload, profile.model)
