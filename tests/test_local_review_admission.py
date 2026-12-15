"""Strict caller proof with synthetic host origins and real offline matched execution."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import matched_execution_fixtures as matched_fixture
import pytest
from installed_observed_calibration_smoke import _invoke_untyped_fixture
from test_matched_execution import _matched

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation import local_review_admission as service
from skills_sdk.evaluation.local_review_admission import (
    LocalReviewAuthority,
    LocalReviewExpectation,
    LocalReviewPolicy,
    execute_reviewed_matched_lane,
)
from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, MatchedVariantExecution
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.plugin import PluginPackageValidation


class _Host:
    """Synthetic host; disk consumption outlives this Python capability instance."""

    def __init__(self, directory: Path, origins: dict[str, bytes]) -> None:
        self.directory = directory
        self.origins = origins
        self.resolutions = 0
        self.consumptions = 0

    def resolve_review(self, expected: LocalReviewExpectation) -> bytes:
        self.resolutions += 1
        return self.origins[expected.thread_id]

    def consume(self, operation_id: str, policy_sha256: str) -> bool:
        self.consumptions += 1
        path = self.directory / hashlib.sha256(operation_id.encode()).hexdigest()
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        try:
            assert os.write(fd, policy_sha256.encode()) == 64
        finally:
            os.close(fd)
        return True


_REVIEW_REPORT = "SYNTHETIC source review; not actual release authority"
_EVENT_DEFECTS = {
    "issuer": ("thread", "id", "forged"),
    "turn": ("turn", "id", "forged"),
    "message": ("item", "id", "forged"),
    "phase": ("item", "phase", "commentary"),
    "report": ("item", "text", "forged"),
    "failed": ("turn", "status", "failed"),
    "completion": ("turn", "completedAt", 0),
}


@dataclass
class _ObservedLane:
    plan: MatchedComparisonPlan
    calibrations: tuple[object, object]
    batch: tuple[MatchedCaseExecution, ...]
    events: list[str]
    accesses: list[str] = field(default_factory=list)

    def execute(
        self, policy: LocalReviewPolicy | None, host: _Host, *, incoming: object = None
    ) -> MatchedExecutionReceipt:
        plan = self.plan if incoming is None else incoming
        authority = _authority_with_policy(policy, host)
        return asyncio.run(
            execute_reviewed_matched_lane(
                plan, "local", self.calibrations, _observe(self.batch, self.accesses), authority=authority
            )
        )

    def assert_rejected(
        self, policy: LocalReviewPolicy | None, host: _Host, code: str, *, match: str | None = None
    ) -> None:
        with pytest.raises(ContractError, match=match) as error:
            self.execute(policy, host)
        assert error.value.code == code
        self.assert_no_access()

    def assert_no_access(self) -> None:
        assert not self.accesses and not self.events


def _patch_large_captures(monkeypatch: pytest.MonkeyPatch) -> None:
    original = matched_fixture._plugin_definitions

    def definitions(root: Path, score: float, count: int) -> tuple[object, ...]:
        result = original(root, score, count)
        for index in range(400):
            (root / f"resource-{index}.md").write_text("Inert captured resource.\n")
        return result

    monkeypatch.setattr(matched_fixture, "_plugin_definitions", definitions)


def _assert_later_calibration_gate(
    lane: _ObservedLane, policy: LocalReviewPolicy, host: _Host, *, incoming: object = None
) -> None:
    receipt = lane.execute(policy, host, incoming=incoming)
    assert receipt.blocker is not None
    assert receipt.status == "blocked" and receipt.blocker.code == "invalid_matched_execution"
    assert host.consumptions == 1
    lane.assert_no_access()


def _review_origin(number: int, completed_at: int) -> bytes:
    item = {"id": f"message-{number}", "type": "agentMessage", "phase": "final_answer", "text": _REVIEW_REPORT}
    turn = {"id": f"turn-{number}", "status": "completed", "error": None, "completedAt": completed_at, "items": [item]}
    return json.dumps({"thread": {"id": f"synthetic-{number}", "kind": "codex"}, "turns": [turn]}).encode()


def _review_expectation(
    capture: PluginPackageValidation, number: int, completed_at: int, raw: bytes
) -> LocalReviewExpectation:
    assert capture.candidate is not None and capture.mode_manifest_sha256 is not None
    return LocalReviewExpectation(
        capture.candidate,
        canonical_json_sha256([item.model_dump(mode="json") for item in capture.files]),
        capture.mode_manifest_sha256,
        f"synthetic-{number}",
        f"turn-{number}",
        f"message-{number}",
        hashlib.sha256(raw).hexdigest(),
        hashlib.sha256((_REVIEW_REPORT + "\n").encode()).hexdigest(),
        completed_at,
    )


def _defective_policy(policy: LocalReviewPolicy, defect: str) -> LocalReviewPolicy | None:
    changes: dict[str, dict[str, object]] = {
        "plan": {"plan_sha256": "0" * 64},
        "scope": {"purpose": "execute"},
        "expired": {"retrieved_at": time.time() - 700, "deadline": time.time() - 101},
        "nan": {"deadline": float("nan")},
        "missing_candidate": {"reviews": policy.reviews[:1]},
        "duplicate_candidate": {"reviews": (policy.reviews[0], policy.reviews[0])},
        "resources": {"reviews": (replace(policy.reviews[0], files_sha256="0" * 64), policy.reviews[1])},
        "boolean_completion": {"reviews": (replace(policy.reviews[0], completed_at=True), policy.reviews[1])},
    }
    return None if defect == "missing" else _invoke_untyped_fixture(replace, policy, **changes[defect])


def _tamper_final_candidate_origin(policy: LocalReviewPolicy, host: _Host, defect: str) -> LocalReviewPolicy:
    # A valid first review must never admit a partial batch.
    expected = policy.reviews[1]
    event = json.loads(host.origins[expected.thread_id])
    raw = _defective_event_bytes(event, defect)
    host.origins[expected.thread_id] = raw
    if defect != "transport":
        expected = replace(expected, event_sha256=hashlib.sha256(raw).hexdigest())
    if defect == "stale":
        expected = replace(expected, completed_at=event["turns"][0]["completedAt"])
    return replace(policy, reviews=(policy.reviews[0], expected))


def _defective_event_bytes(event: dict[str, Any], defect: str) -> bytes:
    if defect == "malformed":
        return b"{"
    turn = event["turns"][0]
    if defect == "stale":
        turn["completedAt"] = int(time.time()) - 3601
    if defect in _EVENT_DEFECTS:
        target, field, value = _EVENT_DEFECTS[defect]
        sections = {"thread": event["thread"], "turn": turn, "item": turn["items"][0]}
        sections[target][field] = value
    raw = json.dumps(event).encode()
    return raw + b" " if defect == "transport" else raw


class _FileDriftHost(_Host):
    def __init__(self, directory: Path, origins: dict[str, bytes], target: Path) -> None:
        super().__init__(directory, origins)
        self.target = target


class _ResolutionDriftHost(_FileDriftHost):
    def resolve_review(self, expected: LocalReviewExpectation) -> bytes:
        self.target.write_text("Changed during host resolution")
        return super().resolve_review(expected)


class _ConsumptionDriftHost(_FileDriftHost):
    def consume(self, operation_id: str, policy_sha256: str) -> bool:
        accepted = super().consume(operation_id, policy_sha256)
        self.target.write_text("Changed during successful consumption")
        return accepted


class _UncertainHost(_Host):
    def consume(self, operation_id: str, policy_sha256: str) -> bool:
        super().consume(operation_id, policy_sha256)
        raise OSError("uncertain write completion")


class _FailingHost(_Host):
    def __init__(self, directory: Path, origins: dict[str, bytes], failure: type[Exception]) -> None:
        super().__init__(directory, origins)
        self.failure = failure

    def resolve_review(self, expected: LocalReviewExpectation) -> bytes:
        if self.failure is ContractError:
            raise ContractError("synthetic_host_blocker", "Synthetic host blocker")
        raise self.failure("Synthetic host failure")


def _assert_host_exception(lane: _ObservedLane, policy: LocalReviewPolicy, host: _FailingHost) -> None:
    expected_error = ArithmeticError if host.failure is ArithmeticError else ContractError
    with pytest.raises(expected_error) as error:
        lane.execute(policy, host)
    if isinstance(error.value, ContractError):
        expected = "synthetic_host_blocker" if host.failure is ContractError else "local_review_admission_failed"
        assert error.value.code == expected


class _RefusingHost(_Host):
    def __init__(self, directory: Path, origins: dict[str, bytes], response: object) -> None:
        super().__init__(directory, origins)
        self.response = response
        object.__setattr__(self, "consume", self._respond)

    def _respond(self, operation_id: str, policy_sha256: str) -> object:
        return self.response


def test_large_captures_preserve_plan_ingress_and_later_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_large_captures(monkeypatch)
    plan, _calibrations, batch, events = _matched(tmp_path / "packages")
    assert len(plan.plugin_scope.baseline.files) >= 400
    assert len(plan.plugin_scope.candidate.files) >= 400
    for index, incoming in enumerate((plan, plan.model_dump(mode="json"))):
        assert MatchedComparisonPlan.model_validate(incoming).digest == plan.digest
        directory = tmp_path / f"host-{index}"
        directory.mkdir()
        lane = _ObservedLane(plan, (None, None), batch, events)
        policy, host = _authority(plan, batch, directory)
        _assert_later_calibration_gate(lane, policy, host, incoming=incoming)


def _authority(
    plan: MatchedComparisonPlan, batch: tuple[MatchedCaseExecution, ...], directory: Path
) -> tuple[LocalReviewPolicy, _Host]:
    reviews = []
    origins = {}
    now = time.time()
    completed_at = int(now) - 1
    for number, frame in enumerate((batch[0].baseline, batch[0].candidate)):
        raw = _review_origin(number, completed_at)
        review = _review_expectation(_captured_context(frame).validation, number, completed_at, raw)
        origins[review.thread_id] = raw
        reviews.append(review)
    policy = LocalReviewPolicy("synthetic-operation", plan.digest, now, now + 600, tuple(reviews))
    return policy, _Host(directory, origins)


@pytest.fixture(scope="module")
def batch_fixture(tmp_path_factory: pytest.TempPathFactory) -> tuple:
    """Share immutable fixture setup only among pre-execution rejection cases."""
    return _matched(tmp_path_factory.mktemp("reviewed-batch"))


class _Access:
    """Keep capability access observable without masking a mutant with fake failure."""

    def __init__(self, target: object, accesses: list[str]) -> None:
        self.target = target
        self.accesses = accesses

    def __getattr__(self, name: str) -> object:
        self.accesses.append(name)
        return getattr(self.target, name)


def _observe(batch: tuple[MatchedCaseExecution, ...], accesses: list[str]) -> tuple[MatchedCaseExecution, ...]:
    def wrap(frame: MatchedVariantExecution) -> MatchedVariantExecution:
        return _invoke_untyped_fixture(
            replace, frame, provider=_Access(frame.provider, accesses), judge=_Access(frame.judge, accesses)
        )

    return tuple(MatchedCaseExecution(wrap(pair.baseline), wrap(pair.candidate)) for pair in batch)


@pytest.mark.parametrize(
    "defect,code",
    [
        ("missing", "local_review_policy_required"),
        ("plan", "local_review_plan_mismatch"),
        ("scope", "local_review_policy_required"),
        ("expired", "local_review_operation_expired"),
        ("nan", "local_review_invalid_policy"),
        ("missing_candidate", "local_review_candidate_mismatch"),
        ("duplicate_candidate", "local_review_duplicate_candidate"),
        ("resources", "local_review_resources_mismatch"),
        ("boolean_completion", "local_review_invalid_policy"),
    ],
)
def test_policy_rejections_do_not_access_execution_capabilities(
    batch_fixture: tuple, tmp_path: Path, defect: str, code: str
) -> None:
    lane = _ObservedLane(*batch_fixture)
    policy, host = _authority(lane.plan, lane.batch, tmp_path)
    selected = _defective_policy(policy, defect)

    lane.assert_rejected(selected, host, code)
    assert host.consumptions == 0


@pytest.mark.parametrize(
    "defect,code",
    [
        ("issuer", "local_review_issuer_mismatch"),
        ("turn", "local_review_turn_mismatch"),
        ("message", "local_review_message_mismatch"),
        ("phase", "local_review_not_final"),
        ("report", "local_review_report_mismatch"),
        ("failed", "local_review_incomplete"),
        ("completion", "local_review_completion_mismatch"),
        ("stale", "local_review_stale"),
        ("transport", "local_review_transport_changed"),
        ("malformed", "local_review_admission_failed"),
    ],
)
def test_fabricated_and_stale_origins_reject_the_entire_batch(
    batch_fixture: tuple, tmp_path: Path, defect: str, code: str
) -> None:
    lane = _ObservedLane(*batch_fixture)
    policy, host = _authority(lane.plan, lane.batch, tmp_path)
    policy = _tamper_final_candidate_origin(policy, host, defect)

    lane.assert_rejected(policy, host, code)
    assert host.consumptions == 0


def test_real_executor_runs_then_restarted_host_refuses_consumed_operation(tmp_path: Path) -> None:
    plan, calibration, batch, events = _matched(tmp_path / "source")
    policy, host = _authority(plan, batch, tmp_path)
    result = asyncio.run(
        execute_reviewed_matched_lane(plan, "local", calibration, batch, authority=LocalReviewAuthority(policy, host))
    )
    assert result.status == "completed" and len(result.pairs) == 20
    assert result.provider_invocation_count == result.judge_invocation_count == 40
    assert events.count("provider") == events.count("dimensional_judge") == 40
    events.clear()

    restarted = _Host(tmp_path, deepcopy(host.origins))
    lane = _ObservedLane(plan, calibration, batch, events)
    lane.assert_rejected(policy, restarted, "local_review_consumption_rejected", match="Trusted local")


def test_host_side_effect_source_drift_and_uncertain_consumption_fail_closed(tmp_path: Path) -> None:
    lane = _ObservedLane(*_matched(tmp_path / "source"))
    policy, host = _authority(lane.plan, lane.batch, tmp_path)
    target = _captured_context(lane.batch[-1].candidate).root / "shared.md"
    original = target.read_bytes()
    drifting = _ResolutionDriftHost(tmp_path, host.origins, target)
    lane.assert_rejected(policy, drifting, "local_review_source_changed")
    target.write_bytes(original)

    uncertain = _UncertainHost(tmp_path, host.origins)
    lane.assert_rejected(policy, uncertain, "local_review_admission_failed")
    lane.assert_rejected(policy, host, "local_review_consumption_rejected")


@pytest.mark.parametrize("age,accepted", [(-1.0, False), (3600.0, True), (3600.001, False)])
def test_review_age_boundary_preserves_later_calibration_gate(
    batch_fixture: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, age: float, accepted: bool
) -> None:
    plan, _, batch, events = batch_fixture
    lane = _ObservedLane(plan, (None, None), batch, events)
    policy, host = _authority(plan, batch, tmp_path)
    now = float(policy.reviews[0].completed_at) + age
    policy = replace(policy, retrieved_at=now - 1, deadline=now + 599)
    monkeypatch.setattr(service, "time", SimpleNamespace(time=lambda: now))
    if accepted:
        _assert_later_calibration_gate(lane, policy, host)
    else:
        lane.assert_rejected(policy, host, "local_review_stale")
        assert host.consumptions == 0


def test_source_drift_after_successful_consumption_blocks_execution(tmp_path: Path) -> None:
    lane = _ObservedLane(*_matched(tmp_path / "source"))
    policy, host = _authority(lane.plan, lane.batch, tmp_path)
    target = _captured_context(lane.batch[-1].candidate).root / "shared.md"
    drifting = _ConsumptionDriftHost(tmp_path, host.origins, target)

    lane.assert_rejected(policy, drifting, "local_review_source_changed")
    assert drifting.consumptions == 1


@pytest.mark.parametrize(
    "failure",
    [
        OSError,
        RuntimeError,
        AttributeError,
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        RecursionError,
        ContractError,
        ArithmeticError,
    ],
)
def test_host_exception_contract_preserves_zero_access(
    batch_fixture: tuple, tmp_path: Path, failure: type[Exception]
) -> None:
    lane = _ObservedLane(*batch_fixture)
    policy, host = _authority(lane.plan, lane.batch, tmp_path)
    failing = _FailingHost(tmp_path, host.origins, failure)
    _assert_host_exception(lane, policy, failing)
    lane.assert_no_access()


@pytest.mark.parametrize("response", [False, None, 1])
def test_consumption_requires_exact_true(batch_fixture: tuple, tmp_path: Path, response: object) -> None:
    lane = _ObservedLane(*batch_fixture)
    policy, host = _authority(lane.plan, lane.batch, tmp_path)
    refusing = _RefusingHost(tmp_path, host.origins, response)

    lane.assert_rejected(policy, refusing, "local_review_consumption_rejected")


def _captured_context(frame: MatchedVariantExecution) -> PluginExecutionContext:
    context = frame.plugin_context
    assert context is not None
    return context


def _authority_with_policy(policy: LocalReviewPolicy | None, host: _Host) -> LocalReviewAuthority:
    if policy is not None:
        return LocalReviewAuthority(policy, host)
    malformed = object.__new__(LocalReviewAuthority)
    object.__setattr__(malformed, "policy", None)
    object.__setattr__(malformed, "host", host)
    return malformed
