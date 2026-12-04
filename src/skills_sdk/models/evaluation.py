"""Portable scenario-set and scorer-profile contracts."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import Field, field_validator, model_validator

from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker, ReceiptId

if TYPE_CHECKING:
    from skills_sdk.models.evaluation_v2 import ScenarioCaseResultV2, ScenarioCaseV2


def _require_scenario_cases(release: bool, cases: tuple[ScenarioCase | ScenarioCaseV2, ...]) -> None:
    ids = [case.case_id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("scenario case ids must be unique")
    if release and not _has_regression_case(cases):
        raise ValueError("release scenario sets require a regression case")


def _has_regression_case(cases: tuple[ScenarioCase | ScenarioCaseV2, ...]) -> bool:
    return any(case.category == "regression" for case in cases)


class ScenarioCase(_ContractModel):
    """One candidate-bound behavioral scenario."""

    case_id: NonEmptyText
    category: Literal["happy", "pressure", "boundary", "regression"]
    prompt: NonEmptyText
    expected_signals: tuple[NonEmptyText, ...] = Field(min_length=1)
    forbidden_commands: tuple[NonEmptyText, ...] = ()
    oracle: Literal["exact_match", "expected_signal", "structured"]


class ScenarioSet(_ContractModel):
    """Immutable scenario universe selected for one package candidate."""

    schema_version: Literal["scenario-set/v1"] = "scenario-set/v1"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    release: bool
    cases: tuple[ScenarioCase, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def case_ids_are_unique(self) -> ScenarioSet:
        _require_scenario_cases(self.release, self.cases)
        return self


class ScorerProfile(_ContractModel):
    """Versioned scorer identity and calibration requirements."""

    schema_version: Literal["scorer-profile/v1"] = "scorer-profile/v1"
    candidate: PackageCandidateIdentity
    scorer_id: NonEmptyText
    scorer_type: Literal["deterministic", "llm_judge", "hybrid", "external"]
    version_or_digest: NonEmptyText
    pass_threshold: float = Field(ge=0, le=1)
    deterministic_checks_first: bool
    calibration_required: bool
    calibration_probe_ids: tuple[NonEmptyText, ...] = ()

    @model_validator(mode="after")
    def calibration_matches_policy(self) -> ScorerProfile:
        if self.calibration_required and not self.calibration_probe_ids:
            raise ValueError("calibration_required scorers must declare calibration probes")
        if self.scorer_type in {"llm_judge", "external"}:
            self._require_judge_policy()
        if len(self.calibration_probe_ids) != len(set(self.calibration_probe_ids)):
            raise ValueError("calibration probe ids must be unique")
        return self

    def _require_judge_policy(self) -> None:
        if not self.calibration_required:
            raise ValueError("judge and external scorers must require calibration")
        if not self.deterministic_checks_first:
            raise ValueError("judge and external scorers must run deterministic checks first")


class ScenarioObservation(_ContractModel):
    """Redacted, candidate-bound output from an external scenario runner."""

    schema_version: Literal["scenario-observation/v1"] = "scenario-observation/v1"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    case_id: NonEmptyText
    status: Literal["completed", "blocked"]
    observed_signals: tuple[NonEmptyText, ...] = ()
    observed_commands: tuple[NonEmptyText, ...] = ()
    evidence_refs: tuple[PortablePath, ...] = ()
    output_sha256: Sha256 | None = None
    runner_id: NonEmptyText
    runner_version_or_digest: NonEmptyText
    blocker: PackageReceiptBlocker | None = None
    mutation_performed: Literal[False] = False

    @field_validator("evidence_refs")
    @classmethod
    def evidence_refs_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("scenario observation evidence refs must be unique")
        for value in values:
            require_portable_relative_path(value)
        return values

    @model_validator(mode="after")
    def status_matches_observation(self) -> ScenarioObservation:
        if self.status == "completed":
            if self.blocker is not None:
                raise ValueError("completed scenario observation cannot contain a blocker")
            if self.output_sha256 is None:
                raise ValueError("completed scenario observation requires output_sha256")
        else:
            _require_blocked_observation(
                self.blocker, self.output_sha256, self.observed_signals, self.observed_commands
            )
        return self


def _require_blocked_observation(
    blocker: PackageReceiptBlocker | None, digest: str | None, signals: tuple[str, ...], commands: tuple[str, ...]
) -> None:
    if blocker is None:
        raise ValueError("blocked scenario observation requires a blocker")
    if digest is not None or signals or commands:
        raise ValueError("blocked scenario observation cannot claim completed output")


class ScenarioCaseResult(_ContractModel):
    """One deterministic decision over a scenario observation."""

    schema_version: Literal["scenario-case-result/v1"] = "scenario-case-result/v1"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    case_id: NonEmptyText
    status: Literal["pass", "fail", "blocked"]
    missing_signals: tuple[NonEmptyText, ...] = ()
    forbidden_commands_observed: tuple[NonEmptyText, ...] = ()
    evidence_refs: tuple[PortablePath, ...] = ()
    observation_sha256: Sha256 | None = None
    runner_id: NonEmptyText
    runner_version_or_digest: NonEmptyText
    blocker: PackageReceiptBlocker | None = None
    mutation_performed: Literal[False] = False

    @field_validator("evidence_refs")
    @classmethod
    def result_refs_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(values) != len(set(values)):
            raise ValueError("scenario result evidence refs must be unique")
        for value in values:
            require_portable_relative_path(value)
        return values

    @model_validator(mode="after")
    def status_matches_findings(self) -> ScenarioCaseResult:
        failure = bool(self.missing_signals or self.forbidden_commands_observed)
        if self.status == "blocked":
            self._require_blocked_case(failure)
        else:
            _require_completed_case(self.status, failure, self.blocker, self.observation_sha256)
        return self

    def _require_blocked_case(self, failure: bool) -> None:
        if self.blocker is None:
            raise ValueError("blocked scenario result requires a blocker")
        if failure:
            raise ValueError("blocked scenario result cannot contain deterministic failure evidence")
        if self.observation_sha256 is not None:
            raise ValueError("blocked scenario result cannot claim an observation digest")


def _require_completed_case(
    status: Literal["pass", "fail"], failure: bool, blocker: PackageReceiptBlocker | None, digest: str | None
) -> None:
    if (status == "pass") != (not failure) or blocker is not None:
        if status == "pass":
            raise ValueError("passing scenario result cannot contain failures or a blocker")
        raise ValueError("failed scenario result requires deterministic failure evidence")
    if digest is None:
        raise ValueError("completed scenario result requires observation_sha256")


class EvaluationReceipt(_ContractModel):
    """Deterministic, candidate-bound local evaluation result."""

    schema_version: Literal["evaluation-receipt/v1"] = "evaluation-receipt/v1"
    receipt_id: ReceiptId
    candidate: PackageCandidateIdentity
    lane: Literal["evaluation"] = "evaluation"
    scenario_set_id: NonEmptyText
    scorer: ScorerProfile
    status: Literal["pass", "fail", "blocked"]
    score: float | None = Field(default=None, ge=0, le=1)
    case_results: tuple[ScenarioCaseResult, ...] = ()
    completed_calibration_probe_ids: tuple[NonEmptyText, ...] = ()
    blocker: PackageReceiptBlocker | None = None
    mutation_performed: Literal[False] = False

    @model_validator(mode="after")
    def receipt_is_candidate_bound(self) -> EvaluationReceipt:
        _require_scorer_binding(self.scorer, self.candidate, self.status, self.blocker)
        _require_result_bindings(self.case_results, self.candidate, self.scenario_set_id)
        self._require_probes()
        has_blocked = _has_blocked_results(self.case_results)
        if self.status == "blocked":
            _require_blocked_receipt(self.score, self.blocker, has_blocked)
        else:
            self._require_completed_receipt(has_blocked)
        return self

    def _require_probes(self) -> None:
        probes = self.completed_calibration_probe_ids
        supplied = set(probes)
        if len(probes) != len(supplied):
            raise ValueError("completed calibration probe ids must be unique")
        if supplied - set(self.scorer.calibration_probe_ids):
            raise ValueError("completed calibration probes must be declared by the scorer profile")
        _require_probe_order(self.scorer, probes)
        if self.status != "blocked":
            _require_complete_calibration(self.scorer, probes)

    def _require_completed_receipt(self, has_blocked: bool) -> None:
        if self.blocker is not None or has_blocked:
            raise ValueError("completed evaluation receipt cannot contain blockers")
        score = self._require_declared_score()
        _require_receipt_score(self.case_results, self.scorer, score, self.status)

    def _require_declared_score(self) -> float:
        if self.score is None or not self.case_results:
            raise ValueError("completed evaluation receipt requires score and case results")
        if self.scorer.scorer_type != "deterministic":
            raise ValueError("completed evaluation receipt requires a deterministic scorer")
        return self.score


type _CaseResults = tuple[ScenarioCaseResult | ScenarioCaseResultV2, ...]


def _require_scorer_binding(
    scorer: ScorerProfile, candidate: PackageCandidateIdentity, status: str, blocker: PackageReceiptBlocker | None
) -> None:
    mismatch_blocked = status == "blocked" and blocker is not None and blocker.code == "scorer_candidate_mismatch"
    if scorer.candidate != candidate and not mismatch_blocked:
        raise ValueError("evaluation receipt scorer must bind the same candidate")


def _require_result_bindings(results: _CaseResults, candidate: PackageCandidateIdentity, scenario_set_id: str) -> None:
    ids = tuple(item.case_id for item in results)
    if len(ids) != len(set(ids)):
        raise ValueError("evaluation receipt case ids must be unique")
    if not _results_match_identity(results, candidate, scenario_set_id):
        raise ValueError("evaluation receipt results must bind the same candidate and scenario set")


def _results_match_identity(results: _CaseResults, candidate: PackageCandidateIdentity, scenario_set_id: str) -> bool:
    return all((item.candidate, item.scenario_set_id) == (candidate, scenario_set_id) for item in results)


def _require_probe_order(scorer: ScorerProfile, probes: tuple[str, ...]) -> None:
    supplied = set(probes)
    canonical = tuple(probe for probe in scorer.calibration_probe_ids if probe in supplied)
    if probes != canonical:
        raise ValueError("completed calibration probes must follow scorer profile order")


def _require_complete_calibration(scorer: ScorerProfile, probes: tuple[str, ...]) -> None:
    if scorer.calibration_required and set(probes) != set(scorer.calibration_probe_ids):
        raise ValueError("completed calibration probes must match the scorer profile")


def _has_blocked_results(results: _CaseResults) -> bool:
    return any(result.status == "blocked" for result in results)


def _require_blocked_receipt(score: float | None, blocker: PackageReceiptBlocker | None, has_blocked: bool) -> None:
    if blocker is None and not has_blocked:
        raise ValueError("blocked evaluation receipt requires a blocker")
    if score is not None:
        raise ValueError("blocked evaluation receipt cannot claim a score")


def _require_receipt_score(results: _CaseResults, scorer: ScorerProfile, score: float, status: str) -> None:
    expected_score = sum(result.status == "pass" for result in results) / len(results)
    if score != expected_score:
        raise ValueError("evaluation receipt score must match the case-result pass ratio")
    expected_status = "pass" if score >= scorer.pass_threshold else "fail"
    if status != expected_status:
        raise ValueError("evaluation receipt status must match the scorer threshold")


__all__ = [
    "EvaluationReceipt",
    "ScenarioCase",
    "ScenarioCaseResult",
    "ScenarioObservation",
    "ScenarioSet",
    "ScorerProfile",
]
