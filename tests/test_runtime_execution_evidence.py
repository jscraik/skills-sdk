"""Bound installation, discovery, activation, and rollback observations."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ValidationError

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.receipts import parse_receipt
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.lifecycle import InstallPlan, RuntimeFile, RuntimeLockEntry, RuntimeTarget
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.registry import RegistryIdentity
from skills_sdk.models.runtime_evidence import (
    ActivationObservation,
    DiscoveryObservation,
    InstallationResult,
    MutationRaceEvidence,
    RollbackJournal,
    RollbackJournalEntry,
    RollbackOutcome,
    RuntimeOutcomeReceipt,
)

NOW = "2026-09-02T09:00:00Z"
_INSTALLATION_IDENTITY_FIELDS = (
    "candidate",
    "package_name",
    "version",
    "package_digest",
    "plan_id",
    "plan_sha256",
    "target",
)


_PLAN_ID_FIELDS = (
    "candidate",
    "package_name",
    "version",
    "package_digest",
    "package_receipt_id",
    "registry",
    "registry_preparation_receipt_id",
    "registry_input_receipt_id",
    "current_lock_sha256",
    "rollback_lock_sha256",
    "target",
    "status",
    "evidence",
    "operation",
    "proposed_lock_sha256",
    "proposed_entry",
)


def _proposed_entry() -> RuntimeLockEntry:
    files = (RuntimeFile(path="SKILL.md", sha256="c" * 64),)
    candidate = _candidate(files)
    return RuntimeLockEntry(
        package_name=candidate.package_id,
        version="0.1.0",
        candidate=candidate,
        package_digest="b" * 64,
        registry=RegistryIdentity(registry_id="private-registry", namespace="team"),
        package_receipt_id="package-receipt-1234",
        registry_preparation_receipt_id="registry-preparation-1234",
        target=RuntimeTarget(scope="project", target_id="project-runtime"),
        files=files,
    )


def _candidate(files: tuple[RuntimeFile, ...]) -> PackageCandidateIdentity:
    return PackageCandidateIdentity(
        package_id="synthetic-skill",
        source_revision="1" * 40,
        content_sha256=candidate_content_sha256(files),
    )


def _install_plan_binding(entry: RuntimeLockEntry) -> dict[str, object]:
    return {
        "candidate": entry.candidate.model_dump(mode="json"),
        "package_name": entry.package_name,
        "version": entry.version,
        "package_digest": entry.package_digest,
        "package_receipt_id": entry.package_receipt_id,
        "target": entry.target.model_dump(mode="json"),
        "registry": entry.registry.model_dump(mode="json"),
        "registry_preparation_receipt_id": entry.registry_preparation_receipt_id,
        "registry_input_receipt_id": entry.package_receipt_id,
        "proposed_entry": entry.model_dump(mode="json"),
    }


def _install_plan_with_id(payload: dict[str, object]) -> InstallPlan:
    identity = {key: payload[key] for key in _PLAN_ID_FIELDS}
    return InstallPlan.model_validate({**payload, "plan_id": f"install-plan-{canonical_json_sha256(identity)[:24]}"})


def _observation_chain(plan: InstallPlan) -> tuple[InstallationResult, DiscoveryObservation, ActivationObservation]:
    installation = _installation(plan)
    discovery = _discovery(plan, installation)
    return installation, discovery, _activation(plan, discovery)


def _observation_schemas(
    installation: InstallationResult,
    discovery: DiscoveryObservation,
    activation: ActivationObservation,
    outcome: RuntimeOutcomeReceipt,
) -> tuple[tuple[str, BaseModel], ...]:
    return (
        ("installation-result.v1", installation),
        ("discovery-observation.v1", discovery),
        ("activation-observation.v1", activation),
        ("runtime-outcome.v1", outcome),
    )


def _assert_registered_and_parseable(schema: str, receipt: BaseModel) -> None:
    payload = receipt.model_dump(mode="json")
    SchemaRegistry().validate(schema, payload)
    parsed = parse_receipt(payload)
    assert parsed.candidate is not None
    assert parsed.candidate.package_id == "synthetic-skill"
    assert parsed.status == "pass"


def _rollback_journal(
    plan: InstallPlan, installation: InstallationResult, entries: tuple[RollbackJournalEntry, ...]
) -> RollbackJournal:
    return RollbackJournal.model_validate(
        dict(
            _common(plan),
            journal_id="rollback-journal-1234",
            installation_result_id=installation.receipt_id,
            installation_result_sha256=canonical_json_sha256(installation.model_dump(mode="json")),
            rollback_lock_sha256=plan.current_lock_sha256,
            entries=entries,
            mutation_performed=True,
        )
    )


def _removal_entry() -> RollbackJournalEntry:
    return RollbackJournalEntry(
        sequence=0,
        path="SKILL.md",
        action="remove",
        status="applied",
        before_sha256="c" * 64,
        evidence_refs=("evidence/rollback-step.json",),
    )


def _restore_entry() -> RollbackJournalEntry:
    return RollbackJournalEntry(
        sequence=0, path="SKILL.md", action="restore", status="applied", evidence_refs=("evidence/rollback-step.json",)
    )


def _incomplete_restore_entry(status: Literal["failed", "planned", "skipped"]) -> RollbackJournalEntry:
    return RollbackJournalEntry(
        sequence=1,
        path="README.md",
        action="restore",
        status=status,
        evidence_refs=("evidence/rollback-incomplete.json",),
    )


def _rollback_binding(plan: InstallPlan, journal: RollbackJournal) -> dict[str, object]:
    return {
        **_common(plan),
        "lane": "runtime_rollback",
        "journal_id": journal.journal_id,
        "journal_sha256": canonical_json_sha256(journal.model_dump(mode="json")),
        "rollback_lock_sha256": journal.rollback_lock_sha256,
    }


def _successful_rollback(plan: InstallPlan, journal: RollbackJournal) -> RollbackOutcome:
    return RollbackOutcome.model_validate(
        {
            **_rollback_binding(plan, journal),
            "receipt_id": "rollback-outcome-1234",
            "resulting_lock_sha256": journal.rollback_lock_sha256,
            "status": "rolled_back",
            "mutation_performed": True,
        }
    )


def _blocked_installation(plan: InstallPlan) -> InstallationResult:
    payload = _installation(plan).model_dump(mode="json")
    payload.update(status="blocked", mutation_performed=False, resulting_lock_sha256=None, blocker=_blocker())
    return InstallationResult.model_validate(payload)


def _forge_mutating_no_change(blocked: InstallationResult) -> InstallationResult:
    result = _installation(_no_change_plan())
    return result.model_copy(
        update={
            "status": "failed",
            "mutation_performed": True,
            "resulting_lock_sha256": None,
            "blocker": blocked.blocker,
        }
    )


def _rebind_journal(journal: RollbackJournal, installation: InstallationResult) -> RollbackJournal:
    binding = {name: getattr(installation, name) for name in _INSTALLATION_IDENTITY_FIELDS}
    binding.update(
        installation_result_id=installation.receipt_id,
        installation_result_sha256=canonical_json_sha256(installation.model_dump(mode="json")),
        rollback_lock_sha256=installation.current_lock_sha256,
    )
    return journal.model_copy(update=binding)


def _assert_rollback_requires_install_mutation(installation: InstallationResult, journal: RollbackJournal) -> None:
    with pytest.raises(ValueError, match="performed a mutation"):
        journal.validate_against_installation_result(installation)

    forged_no_change = _forge_mutating_no_change(installation)
    forged_journal = _rebind_journal(journal, forged_no_change)
    with pytest.raises(ValidationError, match="cannot claim mutation"):
        forged_journal.validate_against_installation_result(forged_no_change)


def _assert_rollback_failure_requires_matching_mutation(
    plan: InstallPlan, journal: RollbackJournal, non_mutating: RollbackJournal
) -> None:
    for bound_journal, mutation_performed in ((journal, False), (non_mutating, True)):
        failed = RollbackOutcome.model_validate(
            {
                **_rollback_binding(plan, bound_journal),
                "receipt_id": "rollback-outcome-failed-1234",
                "status": "rollback_failed",
                "mutation_performed": mutation_performed,
                "blocker": _blocker(),
            }
        )
        with pytest.raises(ValueError, match="mutation state must match"):
            failed.validate_against_journal(bound_journal)


def _mismatched_race() -> dict[str, object]:
    return {
        "expected_lock_sha256": "1" * 64,
        "observed_lock_sha256": "2" * 64,
        "detected_at": NOW,
        "evidence_refs": ["evidence/race.json"],
    }


def _assert_mutating_no_change_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="cannot claim mutation"):
        InstallationResult.model_validate(payload)
    with pytest.raises(ContractError):
        parse_receipt(payload)


def _plan() -> InstallPlan:
    entry = _proposed_entry()
    payload = {
        "schema_version": "install-plan/v1",
        **_install_plan_binding(entry),
        "status": "planned",
        "operation": "install",
        "current_lock_sha256": "d" * 64,
        "rollback_lock_sha256": "d" * 64,
        "proposed_lock_sha256": "e" * 64,
        "evidence": ["evidence/install-plan.json"],
        "mutation_performed": False,
    }
    return _install_plan_with_id(payload)


def _no_change_plan() -> InstallPlan:
    payload = _plan().model_dump(mode="json")
    payload["operation"] = "no_change"
    payload["proposed_lock_sha256"] = payload["current_lock_sha256"]
    return _install_plan_with_id(payload)


def _common(plan: InstallPlan) -> dict[str, object]:
    assert plan.candidate is not None
    assert plan.package_digest is not None
    return {
        "candidate": plan.candidate.model_dump(mode="json"),
        "package_name": plan.package_name,
        "version": plan.version,
        "package_digest": plan.package_digest,
        "plan_id": plan.plan_id,
        "plan_sha256": canonical_json_sha256(plan.model_dump(mode="json")),
        "target": plan.target.model_dump(mode="json"),
        "adapter": {"adapter_id": "codex-host", "adapter_version": "1.0.0"},
        "observed_at": NOW,
        "evidence": ["evidence/runtime-observation.json"],
    }


def _blocker() -> dict[str, object]:
    return {
        "code": "runtime_blocked",
        "category": "runtime",
        "message": "Runtime observation was blocked.",
        "evidence_refs": ["evidence/runtime-blocker.json"],
    }


def _installation(plan: InstallPlan) -> InstallationResult:
    payload = {
        **_common(plan),
        "schema_version": "installation-result/v1",
        "receipt_id": "installation-result-1234",
        "lane": "runtime_installation",
        "operation": plan.operation,
        "current_lock_sha256": plan.current_lock_sha256,
        "proposed_lock_sha256": plan.proposed_lock_sha256,
        "resulting_lock_sha256": plan.proposed_lock_sha256,
        "status": "completed",
        "mutation_performed": plan.operation != "no_change",
    }
    return InstallationResult.model_validate(payload)


def _discovery(plan: InstallPlan, installation: InstallationResult) -> DiscoveryObservation:
    return DiscoveryObservation.model_validate(
        {
            **_common(plan),
            "receipt_id": "discovery-observation-1234",
            "lane": "runtime_discovery",
            "installation_result_id": installation.receipt_id,
            "installation_result_sha256": canonical_json_sha256(installation.model_dump(mode="json")),
            "method_id": "manifest-scan",
            "status": "discovered",
        }
    )


def _activation(plan: InstallPlan, discovery: DiscoveryObservation) -> ActivationObservation:
    return ActivationObservation.model_validate(
        {
            **_common(plan),
            "receipt_id": "activation-observation-1234",
            "lane": "runtime_activation",
            "discovery_receipt_id": discovery.receipt_id,
            "discovery_receipt_sha256": canonical_json_sha256(discovery.model_dump(mode="json")),
            "mechanism_id": "runtime-selection",
            "status": "active",
            "mutation_performed": False,
        }
    )


def _outcome_payload(plan: InstallPlan, activation: ActivationObservation) -> dict[str, object]:
    return {
        **_common(plan),
        "receipt_id": "runtime-outcome-1234",
        "lane": "runtime_outcome",
        "activation_receipt_id": activation.receipt_id,
        "activation_receipt_sha256": canonical_json_sha256(activation.model_dump(mode="json")),
        "invocation_id": "scenario-run-1",
        "input_sha256": "4" * 64,
        "output_sha256": "5" * 64,
        "duration_ms": 42,
        "status": "completed",
    }


def _outcome(plan: InstallPlan, activation: ActivationObservation, **updates: object) -> RuntimeOutcomeReceipt:
    return RuntimeOutcomeReceipt.model_validate({**_outcome_payload(plan, activation), **updates})


def test_runtime_evidence_chain_is_registered_bound_and_parseable() -> None:
    plan = _plan()
    installation, discovery, activation = _observation_chain(plan)
    outcome = _outcome(plan, activation)
    installation.validate_against_install_plan(plan)
    discovery.validate_against_installation_result(installation)
    activation.validate_against_discovery(discovery)
    outcome.validate_against_activation(activation)

    for schema, receipt in _observation_schemas(installation, discovery, activation, outcome):
        _assert_registered_and_parseable(schema, receipt)


def test_rollback_journal_and_outcome_bind_complete_upstream_evidence() -> None:
    plan = _plan()
    installation = _installation(plan)
    journal = _rollback_journal(plan, installation, (_removal_entry(),))
    journal.validate_against_installation_result(installation)
    outcome = _successful_rollback(plan, journal)

    outcome.validate_against_journal(journal)
    SchemaRegistry().validate("rollback-journal.v1", journal.model_dump(mode="json"))
    SchemaRegistry().validate("rollback-outcome.v1", outcome.model_dump(mode="json"))
    assert parse_receipt(outcome.model_dump(mode="json")).status == "blocked"


def test_mutation_race_requires_distinct_lock_digests() -> None:
    with pytest.raises(ValidationError, match="distinct expected and observed"):
        MutationRaceEvidence(
            expected_lock_sha256="a" * 64,
            observed_lock_sha256="a" * 64,
            detected_at=datetime.fromisoformat(NOW),
            evidence_refs=("evidence/race.json",),
        )


def test_mutation_race_expected_digest_binds_the_upstream_lock() -> None:
    plan = _plan()
    payload = _installation(plan).model_dump(mode="json")
    payload.update(status="failed", resulting_lock_sha256=None, blocker=_blocker(), race=_mismatched_race())
    result = InstallationResult.model_validate(payload)

    with pytest.raises(ValueError, match="race must bind the plan current lock"):
        result.validate_against_install_plan(plan)


def test_cross_object_binding_fails_closed() -> None:
    plan = _plan()
    installation = _installation(plan).model_copy(update={"plan_sha256": "f" * 64})
    with pytest.raises(ValueError, match="complete install plan"):
        installation.validate_against_install_plan(plan)


def test_completed_no_change_observation_does_not_claim_mutation() -> None:
    plan = _no_change_plan()
    result = _installation(plan)
    result.validate_against_install_plan(plan)

    forged_payload = {**result.model_dump(mode="json"), "mutation_performed": True}
    _assert_mutating_no_change_rejected(forged_payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("installation-result.v1", forged_payload)
    validator = Draft202012Validator(SchemaRegistry().load("installation-result.v1"))
    assert list(validator.iter_errors(forged_payload))

    forged_copy = result.model_copy(update={"mutation_performed": True})
    _assert_mutating_no_change_rejected(forged_copy.model_dump(mode="json"))


@pytest.mark.parametrize("status", ["failed", "blocked", "indeterminate"])
def test_no_change_observation_never_claims_mutation(status: str) -> None:
    payload = _installation(_no_change_plan()).model_dump(mode="json")
    payload.update(status=status, mutation_performed=True, resulting_lock_sha256=None, blocker=_blocker())
    with pytest.raises(ValidationError, match="cannot claim mutation"):
        InstallationResult.model_validate(payload)


def test_installation_operation_is_required_and_binds_the_plan() -> None:
    plan = _plan()
    payload = _installation(plan).model_dump(mode="json")
    del payload["operation"]
    with pytest.raises(ValidationError, match=r"operation\s+Field required"):
        InstallationResult.model_validate(payload)

    result = _installation(plan).model_copy(update={"operation": "update"})
    with pytest.raises(ValueError, match="plan operation"):
        result.validate_against_install_plan(plan)


def test_rollback_chain_requires_mutating_upstream_evidence() -> None:
    plan = _plan()
    installation = _blocked_installation(plan)
    journal = _rollback_journal(plan, installation, (_restore_entry(),))
    _assert_rollback_requires_install_mutation(installation, journal)

    planned = journal.entries[0].model_copy(update={"status": "planned"})
    non_mutating = journal.model_copy(update={"entries": (planned,), "mutation_performed": False})
    outcome = _successful_rollback(plan, non_mutating)
    with pytest.raises(ValueError, match="journal with an applied mutation"):
        outcome.validate_against_journal(non_mutating)

    _assert_rollback_failure_requires_matching_mutation(plan, journal, non_mutating)


@pytest.mark.parametrize("incomplete_status", ["failed", "planned", "skipped"])
def test_rolled_back_outcome_requires_every_journal_entry_applied(
    incomplete_status: Literal["failed", "planned", "skipped"],
) -> None:
    plan = _plan()
    installation = _installation(plan)
    journal = _rollback_journal(plan, installation, (_restore_entry(), _incomplete_restore_entry(incomplete_status)))
    outcome = _successful_rollback(plan, journal)

    with pytest.raises(ValueError, match="every journal entry"):
        outcome.validate_against_journal(journal)
    assert parse_receipt(outcome.model_dump(mode="json")).status == "blocked"
