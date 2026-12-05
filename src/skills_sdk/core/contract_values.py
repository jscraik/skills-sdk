"""Primitive values shared across portable SDK contracts.

Validation, receipt projection, and digest generation use these helpers without
depending on registry loaders, model families, or host state.
"""

from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ContractError(ValueError):
    """A stable, machine-readable contract error."""

    code: str
    message: str
    details: tuple[Any, ...] = ()

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class _ContentDigestFile(Protocol):
    @property
    def path(self) -> str: ...

    @property
    def sha256(self) -> str: ...


def canonical_json_sha256(value: object) -> str:
    """Return the SHA-256 digest of one canonical JSON value."""

    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def candidate_content_sha256(files: Iterable[_ContentDigestFile]) -> str:
    """Hash the ordered portable path and blob digest pairs for a candidate."""

    digest = hashlib.sha256()
    for item in files:
        digest.update(item.path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(item.sha256.encode("ascii"))
        digest.update(b"\0")
    return digest.hexdigest()


type JsonValue = str | int | float | bool | dict[str, "JsonValue"] | list["JsonValue"] | None
MAX_JSON_NESTING_DEPTH = 100
_MAX_JSON_VALUES = 4_194_304


@dataclass
class _JsonNormalization:
    remaining: int
    active: set[int] = field(default_factory=set)

    def consume(self) -> None:
        if self.remaining == 0:
            raise ContractError("invalid_json_value", "schema payload exceeds the maximum JSON value count")
        self.remaining -= 1


def _require_json_value(value: object) -> JsonValue:
    """Normalize JSON-compatible input with a budget for each occurrence visited."""
    return _normalize_value(value, _JsonNormalization(_MAX_JSON_VALUES), 0)


def _normalize_value(value: object, state: _JsonNormalization, depth: int) -> JsonValue:
    state.consume()
    _check_json_limits(value, depth)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (Mapping, Sequence)):
        return _normalize_container(value, state, depth)
    raise ContractError("invalid_json_value", "schema payload must contain only JSON-compatible values")


def _check_json_limits(value: object, depth: int) -> None:
    if depth > MAX_JSON_NESTING_DEPTH:
        raise ContractError("invalid_json_value", "schema payload exceeds the maximum JSON nesting depth")
    if isinstance(value, float) and not math.isfinite(value):
        raise ContractError("invalid_json_value", "schema payload cannot contain non-finite numbers")
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise ContractError("invalid_json_value", "schema payload must contain only JSON-compatible values")


def _normalize_container(
    value: Mapping[object, object] | Sequence[object], state: _JsonNormalization, depth: int
) -> JsonValue:
    container_id = id(value)
    if container_id in state.active:
        raise ContractError("invalid_json_value", "schema payload cannot contain cyclic containers")
    state.active.add(container_id)
    try:
        if isinstance(value, Mapping):
            return _normalize_object(value, state, depth + 1)
        return [_normalize_value(item, state, depth + 1) for item in value]
    finally:
        state.active.remove(container_id)


def _normalize_object(value: Mapping[object, object], state: _JsonNormalization, depth: int) -> dict[str, JsonValue]:
    normalized: dict[str, JsonValue] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ContractError("invalid_json_value", "JSON object keys must be strings")
        normalized[str(key)] = _normalize_value(item, state, depth)
    return normalized


def _is_payload_sequence(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray, memoryview))


def _freeze_payload(value: Any) -> Any:
    """Copy JSON-shaped receipt data into recursively immutable containers."""

    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_payload(item) for key, item in value.items()})
    return _freeze_collection(value)


def _freeze_collection(value: Any) -> Any:
    if _is_payload_sequence(value):
        return tuple(_freeze_payload(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze_payload(item) for item in value)
    return value


def _json_payload(value: Any) -> Any:
    """Restore validated immutable JSON containers before canonical hashing."""

    if isinstance(value, Mapping):
        return {key: _json_payload(item) for key, item in value.items()}
    if _is_payload_sequence(value):
        return [_json_payload(item) for item in value]
    return value


def require_portable_relative_path(value: str) -> PurePosixPath:
    """Return a normalized relative POSIX path or raise a typed error."""
    if _invalid_path_text(value):
        raise ContractError("invalid_portable_path", "path must be a non-empty POSIX path")
    path = PurePosixPath(value)
    if _escapes_relative_root(path):
        raise ContractError("invalid_portable_path", "path must be relative and cannot escape its root")
    normalized = path.as_posix()
    if normalized != value or normalized in {".", ""}:
        raise ContractError("invalid_portable_path", "path must already be normalized")
    return path


def _invalid_path_text(value: str) -> bool:
    return (
        not value
        or not value.strip()
        or "\\" in value
        or any(unicodedata.category(char) in {"Cc", "Cf"} for char in value)
    )


def _escapes_relative_root(path: PurePosixPath) -> bool:
    return path.is_absolute() or ".." in path.parts or bool(path.parts and ":" in path.parts[0])
