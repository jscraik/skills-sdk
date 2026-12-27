"""Stage handoffs reject unverified evidence before using the next capability."""

import asyncio
import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import BoundedSemaphore, Event
from typing import Any
from unittest.mock import Mock

import pytest
from test_managed_plugin_report import EXPECTED
from test_plugin_pre_execution_safety import _evidence_references, _reviewed_checks
from test_skillspector import _docker, _profile
from test_stage_one_caller import _BudgetVerifier
from test_stage_one_update import _update_request

from skills_sdk.host import managed_admission as service
from skills_sdk.host._plugin_snapshot import inventory
from skills_sdk.host.managed_admission import ManagedPolicy, Review, admit_managed_plugin
from skills_sdk.host.managed_report import POLICY
from skills_sdk.intake.stage_one_contracts import StageOneRequest
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.risk import SecurityScreeningResult
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.security_screening import screen_plugin_security

_FORK_SCRIPT = """
import asyncio
import os
from skills_sdk.host import managed_admission as service

async def check_workers():
    assert await service._bounded(lambda _: True, 2)
    result = await service._WORK_STATE.intake.run({}, verifier=object(), timeout_seconds=2)
    assert result.code == 'stage_one_invalid_request'

asyncio.run(check_workers())
pid = os.fork()
if pid == 0:
    asyncio.run(check_workers())
    os._exit(0)
assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
asyncio.run(check_workers())
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX fork boundary")
def test_warmed_admission_workers_recover_after_fork() -> None:
    result = subprocess.run(
        [sys.executable, "-c", _FORK_SCRIPT], capture_output=True, text=True, timeout=12, check=False
    )
    assert result.returncode == 0, result.stderr


@dataclass
class _Authority(_BudgetVerifier):
    missing: set[str] = field(default_factory=set)
    reviews: list[Review] = field(default_factory=list)

    def verified(self, review: Review, *, timeout_seconds: float) -> frozenset[str]:
        assert 0 < timeout_seconds <= 30
        self.reviews.append(review)
        return frozenset(review.obligations) - self.missing

    def permissions(self, proof: PluginPackageValidation, *, timeout_seconds: float) -> frozenset[str]:
        assert 0 < timeout_seconds <= 30
        assert proof.candidate
        if proof.candidate.source_revision == "c" * 40:
            return frozenset()
        return frozenset({"additional-tool"})


def _safety(request: StageOneRequest) -> dict[str, Any]:
    validation = validate_plugin_package(request.root, source_revision=request.candidate.source_revision, policy=POLICY)
    screening = screen_plugin_security(request.root, validation, policy=POLICY)
    assert isinstance(screening, SecurityScreeningResult)
    payload = {
        "validation": validation.model_dump(mode="json"),
        "screening": screening.model_dump(mode="json"),
        "checklist": _reviewed_checks(),
        "reviewer": {"adapter_id": "review/fixture", "adapter_version_or_digest": "v1", "method": "manual_review"},
        "observed_at": datetime.now(UTC).isoformat(),
    }
    payload["evidence"] = _evidence_references(payload)
    return payload


def test_managed_identity_and_mechanical_stops(tmp_path: Path) -> None:
    request = _update_request(tmp_path)
    authority = _Authority()
    policy = ManagedPolicy(authority, EXPECTED, _profile())
    invalid = request.model_copy(update={"children": ()})
    assert asyncio.run(admit_managed_plugin(invalid, None, policy)).stage == "01"
    assert not authority.budgets
    blocked = asyncio.run(admit_managed_plugin(request, None, policy))
    assert blocked == service.Decision("02", "mechanical_checks_blocked")
    assert not authority.reviews


def test_managed_intake_returns_a_decision_for_an_invalid_deadline() -> None:
    verifier = _Authority()
    policy = ManagedPolicy(verifier, EXPECTED, _profile(), intake_timeout=0)
    decision = asyncio.run(admit_managed_plugin({}, None, policy))
    assert decision == service.Decision("01", "stage_one_evidence_unavailable")
    assert not verifier.budgets and not verifier.reviews


def _fixture_policy(monkeypatch: pytest.MonkeyPatch, authority: _Authority) -> ManagedPolicy:
    # The quality fixture has synthetic branding. The real authoring profile is tested separately.
    monkeypatch.setattr(service, "_mechanical", lambda handoff, profile: inventory(handoff.root))
    monkeypatch.setattr("skills_sdk.host.skillspector._execute", _docker)
    return ManagedPolicy(authority, EXPECTED, _profile())


def test_update_rechecks_review_and_permission_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    verifier = _Authority(missing={"renewed_permission_approval"})
    policy = _fixture_policy(monkeypatch, verifier)
    evidence = _safety(request)
    rejected = asyncio.run(admit_managed_plugin(request, evidence, policy))
    assert rejected.missing == ("renewed_permission_approval",), rejected.reason
    assert not rejected.ready and rejected.stage == "03"
    assert verifier.reviews[-1].expanded == ("additional-tool",)
    assert "plugin.json" in verifier.reviews[-1].changed_paths
    verifier.missing.clear()
    accepted = asyncio.run(admit_managed_plugin(request, evidence, policy))
    assert accepted.ready and verifier.reviews[-1].scans
    assert not verifier.reviews[-1].quality.execution_authorized
    assert vars(accepted).keys() == vars(rejected).keys() == {"stage", "reason", "missing"}


def test_incomplete_reviews_stop_before_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    verifier = _Authority(missing={"licence_rights"})
    policy = _fixture_policy(monkeypatch, verifier)
    first = asyncio.run(admit_managed_plugin(request, None, policy))
    assert first.stage == "02" and first.missing == ("licence_rights",)
    verifier.missing.clear()
    second = asyncio.run(admit_managed_plugin(request, None, policy))
    assert second.stage == "03" and second.reason == "plugin_safety_evidence_required"
    assert all(not review.scans for review in verifier.reviews)


@pytest.mark.parametrize(
    ("stage", "reason"),
    [("02", "evidence_unavailable"), ("03", "security_evidence_unavailable")],
)
def test_admission_blocks_when_reviewer_exceeds_deadline(
    stage: str, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _update_request(tmp_path)
    verifier = _Authority()
    policy = _fixture_policy(monkeypatch, verifier)

    def review(evidence: Review, *, timeout_seconds: float) -> frozenset[str]:
        if bool(evidence.scans) == (stage == "03"):
            raise TimeoutError("reviewer deadline expired")
        return frozenset(evidence.obligations)

    monkeypatch.setattr(verifier, "verified", review)
    decision = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert (decision.stage, decision.reason) == (stage, reason)


def test_admission_capacity_has_retryable_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service._WORK_STATE.workers, "slots", BoundedSemaphore(0))
    policy = ManagedPolicy(_Authority(), EXPECTED, _profile())
    decision = asyncio.run(admit_managed_plugin(_update_request(tmp_path), None, policy))
    assert decision == service.Decision("02", "admission_capacity_exceeded")


@pytest.mark.parametrize("reason", ["skillspector_image_unpinned", "skillspector_database_stale"])
def test_scanner_profile_reason_survives_screening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    request = _update_request(tmp_path)
    profile = _profile()
    if reason == "skillspector_database_stale":
        profile = replace(profile, database_expires=datetime.now(UTC))
    else:
        profile = replace(profile, image="latest")
    policy = replace(_fixture_policy(monkeypatch, _Authority()), scanner=profile)
    decision = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert decision == service.Decision("03", reason)


def test_final_scanner_profile_recheck_retains_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    policy = _fixture_policy(monkeypatch, _Authority())
    original = service.SkillSpector.check
    calls = iter([True, False])

    def check(profile: service.SkillSpector) -> None:
        if next(calls):
            return original(profile)
        original(replace(profile, database_expires=datetime.now(UTC)))

    monkeypatch.setattr(service.SkillSpector, "check", check)
    decision = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert decision == service.Decision("03", "skillspector_database_stale")


def test_scan_must_still_be_fresh_after_final_safety_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    policy = _fixture_policy(monkeypatch, _Authority())
    safety = Mock(wraps=service.assess_plugin_pre_execution_safety)
    monkeypatch.setattr(service, "assess_plugin_pre_execution_safety", safety)
    clock = Mock()
    clock.now.side_effect = lambda tz: datetime.now(tz) + timedelta(hours=2 if safety.call_count == 2 else 0)
    monkeypatch.setattr(service, "datetime", clock)
    decision = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert safety.call_count == 2
    assert decision == service.Decision("03", "scan_expired")


def test_safety_must_still_be_fresh_after_final_inventory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    policy = _fixture_policy(monkeypatch, _Authority())
    safety = _safety(request)
    safety["observed_at"] = (datetime.now(UTC) - timedelta(minutes=50)).isoformat()
    safety["evidence"] = _evidence_references(safety)
    capture = Mock(wraps=inventory)
    monkeypatch.setattr(service, "inventory", capture)
    clock = Mock()
    clock.now.side_effect = lambda tz: datetime.now(tz) + timedelta(minutes=15 if capture.called else 0)
    monkeypatch.setattr(service, "datetime", clock)
    decision = asyncio.run(admit_managed_plugin(request, safety, policy))
    assert capture.called
    assert decision == service.Decision("03", "plugin_safety_evidence_stale")


def test_missing_scanner_stops_before_final_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    verifier = _Authority()
    policy = _fixture_policy(monkeypatch, verifier)
    attempted = Event()

    def unavailable(_command: list[str], _stop: Event, _read_result: object) -> None:
        attempted.set()
        raise FileNotFoundError("scanner fixture unavailable")

    monkeypatch.setattr("skills_sdk.host.skillspector._execute", unavailable)
    decision = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert attempted.is_set() and not decision.ready
    assert decision.reason == "skillspector_incomplete"
    assert len(verifier.reviews) == 1


def test_approval_cannot_survive_late_mode_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    verifier = _Authority()
    policy = _fixture_policy(monkeypatch, verifier)

    def approve(review: Review, *, timeout_seconds: float) -> frozenset[str]:
        assert 0 < timeout_seconds <= 30
        if review.scans:
            manifest = request.root / "plugin.json"
            manifest.chmod(manifest.stat().st_mode ^ 0o100)
        return frozenset(review.obligations)

    monkeypatch.setattr(verifier, "verified", approve)
    decision = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert (decision.stage, decision.reason) == ("03", "plugin_security_source_changed")


def test_abandoned_callbacks_keep_capacity_until_exit() -> None:
    release = Event()
    started = [Event(), Event()]

    def block(index: int, stop: Event) -> bool:
        started[index].set()
        release.wait(5)
        return stop.is_set()

    try:
        asyncio.run(_exercise_capacity(block, started))
    finally:
        release.set()
        _await_free_slots(service._WORK_STATE.workers.slots, len(started))


def _await_free_slots(slots: BoundedSemaphore, count: int) -> None:
    with ExitStack() as acquired:
        for _ in range(count):
            assert slots.acquire(timeout=3)
            acquired.callback(slots.release)


async def _exercise_capacity(block: Callable[[int, Event], bool], started: list[Event]) -> None:
    first = asyncio.create_task(service._bounded(lambda budget: block(0, budget.stop), 2))
    assert await asyncio.to_thread(started[0].wait, 1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(service._bounded(lambda budget: block(1, budget.stop), 2))
    assert await asyncio.to_thread(started[1].wait, 1)
    with pytest.raises(TimeoutError):
        await second
    with pytest.raises(ValueError, match="capacity"):
        await service._bounded(lambda _: True, 1)


def test_verification_uses_remaining_stage_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "monotonic", iter([10.0, 10.5, 10.75]).__next__)
    assert service._verify(float, service._Budget(11.0), 5.0) == 0.5


def test_verification_discards_late_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "monotonic", iter([10.0, 10.0, 11.0]).__next__)
    with pytest.raises(TimeoutError, match="verification deadline expired"):
        service._verify(lambda _: frozenset({"approval"}), service._Budget(60.0), 1.0)


def test_abandoned_stage_starts_no_verifier_io(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "monotonic", lambda: 10.0)
    budget = service._Budget(30.0)
    budget.stop.set()
    with pytest.raises(TimeoutError, match="verification deadline expired"):
        service._verify(lambda _: pytest.fail("verification started after cancellation"), budget, 2.0)


def test_intake_capacity_has_the_same_retryable_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    intake = service.StageOneCaller(max_workers=1)
    monkeypatch.setattr(service._WORK_STATE, "intake", intake)
    monkeypatch.setattr(intake, "_submit", lambda *_: None)
    policy = ManagedPolicy(_Authority(), EXPECTED, _profile())
    try:
        result = asyncio.run(admit_managed_plugin({}, None, policy))
        assert result == service.Decision("01", "admission_capacity_exceeded")
    finally:
        intake.close()
