"""Deterministic evaluation for additive v2 provider-bound contracts."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, TypedDict

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.evaluation.deterministic import (
    _blocker,
    _CaseResultCommon,
    _common_result,
    _evaluation_admission,
    _evaluation_status,
    _forbidden_commands,
    _missing_signals,
    _observations_blocker,
    _optional_blocker_dump,
)
from skills_sdk.models.evaluation import ScorerProfile
from skills_sdk.models.evaluation_v2 import (
    EvaluationReceiptV2,
    ScenarioCaseResultV2,
    ScenarioCaseV2,
    ScenarioObservationV2,
    ScenarioSetV2,
)
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.provider import ProviderIdentityV2


def _evaluate_case(case: ScenarioCaseV2, observation: ScenarioObservationV2) -> ScenarioCaseResultV2:
    common = _common_result(case.case_id, observation)
    if observation.status == "blocked":
        return ScenarioCaseResultV2(
            status="blocked", provider=observation.provider, blocker=observation.blocker, **common
        )
    blocker = _unsupported_oracle(case, observation.evidence_refs)
    if blocker is not None:
        return ScenarioCaseResultV2(status="blocked", provider=observation.provider, blocker=blocker, **common)
    return _completed_case(case, observation, common)


def _unsupported_oracle(case: ScenarioCaseV2, evidence: tuple[str, ...]) -> PackageReceiptBlocker | None:
    if case.oracle == "structured":
        message = "scenario-set/v2 does not define deterministic structured expectations"
        return _blocker("unsupported_oracle", message, evidence)
    if case.oracle == "exact_match" and case.expected_output_sha256 is None:
        return _blocker(
            "exact_match_digest_required", "exact_match evaluation requires expected_output_sha256", evidence
        )
    return None


class _CaseOutcome(TypedDict):
    status: Literal["pass", "fail"]
    missing_signals: tuple[str, ...]
    forbidden_commands_observed: tuple[str, ...]
    output_digest_mismatch: bool


def _case_outcome(case: ScenarioCaseV2, observation: ScenarioObservationV2) -> _CaseOutcome:
    missing = _expected_signal_failures(case, observation)
    forbidden = _forbidden_commands(case.forbidden_commands, observation.observed_commands)
    mismatch = case.oracle == "exact_match" and observation.output_sha256 != case.expected_output_sha256
    return _CaseOutcome(
        status=_case_status(missing, forbidden, mismatch),
        missing_signals=missing,
        forbidden_commands_observed=forbidden,
        output_digest_mismatch=mismatch,
    )


def _expected_signal_failures(case: ScenarioCaseV2, observation: ScenarioObservationV2) -> tuple[str, ...]:
    if case.oracle == "expected_signal":
        return _missing_signals(case.expected_signals, observation.observed_signals)
    return ()


def _case_status(missing: tuple[str, ...], forbidden: tuple[str, ...], mismatch: bool) -> Literal["pass", "fail"]:
    return "fail" if missing or forbidden or mismatch else "pass"


def _completed_case(
    case: ScenarioCaseV2, observation: ScenarioObservationV2, common: _CaseResultCommon
) -> ScenarioCaseResultV2:
    if observation.output_sha256 is None:
        raise ValueError("completed observation must contain output_sha256")
    return ScenarioCaseResultV2(
        provider=observation.provider,
        observation_sha256=observation.output_sha256,
        expected_output_sha256=case.expected_output_sha256,
        **_case_outcome(case, observation),
        **common,
    )


@dataclass(frozen=True)
class _ReceiptScope:
    scenario_set: ScenarioSetV2
    scorer: ScorerProfile
    probes: tuple[str, ...]


def evaluate_scenario_set_v2(
    scenario_set: ScenarioSetV2,
    observations: Iterable[ScenarioObservationV2],
    *,
    scorer: ScorerProfile,
    completed_calibration_probe_ids: Iterable[str] = (),
) -> EvaluationReceiptV2:
    """Evaluate v2 observations without running providers, prompts, or package code."""
    admission = _evaluation_admission(scenario_set, scorer, tuple(completed_calibration_probe_ids))
    scope = _ReceiptScope(scenario_set, scorer, admission.completed_probes)
    if admission.blocker is not None:
        return _evaluation_receipt(scope, _RunOutcome(blocker=admission.blocker))
    return _evaluate_observations(scope, tuple(observations))


def _evaluate_observations(scope: _ReceiptScope, items: tuple[ScenarioObservationV2, ...]) -> EvaluationReceiptV2:
    problem = _observations_blocker(scope.scenario_set, items)
    if problem is not None:
        return _evaluation_receipt(scope, _RunOutcome(blocker=problem))
    if len({item.provider.model_dump_json() for item in items}) != 1:
        blocker = _blocker("provider_identity_mismatch", "observations must bind exactly one provider")
        return _evaluation_receipt(scope, _RunOutcome(blocker=blocker))
    results = _ordered_results(scope.scenario_set, items)
    return _evaluation_receipt(scope, _RunOutcome(items[0].provider, results, _results_blocker(results)))


def _ordered_results(
    scenario_set: ScenarioSetV2, observations: tuple[ScenarioObservationV2, ...]
) -> tuple[ScenarioCaseResultV2, ...]:
    by_case = {item.case_id: item for item in observations}
    return tuple(_evaluate_case(case, by_case[case.case_id]) for case in scenario_set.cases)


def _results_blocker(results: tuple[ScenarioCaseResultV2, ...]) -> PackageReceiptBlocker | None:
    if any(result.status == "blocked" for result in results):
        return _blocker("scenario_blocked", "one or more scenarios could not be evaluated deterministically")
    return None


@dataclass(frozen=True)
class _RunOutcome:
    provider: ProviderIdentityV2 | None = None
    results: tuple[ScenarioCaseResultV2, ...] = ()
    blocker: PackageReceiptBlocker | None = None

    @property
    def score(self) -> float | None:
        if self.blocker is not None:
            return None
        return sum(result.status == "pass" for result in self.results) / len(self.results)


class _ReceiptFields(TypedDict):
    candidate: PackageCandidateIdentity
    scenario_set_id: str
    provider: ProviderIdentityV2 | None
    scorer: ScorerProfile
    status: Literal["pass", "fail", "blocked"]
    case_results: tuple[ScenarioCaseResultV2, ...]
    completed_calibration_probe_ids: tuple[str, ...]


def _evaluation_receipt(scope: _ReceiptScope, outcome: _RunOutcome) -> EvaluationReceiptV2:
    score = outcome.score
    fields = _receipt_fields(scope, outcome, score)
    receipt_id = _receipt_id(fields, outcome.blocker)
    if outcome.blocker is not None:
        return EvaluationReceiptV2(receipt_id=receipt_id, blocker=outcome.blocker, **fields)
    return EvaluationReceiptV2(receipt_id=receipt_id, score=score, **fields)


def _receipt_fields(scope: _ReceiptScope, outcome: _RunOutcome, score: float | None) -> _ReceiptFields:
    return _ReceiptFields(
        candidate=scope.scenario_set.candidate,
        scenario_set_id=scope.scenario_set.scenario_set_id,
        provider=outcome.provider,
        scorer=scope.scorer,
        status=_evaluation_status(score, scope.scorer),
        case_results=outcome.results,
        completed_calibration_probe_ids=scope.probes,
    )


def _provider_dump(provider: ProviderIdentityV2 | None) -> dict[str, object] | None:
    return provider.model_dump(mode="json") if provider is not None else None


def _receipt_id(fields: _ReceiptFields, blocker: PackageReceiptBlocker | None) -> str:
    payload = {
        "schema_version": "evaluation-receipt/v2",
        "candidate": fields["candidate"].model_dump(mode="json"),
        "scenario_set_id": fields["scenario_set_id"],
        "provider": _provider_dump(fields["provider"]),
        "scorer": fields["scorer"].model_dump(mode="json"),
        "status": fields["status"],
        "case_results": [result.model_dump(mode="json") for result in fields["case_results"]],
        "blocker": _optional_blocker_dump(blocker),
        "completed_calibration_probe_ids": list(fields["completed_calibration_probe_ids"]),
    }
    return f"eval-v2-{canonical_json_sha256(payload)[:24]}"


__all__ = ["evaluate_scenario_set_v2"]
