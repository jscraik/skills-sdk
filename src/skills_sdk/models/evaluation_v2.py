"""Additive v2 evaluation contracts with provider-bound digest comparison."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.evaluation import (
    ScorerProfile,
    _has_blocked_results,
    _require_blocked_observation,
    _require_blocked_receipt,
    _require_complete_calibration,
    _require_completed_case,
    _require_probe_order,
    _require_receipt_score,
    _require_result_bindings,
    _require_scenario_cases,
    _require_scorer_binding,
)
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker, ReceiptId
from skills_sdk.models.provider import ProviderIdentityV2


class ScenarioCaseV2(_ContractModel):
    """One v2 scenario; exact match compares digests only."""

    case_id: NonEmptyText
    category: Literal["happy", "pressure", "boundary", "regression"]
    prompt: NonEmptyText
    expected_signals: tuple[NonEmptyText, ...] = Field(min_length=1)
    forbidden_commands: tuple[NonEmptyText, ...] = ()
    oracle: Literal["exact_match", "expected_signal", "structured"]
    expected_output_sha256: Sha256 | None = None

    @model_validator(mode="after")
    def digest_belongs_only_to_exact_match(self) -> ScenarioCaseV2:
        if self.oracle != "exact_match" and self.expected_output_sha256 is not None:
            raise ValueError("expected_output_sha256 is valid only for exact_match scenarios")
        return self


class ScenarioSetV2(_ContractModel):
    schema_version: Literal["scenario-set/v2"] = "scenario-set/v2"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    release: bool
    cases: tuple[ScenarioCaseV2, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def case_ids_are_unique(self) -> ScenarioSetV2:
        _require_scenario_cases(self.release, self.cases)
        return self


class ScenarioObservationV2(_ContractModel):
    schema_version: Literal["scenario-observation/v2"] = "scenario-observation/v2"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    case_id: NonEmptyText
    provider: ProviderIdentityV2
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
    def status_matches_observation(self) -> ScenarioObservationV2:
        if self.status == "completed":
            if self.blocker is not None or self.output_sha256 is None:
                raise ValueError("completed scenario observation requires output and no blocker")
        else:
            _require_blocked_observation(
                self.blocker, self.output_sha256, self.observed_signals, self.observed_commands
            )
        return self


class ScenarioCaseResultV2(_ContractModel):
    schema_version: Literal["scenario-case-result/v2"] = "scenario-case-result/v2"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    case_id: NonEmptyText
    provider: ProviderIdentityV2
    status: Literal["pass", "fail", "blocked"]
    missing_signals: tuple[NonEmptyText, ...] = ()
    forbidden_commands_observed: tuple[NonEmptyText, ...] = ()
    evidence_refs: tuple[PortablePath, ...] = ()
    observation_sha256: Sha256 | None = None
    expected_output_sha256: Sha256 | None = None
    output_digest_mismatch: bool = False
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
    def status_matches_findings(self) -> ScenarioCaseResultV2:
        failure = bool(self.missing_signals or self.forbidden_commands_observed or self.output_digest_mismatch)
        if self.status == "blocked":
            self._require_blocked_case(failure)
        else:
            _require_completed_case(self.status, failure, self.blocker, self.observation_sha256)
        self._require_digest_binding()
        return self

    def _require_blocked_case(self, failure: bool) -> None:
        if self.blocker is None or failure or self.observation_sha256 is not None:
            raise ValueError("blocked scenario result requires only a blocker")

    def _require_digest_binding(self) -> None:
        if self.output_digest_mismatch and self.expected_output_sha256 is None:
            raise ValueError("output digest mismatch requires the expected digest")
        if not self._reported_digest_matches():
            raise ValueError("output digest mismatch must match the expected and observed digests")

    def _reported_digest_matches(self) -> bool:
        if self.expected_output_sha256 is None or self.observation_sha256 is None:
            return True
        mismatch = self.expected_output_sha256 != self.observation_sha256
        return self.output_digest_mismatch == mismatch


class EvaluationReceiptV2(_ContractModel):
    schema_version: Literal["evaluation-receipt/v2"] = "evaluation-receipt/v2"
    receipt_id: ReceiptId
    candidate: PackageCandidateIdentity
    lane: Literal["evaluation"] = "evaluation"
    scenario_set_id: NonEmptyText
    provider: ProviderIdentityV2 | None = None
    scorer: ScorerProfile
    status: Literal["pass", "fail", "blocked"]
    score: float | None = Field(default=None, ge=0, le=1)
    case_results: tuple[ScenarioCaseResultV2, ...] = ()
    completed_calibration_probe_ids: tuple[NonEmptyText, ...] = ()
    blocker: PackageReceiptBlocker | None = None
    mutation_performed: Literal[False] = False

    @model_validator(mode="after")
    def receipt_is_bound(self) -> EvaluationReceiptV2:
        _require_scorer_binding(self.scorer, self.candidate, self.status, self.blocker)
        _require_result_bindings(self.case_results, self.candidate, self.scenario_set_id)
        self._require_provider_binding()
        self._require_probes()
        has_blocked = _has_blocked_results(self.case_results)
        if self.status == "blocked":
            _require_blocked_receipt(self.score, self.blocker, has_blocked)
        else:
            self._require_completed_receipt(has_blocked)
        return self

    def _require_provider_binding(self) -> None:
        if self.case_results and self.provider is None:
            raise ValueError("evaluation receipt with results must bind one provider")
        if self.provider is not None and not self._results_share_provider(self.provider):
            raise ValueError("evaluation receipt results must bind the same provider")

    def _results_share_provider(self, provider: ProviderIdentityV2) -> bool:
        return all(result.provider == provider for result in self.case_results)

    def _require_probes(self) -> None:
        probes = self.completed_calibration_probe_ids
        supplied = set(probes)
        if len(probes) != len(supplied) or supplied - set(self.scorer.calibration_probe_ids):
            raise ValueError("completed calibration probes must be unique and declared")
        _require_probe_order(self.scorer, probes)

    def _require_completed_receipt(self, has_blocked: bool) -> None:
        if self.provider is None or self.blocker is not None or has_blocked:
            raise ValueError("completed evaluation receipt requires one provider and no blockers")
        score = self._require_deterministic_score()
        _require_complete_calibration(self.scorer, self.completed_calibration_probe_ids)
        _require_receipt_score(self.case_results, self.scorer, score, self.status)

    def _require_deterministic_score(self) -> float:
        if self.score is None or not self.case_results or self.scorer.scorer_type != "deterministic":
            raise ValueError("completed evaluation receipt requires deterministic results and score")
        return self.score


__all__ = ["EvaluationReceiptV2", "ScenarioCaseResultV2", "ScenarioCaseV2", "ScenarioObservationV2", "ScenarioSetV2"]
