"""Provider-then-judge selected-case orchestration regressions."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Coroutine
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

import pytest
from test_live_selected_case import (
    _BadEvidenceJudge,
    _CleanupFailedProvider,
    _CleanupValueJudge,
    _FailedProvider,
    _Judge,
    _Provider,
    _setup,
)
from test_selected_case_evaluation import REVISION, _safety_for, _skill

import skills_sdk.evaluation.live_selected_case as live_selected_case
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation import (
    SelectedCaseDefinition,
    SelectedCaseJudgeInput,
    execute_selected_case_with_judge,
    load_selected_case,
)
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence


@dataclass
class _Case:
    definition: SelectedCaseDefinition
    payload: dict[str, str]
    request: ProviderExecutionRequest
    events: list[str]

    def invoke(
        self, *, provider: _Provider | None = None, judge: _Judge | None = None
    ) -> Coroutine[object, object, EvaluationReceiptV2]:
        inputs = SelectedCaseExecutionInput(dict(self.payload), _safety_for(self.definition, self.request))
        return execute_selected_case_with_judge(
            self.definition,
            self.request,
            inputs,
            provider if provider is not None else _Provider(self.request, self.events),
            judge if judge is not None else _Judge(self.request.provider, self.events),
        )


def _assert_rate_limit(receipt: EvaluationReceiptV2) -> None:
    assert receipt.status == "blocked"
    blocker = receipt.case_results[0].blocker
    assert blocker is not None and blocker.code == "rate_limited"
    assert blocker.evidence_refs == ("provider/rate-limit.json",)


def _assert_provider_provenance(receipt: EvaluationReceiptV2, code: str | None = None) -> None:
    assert receipt.status == "blocked"
    blocker = receipt.case_results[0].blocker
    assert blocker is not None
    if code is not None:
        assert blocker.code == code
    assert "evidence/provider-result.json" in blocker.evidence_refs


class _DoubleFailureProvider(_FailedProvider):
    async def cleanup(self) -> None:
        self.events.append("provider_cleanup")
        raise RuntimeError("private cleanup failure")


class _BrokenEvidence(SelectedCaseJudgeEvidence):
    def model_dump(self, *args: object, **kwargs: object) -> dict[str, object]:
        raise OSError("private serializer failure")


class _BrokenSerializerJudge(_Judge):
    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        evidence = cast(SelectedCaseJudgeEvidence, await super().judge(inputs))
        return _BrokenEvidence.model_construct(**evidence.model_dump(mode="python"))


class _MismatchedIdentityJudge(_Judge):
    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        evidence = cast(SelectedCaseJudgeEvidence, await super().judge(inputs))
        return evidence.model_copy(update={"judge": inputs.request.provider})


class _CleanupFailedJudge(_Judge):
    async def cleanup(self) -> None:
        self.events.append("judge_cleanup")
        raise RuntimeError("private cleanup failure")


class _HookJudge(_Judge):
    def __init__(self, identity: ProviderIdentityV2, events: list[str], hook: str) -> None:
        super().__init__(identity, events)
        self.hook = hook


class _SyncFailureJudge(_HookJudge):
    def __init__(self, identity: ProviderIdentityV2, events: list[str], hook: str) -> None:
        super().__init__(identity, events, hook)
        object.__setattr__(self, "judge", self._judge)
        object.__setattr__(self, "cleanup", self._cleanup)

    @inspect.markcoroutinefunction
    def _judge(self, inputs: SelectedCaseJudgeInput) -> Coroutine[object, object, object]:
        if self.hook == "judge":
            self.events.append("judge")
            raise OSError("private judge setup failure")
        return super().judge(inputs)

    @inspect.markcoroutinefunction
    def _cleanup(self) -> Coroutine[object, object, None]:
        if self.hook == "cleanup":
            self.events.append("judge_cleanup")
            raise OSError("private cleanup setup failure")
        return super().cleanup()


class _CancelledJudge(_HookJudge):
    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        if self.hook == "judge":
            self.events.append("judge")
            raise asyncio.CancelledError
        return await super().judge(inputs)

    async def cleanup(self) -> None:
        self.events.append("judge_cleanup")
        if self.hook == "cleanup":
            raise asyncio.CancelledError


class _DoubleFailureJudge(_Judge):
    async def cleanup(self) -> None:
        self.events.append("judge_cleanup")
        raise asyncio.CancelledError


class _TimeoutClock:
    calls = 0

    async def wait_for(self, awaitable: Awaitable[object], timeout_seconds: float) -> object:
        del timeout_seconds
        self.calls += 1
        if self.calls == 1:
            cast(Coroutine[object, object, object], awaitable).close()
            raise TimeoutError
        return await awaitable


@dataclass
class _CancellationProgress:
    release: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)


class _UncooperativeJudge(_Judge):
    def __init__(self, identity: ProviderIdentityV2, events: list[str], progress: _CancellationProgress) -> None:
        super().__init__(identity, events)
        self.progress = progress

    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        self.events.append("judge")
        try:
            await asyncio.Event().wait()
            raise AssertionError("unexpected wakeup")
        except asyncio.CancelledError:
            self.progress.cancelled.set()
            await self.progress.release.wait()
            self.progress.finished.set()
            return await super().judge(inputs)


def _patch_timeout_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    limits = replace(live_selected_case.DEFAULT_PROVIDER_CALL_LIMITS, overall_seconds=0.01)
    monkeypatch.setattr(live_selected_case, "DEFAULT_PROVIDER_CALL_LIMITS", limits)


async def _observe_uncooperative_timeout(
    case: _Case, progress: _CancellationProgress
) -> tuple[EvaluationReceiptV2, bool, bool]:
    judge = _UncooperativeJudge(case.request.provider, case.events, progress)
    task = asyncio.create_task(case.invoke(judge=judge))
    try:
        receipt = await asyncio.wait_for(task, timeout=0.5)
        return receipt, not progress.finished.is_set(), "judge_cleanup" in case.events
    finally:
        progress.release.set()
        await asyncio.sleep(0)


class _WaitingJudge(_HookJudge):
    def __init__(self, identity: ProviderIdentityV2, events: list[str], hook: str, entered: asyncio.Event) -> None:
        super().__init__(identity, events, hook)
        self.entered = entered

    async def judge(self, inputs: SelectedCaseJudgeInput) -> object:
        if self.hook == "judge":
            self.events.append("judge")
            self.entered.set()
            await asyncio.Event().wait()
            return None
        return await super().judge(inputs)

    async def cleanup(self) -> None:
        self.events.append("judge_cleanup")
        if self.hook == "cleanup":
            self.entered.set()
            await asyncio.Event().wait()


async def _cancel_while_entered(case: _Case, judge: _WaitingJudge, entered: asyncio.Event) -> None:
    task = asyncio.create_task(case.invoke(judge=judge))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_provider_failure_never_invokes_judge(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    provider = _FailedProvider(case.request, case.events)
    receipt = asyncio.run(case.invoke(provider=provider))

    _assert_rate_limit(receipt)
    assert case.events == ["provider", "provider_cleanup"]


def test_provider_failure_survives_cleanup_failure(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    provider = _DoubleFailureProvider(case.request, case.events)
    receipt = asyncio.run(case.invoke(provider=provider))

    _assert_rate_limit(receipt)
    assert case.events == ["provider", "provider_cleanup"]


def test_provider_cleanup_failure_never_invokes_judge(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    provider = _CleanupFailedProvider(case.request, case.events)
    receipt = asyncio.run(case.invoke(provider=provider))

    _assert_provider_provenance(receipt, "provider_cleanup_failed")
    assert case.events == ["provider", "provider_cleanup"]


def test_judge_evidence_must_bind_actual_output(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    judge = _BadEvidenceJudge(case.request.provider, case.events)
    receipt = asyncio.run(case.invoke(judge=judge))

    _assert_provider_provenance(receipt)
    assert case.events == ["provider", "provider_cleanup", "judge", "judge_cleanup"]


def test_judge_evidence_serializer_failure_blocks_with_provider_provenance(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    judge = _BrokenSerializerJudge(case.request.provider, case.events)
    receipt = asyncio.run(case.invoke(judge=judge))

    _assert_provider_provenance(receipt, "invalid_judge_evidence")
    assert case.events == ["provider", "provider_cleanup", "judge", "judge_cleanup"]


def test_judge_identity_mismatch_blocks(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    other = case.request.provider.model_copy(update={"adapter_id": "other-adapter"})
    judge = _MismatchedIdentityJudge(other, case.events)
    receipt = asyncio.run(case.invoke(judge=judge))
    assert receipt.status == "blocked"


def test_judge_cleanup_must_resolve_to_none(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    judge = _CleanupValueJudge(case.request.provider, case.events)
    receipt = asyncio.run(case.invoke(judge=judge))
    assert receipt.status == "blocked"


def test_judge_cleanup_failure_blocks(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    judge = _CleanupFailedJudge(case.request.provider, case.events)
    receipt = asyncio.run(case.invoke(judge=judge))

    assert receipt.status == "blocked"
    assert case.events == ["provider", "provider_cleanup", "judge", "judge_cleanup"]


@pytest.mark.parametrize("failed_hook", ["judge", "cleanup"])
def test_sync_awaitable_factory_failure_blocks_with_provider_provenance(tmp_path: Path, failed_hook: str) -> None:
    case = _Case(*_setup(tmp_path))
    judge = _SyncFailureJudge(case.request.provider, case.events, failed_hook)
    receipt = asyncio.run(case.invoke(judge=judge))

    expected = "judge_execution_failed" if failed_hook == "judge" else "judge_cleanup_failed"
    _assert_provider_provenance(receipt, expected)
    assert case.events == ["provider", "provider_cleanup", "judge", "judge_cleanup"]


@pytest.mark.parametrize("cancelled_hook", ["judge", "cleanup"])
def test_hook_origin_cancellation_is_a_typed_failure(tmp_path: Path, cancelled_hook: str) -> None:
    case = _Case(*_setup(tmp_path))
    judge = _CancelledJudge(case.request.provider, case.events, cancelled_hook)
    receipt = asyncio.run(case.invoke(judge=judge))

    expected = "judge_execution_failed" if cancelled_hook == "judge" else "judge_cleanup_failed"
    _assert_provider_provenance(receipt, expected)
    assert case.events == ["provider", "provider_cleanup", "judge", "judge_cleanup"]


def test_cleanup_origin_cancellation_does_not_hide_judge_failure(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    judge = _DoubleFailureJudge(case.request.provider, case.events, failure=True)
    receipt = asyncio.run(case.invoke(judge=judge))

    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "judge_execution_failed"


def test_judge_timeout_blocks_and_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _Case(*_setup(tmp_path))
    monkeypatch.setattr(live_selected_case, "DEFAULT_PROVIDER_CALL_CLOCK", _TimeoutClock())
    receipt = asyncio.run(case.invoke())

    assert receipt.status == "blocked"
    assert case.events == ["provider", "provider_cleanup", "judge_cleanup"]


def test_judge_timeout_does_not_wait_for_uncooperative_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _Case(*_setup(tmp_path))
    progress = _CancellationProgress()
    _patch_timeout_limit(monkeypatch)
    receipt, hook_live, cleanup_started = asyncio.run(_observe_uncooperative_timeout(case, progress))

    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "judge_timeout"
    assert progress.cancelled.is_set() and hook_live and cleanup_started
    assert case.events[:3] == ["provider", "provider_cleanup", "judge"]
    assert "judge_cleanup" in case.events


def test_mode_mismatch_rejects_before_host_execution(tmp_path: Path) -> None:
    package = _skill(tmp_path / "simplify")
    with pytest.raises(ContractError, match="selected_case_mode_mismatch"):
        load_selected_case(package, source_revision=REVISION, case_id="edge-empty-diff", mode="smoke")


def test_cancelled_judge_still_cleans_up(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    entered = asyncio.Event()
    judge = _WaitingJudge(case.request.provider, case.events, "judge", entered)

    asyncio.run(_cancel_while_entered(case, judge, entered))

    assert case.events == ["provider", "provider_cleanup", "judge", "judge_cleanup"]


def test_cancellation_during_judge_cleanup_propagates(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    entered = asyncio.Event()
    judge = _WaitingJudge(case.request.provider, case.events, "cleanup", entered)

    asyncio.run(_cancel_while_entered(case, judge, entered))

    assert case.events == ["provider", "provider_cleanup", "judge", "judge_cleanup"]


def test_malformed_provider_output_never_invokes_judge(tmp_path: Path) -> None:
    case = _Case(*_setup(tmp_path))
    malformed = cast(str, {"wrong": "shape"})
    provider = _Provider(case.request, case.events, text=malformed)
    receipt = asyncio.run(case.invoke(provider=provider))

    assert receipt.status == "blocked"
    assert case.events == ["provider", "provider_cleanup"]
