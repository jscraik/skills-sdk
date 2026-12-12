"""Independent trial requests and the actual descriptor-selected adapter route."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, get_type_hints

import pytest
from matched_execution_fixtures import MatchedProvider
from pydantic import ValidationError
from test_matched_comparison import _plan
from test_matched_execution import _matched

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import (
    DimensionalJudgeAdapter,
    MatchedCaseExecution,
    MatchedCompleteProviderAdapter,
    MatchedProviderAdapter,
    MatchedStreamingProviderAdapter,
    MatchedTrialAdapters,
    MatchedVariantExecution,
    execute_matched_lane,
)
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.matched_trial import matched_trial_identity
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import ProviderAdapterChunk, ProviderAdapterComplete, ProviderAdapterTerminal

type _ObservedTrials = tuple[
    MatchedExecutionReceipt, list[ProviderExecutionRequest], dict[str, ProviderAdapterComplete], list[str]
]


class RecordingProvider:
    """Simulate an idempotent host without counting cached requests as fresh work."""

    def __init__(
        self,
        delegate: MatchedProvider,
        requests: list[ProviderExecutionRequest],
        cache: dict[str, ProviderAdapterComplete],
    ) -> None:
        self.delegate, self.requests, self.cache = delegate, requests, cache
        self.descriptor, self.parameters = delegate.descriptor, delegate.parameters

    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        self.requests.append(request)
        if request.idempotency_key_sha256 not in self.cache:
            self.cache[request.idempotency_key_sha256] = await self.delegate.complete(request, input_payload)
        return self.cache[request.idempotency_key_sha256]

    async def cleanup(self) -> None:
        await self.delegate.cleanup()


@pytest.fixture(scope="module")
def observed_trials(tmp_path_factory: pytest.TempPathFactory) -> _ObservedTrials:
    plan, calibrations, batch, events = _matched(tmp_path_factory.mktemp("matched-trials"), trials=2)
    requests: list[ProviderExecutionRequest] = []
    cache: dict[str, ProviderAdapterComplete] = {}

    def record(provider: MatchedProvider) -> RecordingProvider:
        return RecordingProvider(provider, requests, cache)

    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, _map_trial_providers(batch, record)))
    assert receipt.status == "completed"
    return receipt, requests, cache, events


def _map_trial_providers(
    batch: tuple[MatchedCaseExecution, ...], factory: Callable[[MatchedProvider], MatchedProviderAdapter]
) -> tuple[MatchedCaseExecution, ...]:
    return tuple(
        replace(pair, baseline=_map_variant(pair.baseline, factory), candidate=_map_variant(pair.candidate, factory))
        for pair in batch
    )


def _map_variant(
    item: MatchedVariantExecution, factory: Callable[[MatchedProvider], MatchedProviderAdapter]
) -> MatchedVariantExecution:
    return replace(
        item,
        provider=factory(_require_fixture_provider(item.provider)),
        additional_trials=tuple(
            MatchedTrialAdapters(factory(_require_fixture_provider(slot.provider)), slot.judge)
            for slot in item.additional_trials
        ),
    )


def test_trials_dispatch_and_retain_distinct_deterministic_requests(observed_trials: _ObservedTrials) -> None:
    receipt, requests, cache, events = observed_trials
    retained = [request for pair in receipt.pairs for request in (pair.baseline_request, pair.candidate_request)]
    assert retained == requests
    assert len({request.request_id for request in requests}) == len(cache) == 40
    assert events.count("provider") == receipt.provider_invocation_count == 40
    assert len({pair.case_id for pair in receipt.pairs}) == 10
    _assert_trial_identities(receipt)
    assert MatchedExecutionReceipt.model_validate_json(receipt.model_dump_json()) == receipt


def _assert_trial_identities(receipt: MatchedExecutionReceipt) -> None:
    assert receipt.plan is not None and receipt.lane is not None
    for pair in receipt.pairs:
        for variant in ("baseline", "candidate"):
            request = getattr(pair, f"{variant}_request")
            assert (request.request_id, request.idempotency_key_sha256) == matched_trial_identity(
                receipt.plan.digest, receipt.lane, pair.case_id, variant, pair.trial_index
            )


@pytest.mark.parametrize(
    "mutation", ["request_id", "idempotency", "trial", "variant", "input", "case", "candidate", "capability"]
)
def test_forged_retained_trial_request_rejected_then_recovers(observed_trials: _ObservedTrials, mutation: str) -> None:
    receipt = observed_trials[0]
    raw = receipt.model_dump(mode="json")
    _forge_trial_request(raw["pairs"], mutation)
    with pytest.raises(ValidationError):
        MatchedExecutionReceipt.model_validate(raw)
    with pytest.raises(ContractError, match=r"^contract_validation_failed:"):
        SchemaRegistry().validate("matched-execution.v1", raw)
    forged = receipt.model_copy(update={"pairs": tuple(raw["pairs"])})
    with pytest.raises(ValidationError):
        MatchedExecutionReceipt.model_validate(forged)
    assert MatchedExecutionReceipt.model_validate(receipt) == receipt
    SchemaRegistry().validate("matched-execution.v1", receipt.model_dump(mode="json"))


def _forge_trial_request(pairs: list[dict[str, Any]], mutation: str) -> None:
    target = pairs[0]["baseline_request"]
    if mutation == "trial":
        pairs[0]["baseline_request"] = pairs[1]["baseline_request"]
    elif mutation == "variant":
        pairs[0]["baseline_request"] = pairs[0]["candidate_request"]
    elif mutation == "candidate":
        target["candidate"]["source_revision"] = "other-revision"
    else:
        field, value = _REQUEST_FORGERIES[mutation]
        target[field] = value


_REQUEST_FORGERIES = {
    "request_id": ("request_id", "reused-request"),
    "idempotency": ("idempotency_key_sha256", "0" * 64),
    "input": ("input_sha256", "0" * 64),
    "case": ("case_id", "other-case"),
    "capability": ("declared_capability", "embedding"),
}


class StreamingProvider:
    """Implement only the public stream-mode matched protocol, with explicit close proof."""

    def __init__(self, delegate: MatchedProvider, *, change_source: Path | None = None) -> None:
        self.descriptor = delegate.descriptor.model_copy(update={"mode": "stream"})
        self.parameters = delegate.parameters
        self.events = delegate.events
        self.change_source = change_source

    async def stream(
        self, request: ProviderExecutionRequest, input_payload: object
    ) -> AsyncIterator[ProviderAdapterChunk | ProviderAdapterTerminal]:
        del request, input_payload
        self.events.append("stream_open")

        return self._output()

    async def _output(self) -> AsyncIterator[ProviderAdapterChunk | ProviderAdapterTerminal]:
        try:
            self.events.append("stream_pull")
            if self.change_source is not None:
                self.change_source.write_text("Changed during a pull.\n")
            yield ProviderAdapterChunk("behavior preserved")
            self.events.append("stream_pull")
            yield ProviderAdapterTerminal(evidence_refs=("evidence/stream.json",))
        finally:
            self.events.append("stream_closed")

    async def cleanup(self) -> None:
        self.events.append("stream_cleanup")


def _stream_plan(plan: MatchedComparisonPlan) -> MatchedComparisonPlan:
    """Explicitly freeze local pull streaming without changing cloud controls."""
    raw = plan.model_dump(mode="json")
    raw["lanes"][0]["generator_mode"] = "stream"
    return MatchedComparisonPlan.model_validate(raw)


def test_public_matched_protocols_describe_required_parameters_and_dimensional_judge() -> None:
    hints = get_type_hints(MatchedVariantExecution)
    assert hints["provider"] == MatchedProviderAdapter
    assert hints["judge"] is DimensionalJudgeAdapter
    for protocol in (MatchedCompleteProviderAdapter, MatchedStreamingProviderAdapter):
        assert "parameters" in get_type_hints(protocol)


def test_stream_only_adapters_execute_all_trials_and_close_each_iterator(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)

    streaming = _map_trial_providers(batch, StreamingProvider)
    receipt = asyncio.run(execute_matched_lane(_stream_plan(plan), "local", calibrations, streaming))
    assert receipt.status == "completed"
    assert receipt.provider_invocation_count == receipt.judge_invocation_count == 40
    assert events.count("stream_open") == events.count("stream_closed") == events.count("stream_cleanup") == 40
    assert events.count("stream_pull") == 80
    assert "provider" not in events


def test_source_mutation_during_stream_blocks_before_judge_and_recovers(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    source = _require_fixture_context(batch[0].baseline).root / "shared.md"
    original = source.read_bytes()
    provider = _require_fixture_provider(batch[0].baseline.provider)
    broken = replace(batch[0].baseline, provider=StreamingProvider(provider, change_source=source))
    modified = (replace(batch[0], baseline=broken), *batch[1:])
    blocked = asyncio.run(execute_matched_lane(_stream_plan(plan), "local", calibrations, modified))
    assert blocked.blocker is not None
    assert blocked.status == "blocked" and blocked.blocker.code == "matched_plugin_source_changed"
    assert blocked.provider_invocation_count == 1 and blocked.judge_invocation_count == 0
    assert events == ["stream_open", "stream_pull", "stream_closed", "stream_cleanup"]
    source.write_bytes(original)
    events.clear()
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


@pytest.mark.parametrize("drift", ["parameters", "descriptor"])
def test_stream_open_settings_drift_blocks_before_first_pull_and_recovers(tmp_path: Path, drift: str) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)

    baseline = batch[0].baseline
    broken = replace(baseline, provider=_DriftingStream(_require_fixture_provider(baseline.provider), drift))
    modified = (replace(batch[0], baseline=broken), *batch[1:])
    blocked = asyncio.run(execute_matched_lane(_stream_plan(plan), "local", calibrations, modified))
    assert blocked.blocker is not None
    assert blocked.status == "blocked" and blocked.blocker.code == "matched_execution_incomplete"
    assert blocked.provider_invocation_count == 1 and blocked.judge_invocation_count == 0
    assert events == ["stream_open", "stream_cleanup"]
    events.clear()
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


class _DriftingStream(StreamingProvider):
    def __init__(self, delegate: MatchedProvider, drift: str) -> None:
        super().__init__(delegate)
        self.drift = drift

    async def stream(
        self, request: ProviderExecutionRequest, input_payload: object
    ) -> AsyncIterator[ProviderAdapterChunk | ProviderAdapterTerminal]:
        iterator = await super().stream(request, input_payload)
        if self.drift == "parameters":
            self.parameters = self.parameters.model_copy(update={"trial_count": 3})
        else:
            self.descriptor = self.descriptor.model_copy(update={"mode": "complete"})
        return iterator


@pytest.mark.parametrize("position", ["baseline", "candidate", "trial", "later_case"])
def test_mixed_mode_blocks_without_a_completed_comparison_and_recovers(tmp_path: Path, position: str) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    broken = _mixed_mode_batch(batch, position)
    result = asyncio.run(execute_matched_lane(plan, "local", calibrations, broken))
    assert result.status == "blocked" and result.summary is None
    assert "stream_open" not in events
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


@pytest.mark.parametrize("mode", [None, True, "", "unsupported", " stream "])
@pytest.mark.parametrize("form", ["raw", "json", "copy", "construct"])
def test_plan_rejects_noncanonical_generator_mode(mode: object, form: str) -> None:
    good = _plan()
    raw = good.model_dump(mode="json")
    raw["lanes"][0]["generator_mode"] = mode
    with pytest.raises(ValueError):
        if form == "json":
            MatchedComparisonPlan.model_validate_json(json.dumps(raw))
        else:
            MatchedComparisonPlan.model_validate(_generator_mode_input(good, raw, form))
    with pytest.raises(ContractError):
        SchemaRegistry().validate("matched-comparison-plan.v1", raw)
    assert MatchedComparisonPlan.model_validate(good) == good


def test_mode_is_required_and_changes_plan_commitment() -> None:
    good = _plan()
    raw = good.model_dump(mode="json")
    del raw["lanes"][0]["generator_mode"]
    with pytest.raises(ValueError):
        MatchedComparisonPlan.model_validate(raw)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("matched-comparison-plan.v1", raw)
    raw["lanes"][0]["generator_mode"] = "stream"
    streaming = MatchedComparisonPlan.model_validate(raw)
    assert streaming.digest != good.digest
    SchemaRegistry().validate("matched-comparison-plan.v1", raw)


def _mixed_mode_batch(batch: tuple[Any, ...], position: str) -> tuple[Any, ...]:
    index = -1 if position == "later_case" else 0
    role = "baseline" if position in {"baseline", "trial"} else "candidate"
    item = getattr(batch[index], role)
    if position == "trial":
        later = item.additional_trials[0]
        changed = replace(item, additional_trials=(replace(later, provider=StreamingProvider(later.provider)),))
    else:
        changed = replace(item, provider=StreamingProvider(item.provider))
    broken = list(batch)
    broken[index] = replace(batch[index], **{role: changed})
    return tuple(broken)


def _generator_mode_input(good: MatchedComparisonPlan, raw: dict[str, Any], form: str) -> object:
    if form == "copy":
        return good.model_copy(update=raw)
    if form == "construct":
        return MatchedComparisonPlan.model_construct(**raw)
    return raw


@pytest.mark.parametrize("children", [2, 9])
def test_complete_plugin_executes_exactly_ten_cases(children: int, tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path, child_count=children)
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
    assert receipt.status == "completed" and len(receipt.pairs) == 20
    assert receipt.plan is not None
    assert len(receipt.plan.plugin_scope.candidate.skills) == children
    assert receipt.plan is not None
    assert len(receipt.plan.plugin_scope.cases[-1].selected_skill_paths) == children
    assert len(receipt.calibrations[0].targets) == children
    assert receipt.provider_invocation_count == receipt.judge_invocation_count == 40
    assert events.count("provider") == events.count("dimensional_judge") == 40
    assert not receipt.promotion_authorized and not receipt.external_authenticity_verified


def test_missing_plugin_safety_blocks_before_callbacks_and_recovers(tmp_path: Path) -> None:
    plan, calibrations, batch, events = _matched(tmp_path)
    last = batch[-1]
    candidate = replace(
        last.candidate, plugin_context=replace(_require_fixture_context(last.candidate), safety_evidence=None)
    )
    blocked = asyncio.run(
        execute_matched_lane(plan, "local", calibrations, (*batch[:-1], replace(last, candidate=candidate)))
    )
    assert blocked.blocker is not None
    assert blocked.status == "blocked" and blocked.blocker.code == "matched_plugin_safety_evidence_required"
    assert blocked.provider_invocation_count == blocked.judge_invocation_count == 0 and not events
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


@pytest.mark.parametrize("change", ["sibling", "shared", "mode", "opposite_variant"])
def test_callback_plugin_drift_blocks_then_restored_source_recovers(change: str, tmp_path: Path) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path, child_count=2)
    item, source = _drift_source(batch, change)
    content, mode = source.read_bytes(), source.stat().st_mode & 0o777
    original = _change_source_on_completion(_require_fixture_provider(item.provider), source, content, mode, change)
    try:
        blocked = asyncio.run(execute_matched_lane(plan, "local", calibrations, batch))
        assert blocked.blocker is not None
        assert blocked.status == "blocked" and blocked.blocker.code == "matched_plugin_source_changed"
        assert not blocked.promotion_authorized
    finally:
        source.write_bytes(content)
        source.chmod(mode)
        object.__setattr__(item.provider, "complete", original)
    assert asyncio.run(execute_matched_lane(plan, "local", calibrations, batch)).status == "completed"


def _drift_source(batch: tuple[MatchedCaseExecution, ...], change: str) -> tuple[MatchedVariantExecution, Path]:
    item = batch[-1].candidate if change == "opposite_variant" else batch[0].candidate
    context = _require_fixture_context(batch[0].baseline if change == "opposite_variant" else item)
    relative = "skills/supplement-1/SKILL.md" if change == "sibling" else "shared.md"
    return item, context.root / relative


def _change_source_on_completion(
    provider: MatchedProvider, source: Path, content: bytes, mode: int, change: str
) -> Callable[[ProviderExecutionRequest, object], Awaitable[ProviderAdapterComplete]]:
    original = provider.complete

    async def changed(request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        result = await original(request, input_payload)
        if change == "mode":
            source.chmod(mode ^ 0o100)
        else:
            source.write_bytes(content + b"\nChanged plugin instructions.\n")
        return result

    object.__setattr__(provider, "complete", changed)
    return original


def _require_fixture_provider(adapter: MatchedProviderAdapter) -> MatchedProvider:
    assert isinstance(adapter, MatchedProvider)
    return adapter


def _require_fixture_context(item: MatchedVariantExecution) -> PluginExecutionContext:
    assert item.plugin_context is not None
    return item.plugin_context
