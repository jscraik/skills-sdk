"""Parse explicit Codex profile bytes without loading host resources or secrets.

This private input boundary is not execution evidence. Catalogue resolution,
effective execution settings and matched-candidate binding belong to admission.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import tomllib
from dataclasses import dataclass
from typing import Literal, TypeGuard, cast
from urllib.parse import SplitResult, urlsplit

from skills_sdk.core.errors import ContractError

_MAX_PROFILE_BYTES = 65_536
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*(?:/[A-Za-z0-9][A-Za-z0-9._+-]*)*(?::[A-Za-z0-9][A-Za-z0-9._+-]*)?")
_PROVIDER = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_SECRET = re.compile(r"(?:^|[^a-z0-9])(?:bearer\s|sk-|ghp_|github_pat_|xoxb-|xoxp-|AKIA)", re.IGNORECASE)
_STRINGS = {
    "model",
    "model_provider",
    "model_catalog_json",
    "default_permissions",
    "approval_policy",
    "approvals_reviewer",
    "model_reasoning_summary",
    "model_reasoning_effort",
    "web_search",
}
_BOOLEANS = {"hide_agent_reasoning"}
_TABLES = {"features", "mcp_servers", "model_providers"}
_FEATURES = {"plugins", "skill_mcp_dependency_install", "apps", "code_mode", "code_mode_only"}
_MCP_FIELDS = {"enabled", "required", "url", "command", "args"}
_PROVIDER_FIELDS = {"name", "base_url", "wire_api", "env_key"}
_SETTING_FIELDS = _STRINGS - {"model", "model_provider", "model_catalog_json"} | _BOOLEANS
_CLOSED_SETTINGS = {
    "approval_policy": {"untrusted", "on-request", "never"},
    "approvals_reviewer": {"user", "auto_review", "guardian_subagent"},
    "model_reasoning_summary": {"auto", "concise", "detailed", "none"},
    "web_search": {"disabled", "cached", "indexed", "live"},
}


@dataclass(frozen=True, slots=True)
class _ParsedCodexProfile:
    """Secret-free selection metadata, explicitly short of effective settings."""

    lane: Literal["local", "cloud"]
    profile_sha256: str
    model: str
    provider: str
    requires_catalogue: bool
    declares_provider: bool


def _invalid() -> ContractError:
    return ContractError("invalid_model_profile", "profile requires supported, explicit, secret-free TOML inputs")


def _parse_codex_defaults(payload: bytes | None) -> dict[str, object]:
    """Read caller-supplied defaults without falling back to runtime settings."""
    if payload is None:
        return {}
    if not _valid_profile_bytes(payload):
        raise _invalid()
    try:
        data = tomllib.loads(payload.decode("utf-8"))
        if set(data) - _SETTING_FIELDS:
            raise _invalid()
        _validate_settings(data)
        return data
    except (ValueError, TypeError, RecursionError):
        raise _invalid() from None


def _valid_profile_bytes(value: object) -> bool:
    return type(value) is bytes and 0 < len(value) <= _MAX_PROFILE_BYTES


def _text(value: object) -> TypeGuard[str]:
    return type(value) is str and 0 < len(value) <= 4096 and value == value.strip() and _public_profile_text(value)


def _public_profile_text(value: str) -> bool:
    return not any(ord(character) < 32 for character in value) and not _SECRET.search(value)


def _validate_settings(data: dict[str, object]) -> None:
    """Check the bounded adapter's supported options without resolving host policy."""
    if not _text_fields_match(data, _SETTING_FIELDS - _BOOLEANS):
        raise _invalid()
    if not _boolean_fields_match(data):
        raise _invalid()
    if not _closed_settings_match(data):
        raise _invalid()


def _text_fields_match(data: dict[str, object], fields: set[str]) -> bool:
    return all(_text(data[key]) for key in fields & data.keys())


def _boolean_fields_match(data: dict[str, object]) -> bool:
    return all(type(data[key]) is bool for key in _BOOLEANS & data.keys())


def _closed_settings_match(data: dict[str, object]) -> bool:
    return all(data[key] in choices for key, choices in _CLOSED_SETTINGS.items() if key in data)


def _disabled_mcp(value: object) -> None:
    if type(value) is not dict or len(value) > 64:
        raise _invalid()
    for name, entry in value.items():
        _validate_disabled_server(name, entry)


def _validate_disabled_server(name: object, entry: object) -> None:
    if not _disabled_server_has_supported_fields(name, entry):
        raise _invalid()
    server = cast(dict[str, object], entry)
    if not _server_is_disabled(server):
        raise _invalid()
    if not _text_fields_match(server, {"url", "command"}) or not _valid_disabled_args(server.get("args", [])):
        raise _invalid()


def _disabled_server_has_supported_fields(name: object, entry: object) -> bool:
    return _text(name) and type(entry) is dict and not (set(entry) - _MCP_FIELDS)


def _server_is_disabled(server: dict[str, object]) -> bool:
    return server.get("enabled") is False and server.get("required", False) is False


def _valid_disabled_args(args: object) -> bool:
    return type(args) is list and len(args) <= 32 and all(map(_text, args))


def _providers(value: object, selected: str) -> bool:
    if type(value) is not dict or len(value) > 16:
        raise _invalid()
    for name, entry in value.items():
        _validate_provider(name, entry)
    return selected in value


def _validate_provider(name: object, entry: object) -> None:
    if not _valid_provider_name(name) or type(entry) is not dict:
        raise _invalid()
    if set(entry) - _PROVIDER_FIELDS or not all(map(_text, entry.values())):
        raise _invalid()
    fields = cast(dict[str, object], entry)
    _validate_provider_endpoint(fields)
    _require_environment_reference(fields)


def _require_environment_reference(entry: dict[str, object]) -> None:
    if "env_key" in entry and not re.fullmatch(r"[A-Z_][A-Z0-9_]{0,127}", cast(str, entry["env_key"])):
        raise _invalid()


def _valid_provider_name(name: object) -> bool:
    return _text(name) and _PROVIDER.fullmatch(name) is not None


def _validate_provider_endpoint(entry: dict[str, object]) -> None:
    if entry.get("wire_api") not in {"responses", "chat"} or not entry.get("base_url"):
        raise _invalid()
    endpoint = urlsplit(cast(str, entry["base_url"]))
    _validate_authority(endpoint.netloc, endpoint.hostname)
    port = endpoint.port
    if not _plain_endpoint(endpoint) or port == 0:
        raise _invalid()


def _plain_endpoint(endpoint: SplitResult) -> bool:
    if endpoint.scheme not in {"http", "https"} or not endpoint.hostname:
        return False
    return _endpoint_references_are_clear(endpoint)


def _endpoint_references_are_clear(endpoint: SplitResult) -> bool:
    return endpoint.username is None and endpoint.password is None and not endpoint.query and not endpoint.fragment


def _validate_authority(authority: str, hostname: str | None) -> None:
    """Reject malformed endpoints without resolving DNS or contacting a provider."""
    if not hostname or not _well_formed_authority(authority):
        raise _invalid()
    if ":" in hostname:
        _validate_ipv6_authority(authority, hostname)
    else:
        _validate_dns_or_ipv4_host(hostname)


def _well_formed_authority(authority: str) -> bool:
    return not authority.endswith(":") and not any(character.isspace() for character in authority)


def _validate_ipv6_authority(authority: str, hostname: str) -> None:
    if "%" in hostname or not re.fullmatch(
        r"\[" + re.escape(hostname) + r"\](?::[0-9]+)?", authority, flags=re.IGNORECASE
    ):
        raise _invalid()
    ipaddress.IPv6Address(hostname)


def _validate_dns_or_ipv4_host(hostname: str) -> None:
    name = hostname.encode("idna").decode("ascii").removesuffix(".")
    if len(name) > 253 or not all(map(_valid_dns_label, name.split("."))):
        raise _invalid()
    if _numeric_ipv4_host(name):
        ipaddress.IPv4Address(name)


def _valid_dns_label(label: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) is not None


def _numeric_ipv4_host(name: str) -> bool:
    return all(character in "0123456789." for character in name) and "." in name


def _validate_profile(data: dict[str, object]) -> None:
    if set(data) - (_STRINGS | _BOOLEANS | _TABLES):
        raise _invalid()
    if not _text_fields_match(data, _STRINGS):
        raise _invalid()
    _validate_settings(data)
    _validate_model_selection(data.get("model"), data.get("model_provider"))
    _require_disabled_features(data.get("features", {}))
    _disabled_mcp(data.get("mcp_servers", {}))


def _validate_model_selection(model: object, provider: object) -> None:
    if not _valid_model_name(model):
        raise _invalid()
    if not _valid_provider_name(provider) or len(cast(str, provider)) > 64:
        raise _invalid()


def _valid_model_name(model: object) -> bool:
    return _text(model) and _MODEL.fullmatch(model) is not None and len(model) <= 128


def _require_disabled_features(features: object) -> None:
    if type(features) is not dict or set(features) - _FEATURES or not all(map(_literal_false, features.values())):
        raise _invalid()


def _literal_false(value: object) -> bool:
    return value is False


def _parse_codex_profile(payload: bytes, lane: Literal["local", "cloud"]) -> _ParsedCodexProfile:
    """Capture selection from supplied bytes; never resolve paths or environment.

    Unknown executable settings, enabled integrations and inline credentials are
    rejected. A declared catalogue or inherited provider remains a dependency,
    not a silently accepted effective model configuration.
    """
    if not _valid_profile_bytes(payload) or not _valid_lane(lane):
        raise _invalid()
    try:
        data = tomllib.loads(payload.decode("utf-8"))
        _validate_profile(data)
        return _parsed_selection(payload, lane, data)
    except (ValueError, TypeError, RecursionError, KeyError):
        raise _invalid() from None


def _valid_lane(lane: object) -> bool:
    return type(lane) is str and lane in {"local", "cloud"}


def _parsed_selection(payload: bytes, lane: Literal["local", "cloud"], data: dict[str, object]) -> _ParsedCodexProfile:
    provider = cast(str, data["model_provider"])
    declared = _providers(data.get("model_providers", {}), provider)
    return _ParsedCodexProfile(
        lane,
        hashlib.sha256(payload).hexdigest(),
        cast(str, data["model"]),
        provider,
        "model_catalog_json" in data,
        declared,
    )
