"""Explicit callback budgets and descriptive, non-statistical matched summaries."""

from __future__ import annotations

import math
import re
from decimal import Decimal
from typing import ClassVar, Literal, Self

from pydantic import Field, ValidationInfo, field_validator, model_validator

from skills_sdk.models.matched_ingress import _MatchedContractModel


class MatchedRunBudget(_MatchedContractModel):
    """Limits for callback admission, not verified expenditure or hard cancellation."""

    maximum_provider_invocations: int = Field(strict=True, ge=1, le=128)
    maximum_judge_invocations: int = Field(strict=True, ge=1, le=128)
    maximum_elapsed_seconds: float = Field(strict=True, gt=0, allow_inf_nan=False)
    maximum_reported_cost: str | None = Field(default=None, max_length=128)
    currency: str | None = None

    @field_validator("maximum_reported_cost", mode="before")
    @classmethod
    def decimal_cost(cls, value: object) -> object:
        """Keep the requested amount exact without inventing a billing observation."""
        if value is not None and (
            type(value) is not str or re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value) is None
        ):
            raise ValueError("reported-cost limit requires a canonical nonnegative decimal string")
        return value

    @field_validator("currency", mode="before")
    @classmethod
    def currency_code(cls, value: object) -> object:
        """Reject padding and coercion before inherited string normalization."""
        if value is not None and (type(value) is not str or re.fullmatch(r"[A-Z]{3}", value) is None):
            raise ValueError("reported-cost currency requires three uppercase ASCII letters")
        return value

    @model_validator(mode="after")
    def cost_fields_agree(self) -> Self:
        """A requested reported-cost limit names exactly one currency."""
        if (self.maximum_reported_cost is None) != (self.currency is None):
            raise ValueError("reported-cost limit and currency must be supplied together")
        return self


class MatchedSelectionPolicy(_MatchedContractModel):
    """Explicit minimum coverage and descriptive stability policy, not significance."""

    minimum_trials_per_case: int = Field(strict=True, ge=2, le=64)
    minimum_qualifying_case_count: int = Field(strict=True, ge=1, le=10)
    maximum_trial_delta_range: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)


def _mean(values: tuple[float, ...]) -> float:
    """Compute an equal-weight decimal mean without binary threshold drift."""
    return float(sum((Decimal(str(value)) for value in values), Decimal(0)) / len(values))


class MatchedCaseSummary(_MatchedContractModel):
    """Retain paired deltas and confidence eligibility for one managed case."""

    case_id: str = Field(min_length=1, max_length=128)
    deltas: tuple[float, ...] = Field(min_length=1, max_length=64)
    qualifying_confidence: tuple[bool, ...] = Field(min_length=1, max_length=64)
    mean_delta: float = Field(strict=True, ge=-1, le=1, allow_inf_nan=False)
    delta_range: float = Field(strict=True, ge=0, le=2, allow_inf_nan=False)

    @field_validator("case_id", mode="before")
    @classmethod
    def exact_case_id(cls, value: object) -> object:
        """Keep the supplied case identifier exact and public."""
        if type(value) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", value) is None:
            raise ValueError("matched case identifier requires an exact public token")
        return value

    @field_validator("deltas", "qualifying_confidence", mode="before")
    @classmethod
    def exact_observations(cls, value: object, info: ValidationInfo) -> object:
        """Reject coercion before nested sequence parsing can hide malformed evidence."""
        expected = float if info.field_name == "deltas" else bool
        if not _exact_items(value, expected):
            raise ValueError("matched observations require exact numeric and boolean scalar types")
        return value

    @model_validator(mode="after")
    def observations_match(self) -> Self:
        """Recompute summaries from finite normalized paired observations."""
        if len(self.deltas) != len(self.qualifying_confidence):
            raise ValueError("every trial delta requires its confidence eligibility")
        if not _normalized_deltas(self.deltas):
            raise ValueError("trial deltas must be finite normalized differences")
        spread = _delta_range(self.deltas)
        if self.mean_delta != _mean(self.deltas) or self.delta_range != spread:
            raise ValueError("case summaries must equal their retained observations")
        return self


def _exact_items(value: object, expected: type) -> bool:
    if type(value) is not tuple and type(value) is not list:
        return False
    return all(type(item) is expected for item in value)


def _normalized_deltas(deltas: tuple[float, ...]) -> bool:
    return all(-1 <= value <= 1 for value in deltas)


def _delta_range(deltas: tuple[float, ...]) -> float:
    return float(Decimal(str(max(deltas))) - Decimal(str(min(deltas))))


_LaneDecision = Literal["candidate", "baseline", "unchanged", "inconclusive"]


def _decision(
    cases: tuple[MatchedCaseSummary, ...], policy: MatchedSelectionPolicy, threshold: float, mean: float
) -> _LaneDecision:
    """Apply coverage, confidence and range rules before directional selection."""
    if not _all_cases_qualify(cases, policy):
        return "inconclusive"
    if abs(mean) < threshold:
        return "unchanged"
    return _directional_decision(cases, policy, threshold, mean)


def _all_cases_qualify(cases: tuple[MatchedCaseSummary, ...], policy: MatchedSelectionPolicy) -> bool:
    return all(
        len(case.deltas) >= policy.minimum_trials_per_case
        and all(case.qualifying_confidence)
        and case.delta_range <= policy.maximum_trial_delta_range
        for case in cases
    )


def _directional_decision(
    cases: tuple[MatchedCaseSummary, ...], policy: MatchedSelectionPolicy, threshold: float, mean: float
) -> _LaneDecision:
    direction = 1 if mean > 0 else -1
    count = sum(direction * case.mean_delta >= threshold for case in cases)
    if count < policy.minimum_qualifying_case_count:
        return "inconclusive"
    return "candidate" if direction == 1 else "baseline"


class MatchedLaneSummary(_MatchedContractModel):
    """Recomputed ten-case outcome, without statistical or promotion authority."""

    policy: MatchedSelectionPolicy
    minimum_normalized_delta: float = Field(strict=True, gt=0, le=1, allow_inf_nan=False)
    cases: tuple[MatchedCaseSummary, ...] = Field(min_length=10, max_length=10)
    mean_delta: float = Field(strict=True, ge=-1, le=1, allow_inf_nan=False)
    decision: _LaneDecision

    _ingress_work_limit: ClassVar[int] = 16384

    @model_validator(mode="after")
    def summary_matches_cases(self) -> Self:
        """Ten unique ordered cases have equal weight and one derived decision."""
        if not _ten_unique_cases(self.cases):
            raise ValueError("matched summary requires ten unique managed case identifiers")
        expected_mean = _case_mean(self.cases)
        expected_decision = _decision(self.cases, self.policy, self.minimum_normalized_delta, expected_mean)
        if self.mean_delta != expected_mean or self.decision != expected_decision:
            raise ValueError("lane summary must equal its evidence and selection policy")
        return self


def _ten_unique_cases(cases: tuple[MatchedCaseSummary, ...]) -> bool:
    return len({case.case_id for case in cases}) == 10


def _case_mean(cases: tuple[MatchedCaseSummary, ...]) -> float:
    return _mean(tuple(case.mean_delta for case in cases))


_CaseObservation = tuple[str, tuple[float, ...], tuple[bool, ...]]


def build_matched_lane_summary(
    observations: tuple[_CaseObservation, ...],
    *,
    policy: MatchedSelectionPolicy,
    minimum_normalized_delta: float,
) -> MatchedLaneSummary:
    """Build a pure derived summary; repetitions do not create new managed cases."""
    active = MatchedSelectionPolicy.model_validate(policy)
    if type(minimum_normalized_delta) is not float or not 0 < minimum_normalized_delta <= 1:
        raise ValueError("matched threshold requires a finite positive normalized delta")
    cases = _observed_cases(observations)
    return _lane_summary(cases, active, minimum_normalized_delta)


def _observed_cases(observations: tuple[_CaseObservation, ...]) -> tuple[MatchedCaseSummary, ...]:
    if type(observations) is not tuple or len(observations) != 10:
        raise ValueError("matched summary requires exactly ten ordered case observations")
    return tuple(_summarize_case(observation) for observation in observations)


def _summarize_case(observation: _CaseObservation) -> MatchedCaseSummary:
    if type(observation) is not tuple or len(observation) != 3:
        raise ValueError("matched case observations require identifier, deltas and confidence")
    case_id, deltas, confidence = observation
    if not _valid_observed_deltas(deltas):
        raise ValueError("matched deltas require bounded exact numeric tuples")
    spread = _delta_range(deltas)
    return MatchedCaseSummary(
        case_id=case_id,
        deltas=deltas,
        qualifying_confidence=confidence,
        mean_delta=_mean(deltas),
        delta_range=spread,
    )


def _valid_observed_deltas(deltas: tuple[float, ...]) -> bool:
    return type(deltas) is tuple and 1 <= len(deltas) <= 64 and all(map(_valid_observed_delta, deltas))


def _valid_observed_delta(value: float) -> bool:
    return type(value) is float and math.isfinite(value) and -1 <= value <= 1


def _lane_summary(
    cases: tuple[MatchedCaseSummary, ...], policy: MatchedSelectionPolicy, threshold: float
) -> MatchedLaneSummary:
    mean = _case_mean(cases)
    return MatchedLaneSummary(
        policy=policy,
        minimum_normalized_delta=threshold,
        cases=cases,
        mean_delta=mean,
        decision=_decision(cases, policy, threshold, mean),
    )


__all__ = [
    "MatchedCaseSummary",
    "MatchedLaneSummary",
    "MatchedRunBudget",
    "MatchedSelectionPolicy",
    "build_matched_lane_summary",
]
