"""Parse reuse retains closed-loader rejection and operation ownership."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
import yaml

from skills_sdk.validation import yaml_cache as cache_module
from skills_sdk.validation.safe_yaml import _ClosedLoader
from skills_sdk.validation.yaml_cache import load_closed_yaml, yaml_parse_scope


def _observe(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = yaml.load

    def counted(text: str, Loader: type[yaml.SafeLoader]) -> object:
        calls.append(text)
        return original(text, Loader=Loader)

    monkeypatch.setattr(yaml, "load", counted)
    return calls


def test_exact_text_reuse_returns_independent_values(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    with yaml_parse_scope():
        first = load_closed_yaml("a: [one]")
        assert isinstance(first, dict) and isinstance(first["a"], list)
        first["a"].append("changed")
        assert load_closed_yaml("a: [one]") == {"a": ["one"]}
        assert load_closed_yaml("a: [two]") == {"a": ["two"]}
    assert len(calls) == 2
    load_closed_yaml("a: [one]")
    load_closed_yaml("a: [one]")
    assert len(calls) == 4


@pytest.mark.parametrize(
    "text",
    [
        "a: 1\na: 2",
        "a: &a [one]\nb: *a",
        "a: [unterminated",
        "1: value",
        "a: !!python/object:object {}",
        "a: " + "[" * 130 + "0" + "]" * 130,
        "a: [" + ",".join("0" for _ in range(20001)) + "]",
        "a: \ud800",
    ],
)
def test_invalid_input_is_never_cached(text: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    with yaml_parse_scope():
        for _ in range(2):
            with pytest.raises(yaml.YAMLError):
                load_closed_yaml(text)
        assert load_closed_yaml("a: [0]") == {"a": [0]}
    assert len(calls) == 3


def test_entry_and_byte_limits_evict_and_oversized_input_bypasses(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    monkeypatch.setattr(cache_module, "_MAX_ENTRIES", 2)
    monkeypatch.setattr(cache_module, "_MAX_RETAINED_BYTES", 4096)
    with yaml_parse_scope():
        cache = _require_retained_cache()
        for text in ("a: 1", "a: 2", "a: 3", "a: 1"):
            load_closed_yaml(text)
        assert len(calls) == 4
        assert len(cache.entries) <= 2 and cache.retained_bytes <= 4096
        _assert_excluded_from_cache(cache)
        assert len(calls) == 8
    _assert_released(cache)


def _require_retained_cache() -> cache_module._YamlCache:
    cache = cache_module._CURRENT.get()
    assert cache is not None
    return cache


def _assert_excluded_from_cache(cache: cache_module._YamlCache) -> None:
    expanded = "a: [" + ",".join("word" for _ in range(200)) + "]"
    oversized = "a: " + "x" * 65537
    for text in (expanded, oversized):
        load_closed_yaml(text)
        load_closed_yaml(text)
        assert text not in cache.entries


def _assert_released(cache: cache_module._YamlCache) -> None:
    assert not cache.active and not cache.entries and cache.retained_bytes == 0


def test_nested_scope_and_exception_restore_and_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    with yaml_parse_scope():
        outer = _require_retained_cache()
        load_closed_yaml("a: 1")
        with pytest.raises(RuntimeError), yaml_parse_scope():
            inner = _require_retained_cache()
            load_closed_yaml("a: 1")
            raise RuntimeError("stop")
        assert not inner.active and not inner.entries
        assert cache_module._CURRENT.get() is outer
        load_closed_yaml("a: 1")
    assert len(calls) == 2 and not outer.active and not outer.entries
    assert outer.owner is None and outer.policy == ()
    assert cache_module._CURRENT.get() is None


def test_optional_reuse_keeps_owner_cache_until_outer_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    with yaml_parse_scope():
        outer = _require_retained_cache()
        load_closed_yaml("a: 1")
        with pytest.raises(RuntimeError), yaml_parse_scope(reuse_current=True):
            assert cache_module._CURRENT.get() is outer
            load_closed_yaml("a: 1")
            raise RuntimeError("stop")
        assert outer.active
        load_closed_yaml("a: 1")
    assert len(calls) == 1
    assert not outer.active and not outer.entries and outer.owner is None


def test_optional_reuse_does_not_borrow_parent_task_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)

    async def run() -> None:
        with yaml_parse_scope():
            load_closed_yaml("a: 1")
            await asyncio.create_task(_load_in_reused_scope())
            load_closed_yaml("a: 1")

    asyncio.run(run())
    assert len(calls) == 2


async def _load_in_reused_scope() -> None:
    with yaml_parse_scope(reuse_current=True):
        load_closed_yaml("a: 1")
        load_closed_yaml("a: 1")


def test_byte_budget_evicts_before_entry_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    monkeypatch.setattr(cache_module, "_MAX_RETAINED_BYTES", 2048)
    with yaml_parse_scope():
        for text in ("a: 1", "a: 2", "a: 1"):
            load_closed_yaml(text)
        cache = _require_retained_cache()
        assert len(cache.entries) == 1 and cache.retained_bytes <= 2048
    assert len(calls) == 3


def test_inherited_context_after_exit_is_inactive(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    asyncio.run(_load_after_scope_exits())
    assert len(calls) == 3


async def _load_after_scope_exits() -> None:
    released = asyncio.Event()

    async def child() -> None:
        await released.wait()
        inherited = _require_retained_cache()
        assert not inherited.active and inherited.owner is None and not inherited.entries
        load_closed_yaml("a: 1")
        load_closed_yaml("a: 1")

    with yaml_parse_scope():
        load_closed_yaml("a: 1")
        task = asyncio.create_task(child())
    released.set()
    await task


def test_timestamps_bypass_retention_of_unaccounted_timezone_objects(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    text = "a: [" + ",".join("2026-01-01T00:00:00+01:00" for _ in range(1000)) + "]"
    with yaml_parse_scope():
        assert load_closed_yaml(text) == load_closed_yaml(text)
        cache = _require_retained_cache()
        assert not cache.entries and cache.retained_bytes == 0
    assert len(calls) == 2


def test_loader_policy_change_invalidates_cached_value(monkeypatch: pytest.MonkeyPatch) -> None:
    with yaml_parse_scope():
        assert load_closed_yaml("a: 1") == {"a": 1}
        constructors = dict(_ClosedLoader.yaml_constructors)
        constructors["tag:yaml.org,2002:int"] = lambda loader, node: 99
        monkeypatch.setattr(_ClosedLoader, "yaml_constructors", constructors)
        assert load_closed_yaml("a: 1") == {"a": 99}


def test_child_tasks_and_threads_do_not_share_retained_values(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)

    async def run() -> None:
        with yaml_parse_scope():
            load_closed_yaml("a: 1")
            await asyncio.create_task(_load_twice())
            with ThreadPoolExecutor(max_workers=1) as pool:
                assert pool.submit(load_closed_yaml, "a: 1").result() == {"a": 1}
            load_closed_yaml("a: 1")

    asyncio.run(run())
    assert len(calls) == 4


async def _load_twice() -> None:
    load_closed_yaml("a: 1")
    load_closed_yaml("a: 1")


async def _cancelled_task_scope() -> cache_module._YamlCache:
    retained: list[cache_module._YamlCache] = []
    started = asyncio.Event()
    task = asyncio.create_task(_seed_retained_scope(retained, started))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    return retained[0]


async def _seed_retained_scope(retained: list[cache_module._YamlCache], started: asyncio.Event) -> None:
    with yaml_parse_scope():
        cache = _require_retained_cache()
        assert cache is not None
        retained.append(cache)
        load_closed_yaml("a: 1")
        started.set()
        await asyncio.Event().wait()


def test_cancelled_task_releases_retained_values(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _observe(monkeypatch)
    retained = asyncio.run(_cancelled_task_scope())
    _assert_released(retained)
    assert len(calls) == 1
