"""Bounded YAML parsing with an optional operation-owned cache."""

from __future__ import annotations

import asyncio
import sys
import threading
from collections import OrderedDict
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import date
from typing import cast

import yaml

_MAX_YAML_NODES = 20_000
_MAX_YAML_DEPTH = 128


class _ClosedLoader(yaml.SafeLoader):
    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node:
        self._check_node_budget()
        depth = getattr(self, "_node_depth", 0) + 1
        self._check_node_depth(depth)
        self._node_depth = depth
        try:
            return cast(yaml.Node, super().compose_node(parent, index))
        finally:
            self._node_depth = depth - 1

    def _check_node_budget(self) -> None:
        if self.check_event(yaml.AliasEvent):
            raise yaml.constructor.ConstructorError(
                None, None, "YAML aliases are not supported", self.peek_event().start_mark
            )
        self._node_count = getattr(self, "_node_count", 0) + 1
        if self._node_count > _MAX_YAML_NODES:
            raise yaml.constructor.ConstructorError(
                None, None, "YAML node limit exceeded", self.peek_event().start_mark
            )

    def _check_node_depth(self, depth: int) -> None:
        if depth > _MAX_YAML_DEPTH:
            raise yaml.constructor.ConstructorError(
                None, None, "YAML nesting limit exceeded", self.peek_event().start_mark
            )


def _mapping(loader: _ClosedLoader, node: yaml.MappingNode, deep: bool = False) -> dict[object, object]:
    result: dict[object, object] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise yaml.constructor.ConstructorError(
                None, None, "YAML mapping keys must be strings", key_node.start_mark
            )
        if key in result:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate YAML key: {key}", key_node.start_mark)
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_ClosedLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


_MAX_ENTRIES = 32
_MAX_INPUT_BYTES = 65_536
_MAX_RETAINED_BYTES = 2 * 1024 * 1024


def _owner() -> tuple[int, object]:
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    return threading.get_ident(), task


def _policy() -> tuple[object, ...]:
    return (
        _ClosedLoader,
        _MAX_YAML_NODES,
        _MAX_YAML_DEPTH,
        tuple(_ClosedLoader.yaml_constructors.items()),
        tuple(_ClosedLoader.yaml_multi_constructors.items()),
        tuple((key, tuple(value)) for key, value in _ClosedLoader.yaml_implicit_resolvers.items()),
        tuple(_ClosedLoader.yaml_path_resolvers.items()),
    )


def _retained_size(value: object, remaining: int, depth: int = 0) -> int:
    """Count supported parsed objects conservatively, including repeated references."""
    if depth > 128:
        return remaining + 1
    size = sys.getsizeof(value)
    if size > remaining or _retained_scalar(value):
        return size
    members = _retained_children(value)
    if members is None:
        return remaining + 1
    return _size_with_children(members, size, remaining, depth)


def _retained_scalar(value: object) -> bool:
    return type(value) in (str, bytes, bool, int, float, type(None), date)


def _retained_children(value: object) -> Iterator[object] | None:
    if type(value) is dict:
        return (part for pair in value.items() for part in pair)
    if type(value) in (list, tuple, set):
        return iter(cast(list[object] | tuple[object, ...] | set[object], value))
    return None


def _size_with_children(members: Iterator[object], size: int, remaining: int, depth: int) -> int:
    for member in members:
        size += _retained_size(member, remaining - size, depth + 1)
        if size > remaining:
            break
    return size


class _YamlCache:
    def __init__(self) -> None:
        self.owner: tuple[int, object] | None = _owner()
        self.active = True
        self.entries: OrderedDict[str, tuple[object, int]] = OrderedDict()
        self.retained_bytes = 0
        self.policy = _policy()

    def clear(self) -> None:
        self.entries.clear()
        self.retained_bytes = 0

    def load(self, text: str) -> object:
        policy = _policy()
        if policy != self.policy:
            self.clear()
            self.policy = policy
        if text in self.entries:
            self.entries.move_to_end(text)
            return deepcopy(self.entries[text][0])
        parsed = yaml.load(text, Loader=_ClosedLoader)
        self._retain(text, parsed)
        return parsed

    def _retain(self, text: str, parsed: object) -> None:
        # Include the source, parsed tree and conservative per-entry bookkeeping.
        size = sys.getsizeof(text) + 1024
        size += _retained_size(parsed, _MAX_RETAINED_BYTES - size)
        if size > _MAX_RETAINED_BYTES:
            return
        while self.entries and self._requires_eviction(size):
            _, (_, removed) = self.entries.popitem(last=False)
            self.retained_bytes -= removed
        self.entries[text] = (deepcopy(parsed), size)
        self.retained_bytes += size

    def _requires_eviction(self, size: int) -> bool:
        return len(self.entries) >= _MAX_ENTRIES or self.retained_bytes + size > _MAX_RETAINED_BYTES

    def _is_owned(self) -> bool:
        return self.active and self.owner == _owner()

    def _release(self) -> None:
        self.active = False
        self.clear()
        self.owner = None
        self.policy = ()


_CURRENT: ContextVar[_YamlCache | None] = ContextVar("sdk_yaml_operation", default=None)


@contextmanager
def yaml_parse_scope(*, reuse_current: bool = False) -> Generator[None]:
    """Own a parse cache, or explicitly borrow the current owner's live scope."""
    current = _CURRENT.get()
    if reuse_current and current is not None and current._is_owned():
        yield
        return
    cache = _YamlCache()
    token = _CURRENT.set(cache)
    try:
        yield
    finally:
        cache._release()
        _CURRENT.reset(token)


def load_closed_yaml(text: str) -> object:
    """Parse exact current text; only the owning operation may reuse its result."""
    cache = _CURRENT.get()
    if cache is None or not cache._is_owned() or not _fits_input_budget(text):
        return yaml.load(text, Loader=_ClosedLoader)
    return cache.load(text)


def _fits_input_budget(text: str) -> bool:
    return (
        type(text) is str
        and len(text) <= _MAX_INPUT_BYTES
        and len(text.encode("utf-8", errors="surrogatepass")) <= _MAX_INPUT_BYTES
    )
