"""Deterministic evaluation over externally produced scenario observations."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypedDict

from skills_sdk.core.digests import canonical_json_sha256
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

if TYPE_CHECKING:
    from skills_sdk.models.evaluation_v2 import ScenarioObservationV2, ScenarioSetV2


def _blocker(code: str, message: str, evidence_refs: tuple[str, ...] = ()) -> PackageReceiptBlocker:
    return PackageReceiptBlocker(code=code, message=message, evidence_refs=evidence_refs)


@dataclass(frozen=True)
class _EvaluationAdmission:
    completed_probes: tuple[str, ...] = ()
    blocker: PackageReceiptBlocker | None = None


def _evaluation_admission(
    scenario_set: ScenarioSet | ScenarioSetV2, scorer: ScorerProfile, supplied: tuple[str, ...]
) -> _EvaluationAdmission:
    problem = _scorer_blocker(scorer, scenario_set.candidate)
    if problem is not None:
        return _EvaluationAdmission(blocker=problem)
    return _calibration_admission(scorer, supplied)


def _scorer_blocker(scorer: ScorerProfile, candidate: PackageCandidateIdentity) -> PackageReceiptBlocker | None:
    if scorer.candidate != candidate:
        return _blocker("scorer_candidate_mismatch", "scorer and scenario set must bind the same candidate")
    if scorer.scorer_type != "deterministic":
        return _blocker("provider_adapter_required", "the local evaluator accepts deterministic scorers only")
    return None


def _calibration_admission(scorer: ScorerProfile, supplied: tuple[str, ...]) -> _EvaluationAdmission:
    problem = _invalid_probes(supplied, scorer.calibration_probe_ids)
    if problem is not None:
        return _EvaluationAdmission(blocker=problem)
    supplied_set = set(supplied)
    completed = _completed_probes(scorer, supplied_set)
    if scorer.calibration_required and supplied_set != set(scorer.calibration_probe_ids):
        blocker = _blocker("calibration_incomplete", "completed calibration probes must match the scorer profile")
        return _EvaluationAdmission(completed, blocker)
    return _EvaluationAdmission(completed)


def _completed_probes(scorer: ScorerProfile, supplied: set[str]) -> tuple[str, ...]:
    return tuple(probe for probe in scorer.calibration_probe_ids if probe in supplied)


def _invalid_probes(supplied: tuple[str, ...], declared: tuple[str, ...]) -> PackageReceiptBlocker | None:
    if not all(map(_valid_probe, supplied)):
        return _blocker("invalid_calibration_probe", "completed calibration probe ids must be non-empty text")
    unique = set(supplied)
    if len(supplied) != len(unique):
        return _blocker("duplicate_calibration_probe", "completed calibration probe ids must be unique")
    if unique - set(declared):
        return _blocker("unknown_calibration_probe", "completed probes must be declared by the scorer profile")
    return None


def _valid_probe(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _observations_blocker(
    scenario_set: ScenarioSet | ScenarioSetV2, observations: tuple[ScenarioObservation | ScenarioObservationV2, ...]
) -> PackageReceiptBlocker | None:
    ids = _observation_ids(observations)
    if len(ids) != len(set(ids)):
        return _blocker("duplicate_observation", "scenario observations must have unique case ids")
    if set(ids) != _case_ids(scenario_set):
        return _blocker("observation_set_mismatch", "observations must cover exactly the scenario set cases")
    if not _observations_bind_scenario_set(scenario_set, observations):
        return _blocker("observation_identity_mismatch", "observations must bind the same candidate and scenario set")
    return None


def _observation_ids(observations: tuple[ScenarioObservation | ScenarioObservationV2, ...]) -> tuple[str, ...]:
    return tuple(item.case_id for item in observations)


def _case_ids(scenario_set: ScenarioSet | ScenarioSetV2) -> set[str]:
    return {case.case_id for case in scenario_set.cases}


def _observations_bind_scenario_set(
    scenario_set: ScenarioSet | ScenarioSetV2, observations: tuple[ScenarioObservation | ScenarioObservationV2, ...]
) -> bool:
    identity = scenario_set.candidate, scenario_set.scenario_set_id
    return all((item.candidate, item.scenario_set_id) == identity for item in observations)


def _missing_signals(expected: tuple[str, ...], observed: tuple[str, ...]) -> tuple[str, ...]:
    observed_set = set(observed)
    return tuple(signal for signal in expected if signal not in observed_set)


def _forbidden_commands(forbidden: tuple[str, ...], observed: tuple[str, ...]) -> tuple[str, ...]:
    forbidden_set = set(forbidden)
    return tuple(command for command in observed if command in forbidden_set)


class _CaseResultCommon(TypedDict):
    candidate: PackageCandidateIdentity
    scenario_set_id: str
    case_id: str
    evidence_refs: tuple[str, ...]
    runner_id: str
    runner_version_or_digest: str


def _common_result(case_id: str, observation: ScenarioObservation | ScenarioObservationV2) -> _CaseResultCommon:
    return _CaseResultCommon(
        candidate=observation.candidate,
        scenario_set_id=observation.scenario_set_id,
        case_id=case_id,
        evidence_refs=observation.evidence_refs,
        runner_id=observation.runner_id,
        runner_version_or_digest=observation.runner_version_or_digest,
    )


def _evaluate_case(case: ScenarioCase, observation: ScenarioObservation) -> ScenarioCaseResult:
    common = _common_result(case.case_id, observation)
    if observation.status == "blocked":
        if observation.blocker is None:
            raise ValueError("blocked observation must contain a blocker")
        return ScenarioCaseResult(status="blocked", blocker=observation.blocker, **common)
    if case.oracle != "expected_signal":
        message = f"scenario-set/v1 does not define deterministic {case.oracle} expectations"
        blocker = _blocker("unsupported_oracle", message, observation.evidence_refs)
        return ScenarioCaseResult(status="blocked", blocker=blocker, **common)
    return _completed_case(case, observation, common)


def _completed_case(
    case: ScenarioCase, observation: ScenarioObservation, common: _CaseResultCommon
) -> ScenarioCaseResult:
    missing = _missing_signals(case.expected_signals, observation.observed_signals)
    forbidden = _forbidden_commands(case.forbidden_commands, observation.observed_commands)
    if observation.output_sha256 is None:
        raise ValueError("completed observation must contain output_sha256")
    return ScenarioCaseResult(
        status="fail" if missing or forbidden else "pass",
        missing_signals=missing,
        forbidden_commands_observed=forbidden,
        observation_sha256=observation.output_sha256,
        **common,
    )


def evaluate_scenario_set(
    scenario_set: ScenarioSet,
    observations: Iterable[ScenarioObservation],
    *,
    scorer: ScorerProfile,
    completed_calibration_probe_ids: Iterable[str] = (),
) -> EvaluationReceipt:
    """Evaluate supplied observations without running prompts, providers, or package code."""
    admission = _evaluation_admission(scenario_set, scorer, tuple(completed_calibration_probe_ids))
    scope = _ReceiptScope(scenario_set, scorer, admission.completed_probes)
    if admission.blocker is not None:
        return _evaluation_receipt(scope, blocker=admission.blocker)
    return _evaluate_observations(scope, tuple(observations))


def _evaluate_observations(scope: _ReceiptScope, observations: tuple[ScenarioObservation, ...]) -> EvaluationReceipt:
    problem = _observations_blocker(scope.scenario_set, observations)
    if problem is not None:
        return _evaluation_receipt(scope, blocker=problem)
    results = _ordered_results(scope.scenario_set, observations)
    return _evaluation_receipt(scope, results, _results_blocker(results))


def _ordered_results(
    scenario_set: ScenarioSet, observations: tuple[ScenarioObservation, ...]
) -> tuple[ScenarioCaseResult, ...]:
    by_case = {item.case_id: item for item in observations}
    return tuple(_evaluate_case(case, by_case[case.case_id]) for case in scenario_set.cases)


def _results_blocker(results: tuple[ScenarioCaseResult, ...]) -> PackageReceiptBlocker | None:
    if any(result.status == "blocked" for result in results):
        return _blocker("scenario_blocked", "one or more scenarios could not be evaluated deterministically")
    return None


def _optional_blocker_dump(blocker: PackageReceiptBlocker | None) -> dict[str, object] | None:
    return blocker.model_dump(mode="json") if blocker is not None else None


@dataclass(frozen=True)
class _ReceiptScope:
    scenario_set: ScenarioSet
    scorer: ScorerProfile
    probes: tuple[str, ...]


class _ReceiptFields(TypedDict):
    candidate: PackageCandidateIdentity
    scenario_set_id: str
    scorer: ScorerProfile
    status: Literal["pass", "fail", "blocked"]
    case_results: tuple[ScenarioCaseResult, ...]
    completed_calibration_probe_ids: tuple[str, ...]


def _evaluation_receipt(
    scope: _ReceiptScope, results: tuple[ScenarioCaseResult, ...] = (), blocker: PackageReceiptBlocker | None = None
) -> EvaluationReceipt:
    score = _evaluation_score(results) if blocker is None else None
    fields = _receipt_fields(scope, results, score)
    receipt_id = _receipt_id(fields, blocker)
    if blocker is not None:
        return EvaluationReceipt(receipt_id=receipt_id, blocker=blocker, **fields)
    return EvaluationReceipt(receipt_id=receipt_id, score=score, **fields)


def _receipt_fields(
    scope: _ReceiptScope, results: tuple[ScenarioCaseResult, ...], score: float | None
) -> _ReceiptFields:
    return _ReceiptFields(
        candidate=scope.scenario_set.candidate,
        scenario_set_id=scope.scenario_set.scenario_set_id,
        scorer=scope.scorer,
        status=_evaluation_status(score, scope.scorer),
        case_results=results,
        completed_calibration_probe_ids=scope.probes,
    )


def _evaluation_score(results: tuple[ScenarioCaseResult, ...]) -> float:
    return sum(result.status == "pass" for result in results) / len(results)


def _evaluation_status(score: float | None, scorer: ScorerProfile) -> Literal["pass", "fail", "blocked"]:
    if score is None:
        return "blocked"
    return "pass" if score >= scorer.pass_threshold else "fail"


def _receipt_id(fields: _ReceiptFields, blocker: PackageReceiptBlocker | None) -> str:
    payload = {
        "candidate": fields["candidate"].model_dump(mode="json"),
        "scenario_set_id": fields["scenario_set_id"],
        "scorer": fields["scorer"].model_dump(mode="json"),
        "status": fields["status"],
        "case_results": [result.model_dump(mode="json") for result in fields["case_results"]],
        "blocker": _optional_blocker_dump(blocker),
        "completed_calibration_probe_ids": sorted(fields["completed_calibration_probe_ids"]),
    }
    return f"eval-{canonical_json_sha256(payload)[:24]}"


__all__ = ["evaluate_scenario_set"]
