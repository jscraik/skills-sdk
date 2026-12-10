"""Validation boundaries for supplied runtime execution evidence."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ValidationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.receipts import parse_receipt
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.evaluation import EvaluationReceipt, ScorerProfile
from skills_sdk.models.lifecycle import InstallPlan, RuntimeTarget
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.provider_execution import ProviderExecutionResult
from skills_sdk.models.runtime_evidence import (
    ActivationObservation,
    DiscoveryObservation,
    InstallationResult,
    RollbackJournal,
    RollbackOutcome,
    RuntimeEvidenceBlocker,
    RuntimeOutcomeReceipt,
)
from tests.test_runtime_execution_evidence import (
    _blocker,
    _installation,
    _observation_chain,
    _observation_schemas,
    _outcome,
    _plan,
    _removal_entry,
    _rollback_journal,
    _successful_rollback,
)

_FORBIDDEN_HOST_DEPENDENCIES = (
    "pathlib",
    "open(",
    "write_text",
    "subprocess",
    "requests",
    "httpx",
    "socket",
    "agent_skills",
    "foundry",
    "tessl",
)


def _assert_installation_payload_rejected(payload: dict[str, object], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        InstallationResult.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("installation-result.v1", payload)


def _assert_missing_lane_rejected(schema: str, receipt: BaseModel) -> None:
    payload = receipt.model_dump(mode="json")
    del payload["lane"]
    with pytest.raises(ValidationError, match=r"lane\s+Field required"):
        type(receipt).model_validate(payload)
    with pytest.raises(ContractError, match="rejected the payload"):
        SchemaRegistry().validate(schema, payload)
    with pytest.raises(ContractError, match="rejected the payload"):
        parse_receipt(payload)


def _assert_rollback_version_binding(
    installation: InstallationResult, journal: RollbackJournal, rollback: RollbackOutcome
) -> None:
    update = {"version": "9.9.9"}
    with pytest.raises(ValueError, match="version"):
        journal.model_copy(update=update).validate_against_installation_result(installation)
    with pytest.raises(ValueError, match="version"):
        rollback.model_copy(update=update).validate_against_journal(journal)


def _assert_observation_version_binding(
    installation: InstallationResult,
    discovery: DiscoveryObservation,
    activation: ActivationObservation,
    outcome: RuntimeOutcomeReceipt,
) -> None:
    update = {"version": "9.9.9"}
    with pytest.raises(ValueError, match="version"):
        discovery.model_copy(update=update).validate_against_installation_result(installation)
    with pytest.raises(ValueError, match="version"):
        activation.model_copy(update=update).validate_against_discovery(discovery)
    with pytest.raises(ValueError, match="version"):
        outcome.model_copy(update=update).validate_against_activation(activation)


def _provider_result(candidate: PackageCandidateIdentity) -> ProviderExecutionResult:
    fixture = Path(__file__).parent / "fixtures/provider-execution/result-accepted.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    payload["candidate"] = candidate.model_dump(mode="json")
    return ProviderExecutionResult.model_validate(payload)


def _runtime_scorer(candidate: PackageCandidateIdentity) -> ScorerProfile:
    return ScorerProfile(
        candidate=candidate,
        scorer_id="runtime-scorer",
        scorer_type="deterministic",
        version_or_digest="v1",
        pass_threshold=1.0,
        deterministic_checks_first=True,
        calibration_required=False,
    )


def _evaluation_receipt(candidate: PackageCandidateIdentity) -> EvaluationReceipt:
    return EvaluationReceipt(
        receipt_id="evaluation-receipt-1234",
        candidate=candidate,
        scenario_set_id="runtime-scenarios",
        scorer=_runtime_scorer(candidate),
        status="blocked",
        blocker=PackageReceiptBlocker(code="runtime_blocked", message="Runtime evaluation was blocked."),
    )


def _outcome_with_receipt_refs(
    plan: InstallPlan,
    activation: ActivationObservation,
    provider_result: ProviderExecutionResult,
    evaluation: EvaluationReceipt,
) -> RuntimeOutcomeReceipt:
    return _outcome(
        plan,
        activation,
        provider_result_id=provider_result.result_id,
        provider_result_sha256=canonical_json_sha256(provider_result.model_dump(mode="json")),
        evaluation_receipt_id=evaluation.receipt_id,
        evaluation_receipt_sha256=canonical_json_sha256(evaluation.model_dump(mode="json")),
    )


def _assert_optional_receipt_digest_binding(
    outcome: RuntimeOutcomeReceipt, provider_result: ProviderExecutionResult, evaluation: EvaluationReceipt
) -> None:
    with pytest.raises(ValueError, match="complete provider execution result"):
        invalid_provider = outcome.model_copy(update={"provider_result_sha256": "f" * 64})
        invalid_provider.validate_against_provider_result(provider_result)
    with pytest.raises(ValueError, match="complete evaluation receipt"):
        invalid_evaluation = outcome.model_copy(update={"evaluation_receipt_sha256": "f" * 64})
        invalid_evaluation.validate_against_evaluation_receipt(evaluation)


@pytest.mark.parametrize(
    ("schema_name", "payload"),
    [
        (
            "installation-result.v1",
            {"status": "completed", "resulting_lock_sha256": None},
        ),
        (
            "runtime-outcome.v1",
            {"status": "completed", "output_sha256": None},
        ),
    ],
)
def test_direct_draft_rejects_incomplete_success_states(schema_name: str, payload: dict[str, object]) -> None:
    plan = _plan()
    installation, _, activation = _observation_chain(plan)
    if schema_name == "installation-result.v1":
        complete = installation.model_dump(mode="json")
    else:
        complete = _outcome(plan, activation).model_dump(mode="json")
    complete.update(payload)

    validator = Draft202012Validator(SchemaRegistry().load(schema_name), format_checker=FormatChecker())
    assert list(validator.iter_errors(complete))


def test_model_registry_and_draft_reject_host_paths_and_secrets() -> None:
    plan = _plan()
    payload = _installation(plan).model_dump(mode="json")
    payload["evidence"] = ["/" + "Users/alice/runtime.json"]
    _assert_installation_payload_rejected(payload, r"portable|machine-path")

    blocked = _installation(plan).model_dump(mode="json")
    blocked["blocker"] = {**_blocker(), "message": "token=plainvalue"}
    blocked["status"] = "failed"
    blocked["resulting_lock_sha256"] = None
    _assert_installation_payload_rejected(blocked, "credential-shaped")


def test_rejected_fixture_cannot_embed_a_machine_path() -> None:
    fixture = Path(__file__).parent / "fixtures/runtime-evidence/rejected-machine-path.json"
    payload = _installation(_plan()).model_dump(mode="json")
    payload.update(json.loads(fixture.read_text(encoding="utf-8")))
    with pytest.raises(ValidationError, match=r"portable|machine-path"):
        InstallationResult.model_validate(payload)
    assert list(Draft202012Validator(SchemaRegistry().load("installation-result.v1")).iter_errors(payload))


def test_installation_revalidates_forged_nested_blocker() -> None:
    fixture = Path(__file__).parent / "fixtures/runtime-evidence/rejected-machine-path.json"
    unsafe_path = json.loads(fixture.read_text(encoding="utf-8"))["evidence"][0]
    payload = _installation(_plan()).model_dump(mode="json")
    blocker = RuntimeEvidenceBlocker.model_construct(
        code="runtime_blocked",
        category="runtime",
        message=f"Blocked at {unsafe_path}",
        evidence_refs=("evidence/runtime-blocker.json",),
    )
    payload.update(status="blocked", mutation_performed=False, resulting_lock_sha256=None, blocker=blocker)

    with pytest.raises(ValidationError, match="machine-path"):
        InstallationResult.model_validate(payload)


def test_runtime_receipt_families_require_lane_at_every_public_boundary() -> None:
    plan = _plan()
    installation, discovery, activation = _observation_chain(plan)
    outcome = _outcome(plan, activation)
    journal = _rollback_journal(plan, installation, (_removal_entry(),))
    rollback = _successful_rollback(plan, journal)
    receipts = _observation_schemas(installation, discovery, activation, outcome)
    receipts = (receipts[0], ("rollback-outcome.v1", rollback), *receipts[1:])

    for schema, receipt in receipts:
        _assert_missing_lane_rejected(schema, receipt)


def test_runtime_outcome_optional_refs_are_all_or_none() -> None:
    plan = _plan()
    _, _, activation = _observation_chain(plan)
    with pytest.raises(ValidationError, match="provider result reference"):
        _outcome(plan, activation, provider_result_id="provider-result-1234")


def test_every_downstream_hop_binds_package_version() -> None:
    plan = _plan()
    installation, discovery, activation = _observation_chain(plan)
    journal = _rollback_journal(plan, installation, (_removal_entry(),))
    rollback = _successful_rollback(plan, journal)
    outcome = _outcome(plan, activation)

    _assert_rollback_version_binding(installation, journal, rollback)
    _assert_observation_version_binding(installation, discovery, activation, outcome)


def test_runtime_outcome_optional_receipts_bind_exact_objects() -> None:
    plan = _plan()
    _, _, activation = _observation_chain(plan)
    assert plan.candidate is not None
    provider_result = _provider_result(plan.candidate)
    evaluation = _evaluation_receipt(plan.candidate)
    outcome = _outcome_with_receipt_refs(plan, activation, provider_result, evaluation)

    outcome.validate_against_provider_result(provider_result)
    outcome.validate_against_evaluation_receipt(evaluation)
    _assert_optional_receipt_digest_binding(outcome, provider_result, evaluation)


@pytest.mark.parametrize("module", ["runtime_evidence", "runtime_installation", "runtime_observation"])
def test_runtime_evidence_module_has_no_host_execution_dependencies(module: str) -> None:
    models = Path(__file__).parents[1] / "src/skills_sdk/models"
    source = (models / f"{module}.py").read_text(encoding="utf-8")
    for forbidden in _FORBIDDEN_HOST_DEPENDENCIES:
        assert forbidden not in source.lower()


def test_generic_parser_rejects_non_receipt_rollback_journal() -> None:
    with pytest.raises(ContractError, match="unsupported_receipt_family"):
        parse_receipt({"schema_version": "rollback-journal/v1"})


def test_generated_schemas_declare_structural_and_semantic_boundaries() -> None:
    for name in (
        "installation-result.v1",
        "rollback-journal.v1",
        "rollback-outcome.v1",
        "discovery-observation.v1",
        "activation-observation.v1",
        "runtime-outcome.v1",
    ):
        schema = SchemaRegistry().load(name)
        assert schema["x-skills-sdk-semantic-validator"]["entrypoint"].endswith("SchemaRegistry.validate")
        assert "standard JSON Schema validates one payload structurally" in schema["$comment"]


def test_unknown_fields_cannot_smuggle_host_or_raw_runtime_data() -> None:
    payload = _installation(_plan()).model_dump(mode="json")
    for field in ("absolute_path", "raw_log", "credentials", "environment"):
        invalid = deepcopy(payload)
        invalid[field] = "forbidden"
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            InstallationResult.model_validate(invalid)


@pytest.mark.parametrize(
    ("field", "forged"),
    (
        (
            "candidate",
            PackageCandidateIdentity.model_construct(
                schema_version="package-candidate/v1",
                package_id="synthetic-skill",
                source_revision="invalid-revision",
                content_sha256="a" * 64,
            ),
        ),
        ("target", RuntimeTarget.model_construct(scope="project", target_id="invalid target")),
    ),
)
def test_runtime_evidence_revalidates_external_nested_models(field: str, forged: object) -> None:
    payload = _installation(_plan()).model_dump(mode="python")
    payload[field] = forged

    with pytest.raises(ValidationError):
        InstallationResult.model_validate(payload)


def test_runtime_evidence_accepts_native_aware_datetime() -> None:
    payload = _installation(_plan()).model_dump(mode="json")
    payload["observed_at"] = datetime(2026, 9, 2, 9, tzinfo=UTC)
    assert InstallationResult.model_validate(payload).observed_at == payload["observed_at"]
