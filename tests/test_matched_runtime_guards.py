"""Whole-plugin guards fail closed before and around matched callbacks."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from matched_execution_fixtures import MatchedProvider
from test_matched_calibration import DimensionJudge
from test_matched_execution import _matched

import skills_sdk.evaluation.matched_execution as matched_execution
import skills_sdk.evaluation.plugin_safety as plugin_safety
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, MatchedVariantExecution
from skills_sdk.evaluation.matched_runtime import _callback_scope
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.plugin_safety import PluginPreExecutionSafetyEvidence
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.validation.safe_yaml import _ClosedLoader
from skills_sdk.validation.yaml_cache import load_closed_yaml, yaml_parse_scope


def test_child_callback_guard_reuses_parsing_but_recaptures_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Child callbacks parse identical documents once and still reject later drift."""
    _, _, batch, _ = _matched(tmp_path)
    item = batch[0].candidate
    guard = matched_execution._PluginGuard(item)
    parsed: list[str] = []
    _record_loader_calls(monkeypatch, parsed)
    assert item.plugin_context is not None
    source = item.plugin_context.root / "shared.md"
    asyncio.run(_run_child_callback(guard, source, parsed))


def _record_loader_calls(monkeypatch: pytest.MonkeyPatch, parsed: list[str]) -> None:
    original_load = yaml.load

    def counted(text: str, Loader: type[yaml.SafeLoader]) -> object:
        if Loader is _ClosedLoader:
            parsed.append(text)
        return original_load(text, Loader=Loader)

    monkeypatch.setattr(yaml, "load", counted)


async def _run_child_callback(guard: matched_execution._PluginGuard, source: Path, parsed: list[str]) -> None:
    async def callback() -> None:
        guard.check()
        first = list(parsed)
        assert first and len(first) == len(set(first))
        parsed.clear()
        guard.check()
        assert parsed == first
        source.write_bytes(source.read_bytes() + b"\nchanged after callback\n")
        with pytest.raises(ContractError, match="unchanged plugin source"):
            guard.check()
        assert guard.blocker_code == "matched_plugin_source_changed"

    with yaml_parse_scope():
        await asyncio.create_task(callback())


class _CapabilityTrap:
    """Record and reject every attempted access to an adapter capability."""

    def __init__(self, accesses: list[str]) -> None:
        object.__setattr__(self, "_accesses", accesses)

    def __getattribute__(self, name: str) -> object:
        if name == "_accesses":
            return object.__getattribute__(self, name)
        accesses: list[str] = object.__getattribute__(self, "_accesses")
        accesses.append(name)
        raise AssertionError(f"adapter capability was accessed: {name}")


def _replace_safety(batch: tuple[MatchedCaseExecution, ...], safety: object) -> tuple[MatchedCaseExecution, ...]:
    """Replace one late variant's whole-plugin safety input without touching source."""
    last = batch[-1]
    assert last.candidate.plugin_context is not None
    context = replace(last.candidate.plugin_context, safety_evidence=safety)
    return (*batch[:-1], replace(last, candidate=replace(last.candidate, plugin_context=context)))


def _assert_completed(
    plan: object, calibrations: tuple[object, object], batch: tuple[MatchedCaseExecution, ...]
) -> None:
    """Prove the original corrected batch remains executable after a rejection."""
    receipt = asyncio.run(matched_execution.execute_matched_lane(plan, "local", calibrations, batch))
    assert receipt.status == "completed" and len(receipt.pairs) == 20


def test_source_stale_immediately_after_preflight_never_reads_adapters_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recapture source after admission and before reading any adapter property."""
    plan, calibrations, batch, events = _matched(tmp_path)
    context = batch[0].baseline.plugin_context
    assert context is not None
    source = context.root / "shared.md"
    accesses: list[str] = []
    invalid = (_trap_baseline(batch[0], accesses), *batch[1:])
    with _stale_source_after_preflight(source, monkeypatch):
        receipt = asyncio.run(matched_execution.execute_matched_lane(plan, "local", calibrations, invalid))
        _assert_blocked_before_callbacks(receipt, "matched_plugin_source_changed", events)
        assert not accesses
    _assert_completed(plan, calibrations, batch)


class _TrappedProvider(_CapabilityTrap, MatchedProvider):
    pass


class _TrappedJudge(_CapabilityTrap, DimensionJudge):
    pass


def _trap_baseline(pair: MatchedCaseExecution, accesses: list[str]) -> MatchedCaseExecution:
    baseline = replace(pair.baseline, provider=_TrappedProvider(accesses), judge=_TrappedJudge(accesses))
    return replace(pair, baseline=baseline)


@contextmanager
def _stale_source_after_preflight(source: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    content = source.read_bytes()

    def drift() -> None:
        source.write_bytes(content + b"\nlate drift\n")

    try:
        with monkeypatch.context() as patch:
            _patch_admitted_preflight(patch, drift)
            yield
    finally:
        source.write_bytes(content)


def _patch_admitted_preflight(patch: pytest.MonkeyPatch, action: Callable[[], None]) -> None:
    original = matched_execution.preflight_matched_lane

    def after_preflight(
        plan: object, lane: str, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
    ) -> PackageSafetyBlocker | None:
        result = original(plan, lane, calibrations, executions)
        if result is None:
            action()
        return result

    patch.setattr(matched_execution, "preflight_matched_lane", after_preflight)


def _assert_blocked_before_callbacks(receipt: MatchedExecutionReceipt, code: str, events: list[str]) -> None:
    assert receipt.blocker is not None
    assert receipt.status == "blocked" and receipt.blocker.code == code
    assert receipt.provider_invocation_count == receipt.judge_invocation_count == 0
    assert not events


@pytest.mark.parametrize("shape", ["raw", "copied", "constructed"])
def test_malformed_plugin_safety_is_typed_rejection_with_zero_callbacks(shape: str, tmp_path: Path) -> None:
    """Reject malformed supplied safety consistently across all supported ingress shapes."""
    plan, calibrations, batch, events = _matched(tmp_path)
    context = batch[-1].candidate.plugin_context
    assert context is not None
    valid = context.safety_evidence
    assert isinstance(valid, PluginPreExecutionSafetyEvidence)
    malformed = _malformed_safety(valid, shape)
    invalid_batch = _replace_safety(batch, malformed)
    receipt = asyncio.run(matched_execution.execute_matched_lane(plan, "local", calibrations, invalid_batch))
    _assert_blocked_before_callbacks(receipt, "matched_plugin_safety_rejected", events)
    _assert_completed(plan, calibrations, batch)


def _malformed_safety(valid: PluginPreExecutionSafetyEvidence, shape: str) -> object:
    assert valid is not None
    if shape == "raw":
        return dict(valid.model_dump(mode="json"), promotion_authorized=True)
    if shape == "copied":
        return valid.model_copy(update={"promotion_authorized": True})
    values = {name: getattr(valid, name) for name in type(valid).model_fields}
    values["promotion_authorized"] = True
    return PluginPreExecutionSafetyEvidence.model_construct(**values)


@pytest.mark.parametrize("callback", ["provider", "judge"])
@pytest.mark.parametrize("mutation", ["source", "mode"])
def test_callback_plugin_drift_has_typed_runtime_blocker_counts_cleanup_and_recovery(
    callback: str, mutation: str, tmp_path: Path
) -> None:
    """Name source drift around either callback while preserving actual-call accounting."""
    plan, calibrations, batch, events = _matched(tmp_path)
    with _drift_after_callback(batch[0].candidate, callback, mutation):
        receipt = asyncio.run(matched_execution.execute_matched_lane(plan, "local", calibrations, batch))
        _assert_callback_drift(receipt, events, callback)
    _assert_completed(plan, calibrations, batch)


@contextmanager
def _drift_after_callback(item: MatchedVariantExecution, callback: str, mutation: str) -> Generator[None]:
    assert item.plugin_context is not None
    source = item.plugin_context.root / "shared.md"
    content, mode = source.read_bytes(), source.stat().st_mode & 0o777
    adapter, method = (item.provider, "complete") if callback == "provider" else (item.judge, "judge")
    original = getattr(adapter, method)
    action = _source_mutation(source, content, mode, mutation)
    setattr(adapter, method, _mutating_callback(original, action))
    try:
        yield
    finally:
        source.write_bytes(content)
        source.chmod(mode)
        setattr(adapter, method, original)


def _source_mutation(source: Path, content: bytes, mode: int, mutation: str) -> Callable[[], None]:
    def mutate() -> None:
        if mutation == "source":
            source.write_bytes(content + b"\nruntime drift\n")
        else:
            source.chmod(mode ^ 0o100)

    return mutate


def _mutating_callback[**P, T](
    original: Callable[P, Awaitable[T]], action: Callable[[], None]
) -> Callable[P, Awaitable[T]]:
    async def call(*args: P.args, **kwargs: P.kwargs) -> T:
        result = await original(*args, **kwargs)
        action()
        return result

    return call


def _assert_callback_drift(receipt: MatchedExecutionReceipt, events: list[str], callback: str) -> None:
    assert receipt.blocker is not None
    assert receipt.status == "blocked" and receipt.blocker.code == "matched_plugin_source_changed"
    expected_judges = 1 if callback == "provider" else 2
    assert receipt.provider_invocation_count == 2 and receipt.judge_invocation_count == expected_judges
    assert events.count("provider") == events.count("provider_cleanup") == 2
    assert events.count("dimensional_judge") == events.count("dimensional_cleanup") == expected_judges
    assert not receipt.pairs


def test_safety_becoming_stale_after_preflight_is_typed_runtime_blocker_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reassess safety at runtime and distinguish changed safety from invalid admission."""
    plan, calibrations, batch, events = _matched(tmp_path)
    with monkeypatch.context() as patch:
        _patch_admitted_preflight(patch, lambda: _expire_safety(patch))
        receipt = asyncio.run(matched_execution.execute_matched_lane(plan, "local", calibrations, batch))
        _assert_blocked_before_callbacks(receipt, "matched_plugin_safety_changed", events)
    _assert_completed(plan, calibrations, batch)


def _expire_safety(patch: pytest.MonkeyPatch) -> None:
    def stale_safety(*args: object, **kwargs: object) -> PackageSafetyBlocker:
        return PackageSafetyBlocker(
            code="plugin_safety_evidence_stale",
            message="Whole-plugin safety evidence is stale.",
        )

    patch.setattr(plugin_safety, "assess_plugin_pre_execution_safety", stale_safety)


def test_scheduled_callback_reuses_only_its_own_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[str] = []
    _record_loader_calls(monkeypatch, parsed)

    @_callback_scope
    async def check() -> None:
        assert load_closed_yaml("item: 1") == load_closed_yaml("item: 1")
        assert load_closed_yaml("item: 2") == {"item": 2}
        raise ContractError("changed", "source changed")

    for _ in range(2):
        with pytest.raises(ContractError, match="source changed"):
            asyncio.run(check())
    assert parsed == ["item: 1", "item: 2"] * 2


@pytest.mark.parametrize("method", ["complete", "stream"])
def test_provider_checks_once_before_first_delegate_read(method: str) -> None:
    from unittest.mock import Mock

    from skills_sdk.evaluation.matched_runtime import _MatchedProvider

    events: list[str] = []
    guard = Mock()
    guard.check.side_effect = lambda: events.append("guard")
    provider = _MatchedProvider(_DescriptorProbe(events), Mock(), Mock(), guard)
    with pytest.raises(ValueError, match="descriptor read"):
        asyncio.run(getattr(provider, method)(object(), {}))
    assert events == ["guard", "descriptor"]


class _DescriptorProbe:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    @property
    def descriptor(self) -> object:
        self.events.append("descriptor")
        raise ValueError("descriptor read")
