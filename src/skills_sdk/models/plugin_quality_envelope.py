"""Bounded canonical JSON traversal for plugin quality evidence."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import cast

from pydantic import BaseModel

from skills_sdk.models.safety import _public_text_is_redaction_safe

_IDENTITY_KEYS = frozenset(
    {"package_id", "source_revision", "content_sha256", "mode_manifest_sha256", "sha256", "code"}
)


def bounded_json_size(value: object, limit: int) -> int:
    """Measure compact UTF-8 JSON without allocating the full encoded envelope."""
    budget = _JsonBudget(limit)
    budget.visit(value, 0)
    return limit - budget.remaining


@dataclass(slots=True)
class _JsonBudget:
    remaining: int

    def consume(self, size: int) -> None:
        self.remaining -= size
        if self.remaining < 0:
            raise ValueError("supplied assessments exceed the aggregate evidence budget")

    def visit(self, item: object, depth: int) -> None:
        if depth > 64:
            raise ValueError("assessment nesting exceeds its bound")
        if isinstance(item, Enum):
            self.visit(item.value, depth + 1)
        elif type(item) is dict:
            self.visit_mapping(cast(dict[object, object], item), depth + 1)
        elif type(item) in (list, tuple):
            self.visit_sequence(cast(list[object] | tuple[object, ...], item), depth + 1)
        else:
            self.visit_scalar_or_model(item, depth)

    def visit_mapping(self, item: dict[object, object], depth: int) -> None:
        self.consume(2 + max(0, len(item) - 1) + len(item))
        for key, member in item.items():
            if type(key) is not str:
                raise ValueError("assessment evidence requires string keys")
            self.visit(key, depth)
            self.visit(member, depth)

    def visit_sequence(self, item: list[object] | tuple[object, ...], depth: int) -> None:
        self.consume(2 + max(0, len(item) - 1))
        for member in item:
            self.visit(member, depth)

    def visit_scalar_or_model(self, item: object, depth: int) -> None:
        if type(item) is str:
            self.visit_text(item)
        elif _canonical_scalar(item):
            self.consume(len(json.dumps(item, allow_nan=False)))
        elif _sdk_model(item):
            self.visit(item.__dict__, depth + 1)
        else:
            raise ValueError("assessment evidence requires canonical JSON values")

    def visit_text(self, item: str) -> None:
        self.consume(2)
        for start in range(0, len(item), 4096):
            encoded = json.dumps(item[start : start + 4096], ensure_ascii=False).encode("utf-8")
            self.consume(len(encoded) - 2)


def _canonical_scalar(item: object) -> bool:
    return item is None or type(item) in (int, float, bool)


def _sdk_model(item: object) -> bool:
    return isinstance(item, BaseModel) and type(item).__module__.startswith("skills_sdk.")


def _envelope_is_safe(value: object, limit: int) -> bool:
    try:
        bounded_json_size(value, limit)
        return _safe_text_members(value)
    except (ValueError, TypeError, RecursionError):
        return False


def _safe_text_members(item: object) -> bool:
    if isinstance(item, str):
        return _public_text_is_redaction_safe(item)
    if isinstance(item, Enum):
        return _safe_text_members(item.value)
    if isinstance(item, BaseModel):
        return _safe_text_members(item.__dict__)
    return _safe_container_text(item)


def _safe_container_text(item: object) -> bool:
    if type(item) is dict:
        return all(map(_safe_member_pair, item.items()))
    if type(item) in (tuple, list):
        return all(map(_safe_text_members, cast(list[object] | tuple[object, ...], item)))
    return True


def _safe_member_pair(pair: tuple[object, object]) -> bool:
    return _safe_text_members(pair[0]) and _safe_text_members(pair[1])


def _reject_padded_identity(value: object) -> None:
    """Reject padded identities before Pydantic normalizes already-bounded input."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            _check_identity_members(item, pending)
        elif isinstance(item, (list, tuple)):
            pending.extend(filter(_collection, item))


def _check_identity_members(item: dict[object, object], pending: list[object]) -> None:
    for key, member in item.items():
        if _identity_key(key) and _padded_text(member):
            raise ValueError("plugin quality identities, digests and codes must not be padded")
        if _collection(member):
            pending.append(member)


def _identity_key(key: object) -> bool:
    return isinstance(key, str) and (key in _IDENTITY_KEYS or key.endswith("_sha256"))


def _padded_text(value: object) -> bool:
    return isinstance(value, str) and value != value.strip()


def _collection(value: object) -> bool:
    return isinstance(value, (dict, list, tuple))


def _reject_excess_children(value: object) -> None:
    """Read only container size before recursive request or result materialisation."""
    data = value.__dict__ if isinstance(value, BaseModel) else value
    if isinstance(data, Mapping):
        children = data.get("children")
        if isinstance(children, (list, tuple)) and len(children) > 128:
            raise ValueError("plugin quality child count exceeds 128")
