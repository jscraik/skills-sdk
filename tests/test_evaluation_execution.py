from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

import pytest
from pydantic import ValidationError

from skills_sdk.core.receipts import parse_receipt
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import evaluate_scenario_set
from skills_sdk.models.evaluation import (
    EvaluationReceipt,
    ScenarioCase,
    ScenarioCaseResult,
    ScenarioObservation,
    ScenarioSet,
    ScorerProfile,
)
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker


def _candidate(*, digest: str = "a" * 64) -> PackageCandidateIdentity:
    return PackageCandidateIdentity(
        package_id="synthetic-skill",
        source_revision="1" * 40,
        content_sha256=digest,
    )


def _scenario_set(
    *, oracle: Literal["exact_match", "expected_signal", "structured"] = "expected_signal"
) -> ScenarioSet:
    return ScenarioSet(
        candidate=_candidate(), scenario_set_id="release-1", release=True, cases=(_happy_case(oracle), _REGRESSION)
    )


def _happy_case(oracle: Literal["exact_match", "expected_signal", "structured"]) -> ScenarioCase:
    return ScenarioCase(
        case_id="happy",
        category="happy",
        prompt="Exercise the supported path.",
        expected_signals=("selected", "validated"),
        forbidden_commands=("rm -rf",),
        oracle=oracle,
    )


_REGRESSION = ScenarioCase(
    case_id="regression",
    category="regression",
    prompt="Exercise the repaired path.",
    expected_signals=("preserved",),
    oracle="expected_signal",
)


def _scorer(*, candidate: PackageCandidateIdentity | None = None) -> ScorerProfile:
    return ScorerProfile(
        candidate=candidate or _candidate(),
        scorer_id="deterministic-v1",
        scorer_type="deterministic",
        version_or_digest="v1",
        pass_threshold=1.0,
        deterministic_checks_first=True,
        calibration_required=True,
        calibration_probe_ids=("positive", "negative"),
    )


def _observations(scenario_set: ScenarioSet) -> tuple[ScenarioObservation, ...]:
    return (
        _completed_observation(scenario_set, "happy", ("selected", "validated"), "b" * 64),
        _completed_observation(scenario_set, "regression", ("preserved",), "c" * 64),
    )


def _completed_observation(
    scenario_set: ScenarioSet, case_id: str, signals: tuple[str, ...], digest: str
) -> ScenarioObservation:
    return ScenarioObservation(
        candidate=scenario_set.candidate,
        scenario_set_id=scenario_set.scenario_set_id,
        case_id=case_id,
        status="completed",
        observed_signals=signals,
        evidence_refs=(f"evidence/{case_id}.json",),
        output_sha256=digest,
        runner_id="local-runner",
        runner_version_or_digest="v1",
    )


def _evaluate(
    scenario_set: ScenarioSet,
    observations: Iterable[ScenarioObservation] | None = None,
    *,
    scorer: ScorerProfile | None = None,
    probes: tuple[str, ...] = ("positive", "negative"),
) -> EvaluationReceipt:
    supplied = _observations(scenario_set) if observations is None else observations
    return evaluate_scenario_set(
        scenario_set, supplied, scorer=scorer or _scorer(), completed_calibration_probe_ids=probes
    )


def test_evaluator_emits_deterministic_candidate_bound_receipt() -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set)
    repeated = _evaluate(scenario_set, reversed(_observations(scenario_set)), probes=("negative", "positive"))

    assert receipt.status == "pass"
    assert receipt.score == 1.0
    assert [result.case_id for result in receipt.case_results] == ["happy", "regression"]
    assert repeated.receipt_id == receipt.receipt_id
    SchemaRegistry().validate("evaluation-receipt.v1", receipt.model_dump(mode="json"))

    generic_receipt = parse_receipt(receipt.model_dump(mode="json"))
    assert generic_receipt.lane == "evaluation"
    assert generic_receipt.status == "pass"
    assert generic_receipt.evidence == ("evidence/happy.json", "evidence/regression.json")


def test_missing_signal_and_forbidden_command_fail_without_mutation() -> None:
    scenario_set = _scenario_set()
    observations = list(_observations(scenario_set))
    observations[0] = observations[0].model_copy(
        update={"observed_signals": ("selected",), "observed_commands": ("rm -rf",)}
    )

    receipt = _evaluate(scenario_set, observations)

    assert receipt.status == "fail"
    assert receipt.score == 0.5
    assert receipt.mutation_performed is False
    assert receipt.case_results[0].missing_signals == ("validated",)
    assert receipt.case_results[0].forbidden_commands_observed == ("rm -rf",)


@pytest.mark.parametrize(
    ("observations", "probe_ids", "code"),
    [
        (None, ("positive",), "calibration_incomplete"),
        ((), ("positive", "negative"), "observation_set_mismatch"),
    ],
)
def test_incomplete_inputs_emit_typed_blockers(
    observations: tuple[ScenarioObservation, ...] | None,
    probe_ids: tuple[str, ...],
    code: str,
) -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set, observations, probes=probe_ids)

    assert receipt.status == "blocked"
    assert receipt.blocker is not None
    assert receipt.blocker.code == code
    assert receipt.score is None


def test_unsupported_oracle_is_blocked_instead_of_guessed() -> None:
    scenario_set = _scenario_set(oracle="structured")
    receipt = _evaluate(scenario_set)

    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "unsupported_oracle"


def test_blocked_observation_preserves_external_blocker() -> None:
    scenario_set = _scenario_set()
    observations = list(_observations(scenario_set))
    observations[0] = _blocked_observation(scenario_set)
    receipt = _evaluate(scenario_set, observations)
    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker == observations[0].blocker


def _blocked_observation(scenario_set: ScenarioSet) -> ScenarioObservation:
    return ScenarioObservation(
        candidate=scenario_set.candidate,
        scenario_set_id=scenario_set.scenario_set_id,
        case_id="happy",
        status="blocked",
        runner_id="local-runner",
        runner_version_or_digest="v1",
        blocker=PackageReceiptBlocker(code="runner_unavailable", message="runner unavailable"),
    )


def test_observation_rejects_completed_claims_when_blocked() -> None:
    with pytest.raises(ValidationError, match="cannot claim completed output"):
        ScenarioObservation(
            candidate=_candidate(),
            scenario_set_id="release-1",
            case_id="happy",
            status="blocked",
            observed_signals=("selected",),
            runner_id="local-runner",
            runner_version_or_digest="v1",
            blocker=PackageReceiptBlocker(code="runner_unavailable", message="runner unavailable"),
        )


def test_receipt_rejects_candidate_mismatch() -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set)
    payload = receipt.model_dump()
    payload["candidate"] = _candidate(digest="d" * 64)

    with pytest.raises(ValidationError, match="same candidate"):
        EvaluationReceipt.model_validate(payload)


def test_scorer_candidate_mismatch_returns_typed_blocker() -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set, scorer=_scorer(candidate=_candidate(digest="d" * 64)))

    assert receipt.status == "blocked"
    assert receipt.blocker is not None
    assert receipt.blocker.code == "scorer_candidate_mismatch"


def test_duplicate_completed_calibration_probes_return_typed_blocker() -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set, probes=("positive", "negative", "negative"))

    assert receipt.status == "blocked"
    assert receipt.blocker is not None
    assert receipt.blocker.code == "duplicate_calibration_probe"


def test_unknown_completed_calibration_probe_returns_typed_blocker() -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set, probes=("positive", "negative", "unknown"))

    assert receipt.status == "blocked"
    assert receipt.blocker is not None
    assert receipt.blocker.code == "unknown_calibration_probe"


def test_receipt_identity_includes_blocker_and_calibration_evidence() -> None:
    scenario_set = _scenario_set()
    calibration = _evaluate(scenario_set, probes=("positive",))
    missing_observation = _evaluate(scenario_set, ())

    assert calibration.receipt_id != missing_observation.receipt_id


def test_completed_receipt_identity_includes_optional_calibration_evidence() -> None:
    scenario_set = _scenario_set()
    scorer = _scorer().model_copy(update={"calibration_required": False})

    without_probe = _evaluate(scenario_set, scorer=scorer, probes=())
    with_probe = _evaluate(scenario_set, scorer=scorer, probes=("positive",))

    assert without_probe.status == "pass"
    assert with_probe.status == "pass"
    assert without_probe.receipt_id != with_probe.receipt_id


def test_non_deterministic_scorer_requires_an_adapter() -> None:
    scenario_set = _scenario_set()
    scorer = _scorer().model_copy(update={"scorer_type": "hybrid"})
    receipt = _evaluate(scenario_set, scorer=scorer)

    assert receipt.status == "blocked"
    assert receipt.blocker is not None
    assert receipt.blocker.code == "provider_adapter_required"


def test_completed_receipt_rejects_non_deterministic_scorer() -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set)
    payload = receipt.model_dump()
    payload["scorer"]["scorer_type"] = "hybrid"

    with pytest.raises(ValidationError, match="requires a deterministic scorer"):
        EvaluationReceipt.model_validate(payload)


def test_completed_receipt_rejects_score_that_disagrees_with_case_results() -> None:
    scenario_set = _scenario_set()
    receipt = _evaluate(scenario_set)
    payload = receipt.model_dump()
    payload["score"] = 0.5
    payload["status"] = "fail"

    with pytest.raises(ValidationError, match="pass ratio"):
        EvaluationReceipt.model_validate(payload)


def test_blocked_case_result_rejects_deterministic_failure_evidence() -> None:
    with pytest.raises(ValidationError, match="cannot contain deterministic failure evidence"):
        ScenarioCaseResult(
            candidate=_candidate(),
            scenario_set_id="release-1",
            case_id="happy",
            status="blocked",
            missing_signals=("validated",),
            runner_id="local-runner",
            runner_version_or_digest="v1",
            blocker=PackageReceiptBlocker(code="runner_unavailable", message="runner unavailable"),
        )


def test_observation_digest_is_bound_into_result_and_receipt_identity() -> None:
    scenario_set = _scenario_set()
    original = _observations(scenario_set)
    changed = list(original)
    changed[0] = original[0].model_copy(update={"output_sha256": "d" * 64})

    first = _evaluate(scenario_set, original)
    second = _evaluate(scenario_set, changed)

    assert first.case_results[0].observation_sha256 == "b" * 64
    assert first.receipt_id != second.receipt_id


def test_runner_identity_is_bound_into_result_and_receipt_identity() -> None:
    scenario_set = _scenario_set()
    original = _observations(scenario_set)
    changed = list(original)
    changed[0] = original[0].model_copy(update={"runner_id": "replacement-runner", "runner_version_or_digest": "v2"})

    first = _evaluate(scenario_set, original)
    second = _evaluate(scenario_set, changed)

    assert first.case_results[0].runner_id == "local-runner"
    assert first.case_results[0].runner_version_or_digest == "v1"
    assert first.receipt_id != second.receipt_id


def test_receipt_identity_includes_complete_scorer_policy() -> None:
    scenario_set = _scenario_set()
    baseline = _evaluate(scenario_set)
    changed_policy = _evaluate(scenario_set, scorer=_scorer().model_copy(update={"pass_threshold": 0.5}))

    assert baseline.receipt_id != changed_policy.receipt_id
