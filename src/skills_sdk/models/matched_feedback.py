"""Owned regression feedback closed only by candidate-bound rerun evidence."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field, field_validator, model_validator

from skills_sdk.models.inventory import NonEmptyText, PortablePath
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, _MatchedPublicModel
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.matched_handoff import MatchedCloudExecutionReceipt, MatchedCloudHandoff
from skills_sdk.models.matched_ingress import _MatchedContractModel
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.safety import PackageSafetyBlocker


class MatchedRegressionAssignment(_MatchedPublicModel):
    """Public owner of one observed failed case, without private contact data."""

    case_id: NonEmptyText
    owner: NonEmptyText


def _failed_case_ids(execution: MatchedExecutionReceipt) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            pair.case_id
            for pair in execution.pairs
            if pair.candidate_evaluation.status != "pass" or execution._pair_regression_required(pair)
        )
    )


def _require_regression_controls(initial: MatchedExecutionReceipt, plan: MatchedComparisonPlan) -> None:
    if initial.status != "completed" or initial.plan is None or not initial.requires_regression:
        raise ValueError("regression feedback requires a completed failing matched execution")
    if not _regression_controls_match(initial.plan, plan):
        raise ValueError("regression rerun must preserve baseline calibration, cases, assertions and model controls")


def _regression_controls_match(old: MatchedComparisonPlan, plan: MatchedComparisonPlan) -> bool:
    return (
        _stable_experiment(old) == _stable_experiment(plan)
        and _regression_coverage_matches(old, plan)
        and _regression_drivers_match(old, plan)
        and _case_bindings(old) == _case_bindings(plan)
        and _rerun_lane_controls(old) == _rerun_lane_controls(plan)
    )


def _stable_experiment(plan: MatchedComparisonPlan) -> tuple[object, ...]:
    return (
        plan.plugin_scope.baseline,
        plan.candidate.package_id,
        plan.baseline_scenarios,
        tuple(item.cases for item in plan.candidate_scenarios),
        plan.rubric,
        plan.selection_policy,
        tuple(item.semantic_signal_ids for item in plan.case_bindings),
    )


def _regression_coverage_matches(old: MatchedComparisonPlan, plan: MatchedComparisonPlan) -> bool:
    original, updated = old.plugin_scope, plan.plugin_scope
    if original.baseline_coverage != updated.baseline_coverage:
        return False
    return original.candidate_coverage.model_dump(exclude={"candidate"}) == updated.candidate_coverage.model_dump(
        exclude={"candidate"}
    )


def _regression_drivers_match(old: MatchedComparisonPlan, plan: MatchedComparisonPlan) -> bool:
    excluded = {"candidate_scorer": {"candidate"}}
    return all(
        left.model_dump(exclude=excluded) == right.model_dump(exclude=excluded)
        for left, right in zip(old.plugin_scope.cases, plan.plugin_scope.cases, strict=True)
    )


def _case_bindings(plan: MatchedComparisonPlan) -> tuple[object, ...]:
    return tuple(
        (item.case_id, item.baseline_input_sha256, item.assertion_contract_sha256, item.check_contract_sha256)
        for item in plan.case_bindings
    )


def _rerun_lane_controls(plan: MatchedComparisonPlan) -> list[object]:
    return [item.model_dump(exclude={"candidate_calibration_sha256"}) for item in plan.lanes]


def _regression_fixture_paths(plan: MatchedComparisonPlan) -> tuple[str, ...]:
    return tuple(sorted({f"{item.driver_skill_path}/references/evals.yaml" for item in plan.plugin_scope.cases}))


def _regression_closed(
    rerun: MatchedExecutionReceipt, before: PluginPackageValidation, after: PluginPackageValidation
) -> bool:
    return rerun.status == "completed" and not rerun.requires_regression and after.status == "pass" and before == after


class MatchedRegressionReceipt(_MatchedContractModel):
    """Actual rerun and fixture captures, not a self-attested fixed flag."""

    schema_version: Literal["matched-regression/v1"] = "matched-regression/v1"
    initial: MatchedExecutionReceipt | None = None
    assignments: tuple[MatchedRegressionAssignment, ...] = Field(default=(), max_length=10)
    rerun: MatchedExecutionReceipt | None = None
    fixture_before: PluginPackageValidation | None = None
    fixture_after: PluginPackageValidation | None = None
    fixture_paths: tuple[PortablePath, ...] = Field(default=(), max_length=9)
    status: Literal["closed", "open", "blocked"]
    blocker: PackageSafetyBlocker | None = None
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 6500000

    @field_validator("promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        if value is not False:
            raise ValueError("regression feedback cannot authorise promotion")
        return value

    @model_validator(mode="after")
    def closure_requires_bound_rerun(self) -> MatchedRegressionReceipt:
        if self.status == "blocked":
            self._require_blocked_feedback()
        else:
            self._require_observed_feedback()
        return self

    def _require_blocked_feedback(self) -> None:
        if self._retains_observations() or self.blocker is None or self.blocker.code != "invalid_matched_feedback":
            raise ValueError("input-blocked feedback cannot claim observed rerun or fixture capture")

    def _retains_observations(self) -> bool:
        retained = self.initial, self.rerun, self.fixture_before, self.fixture_after
        return any(value is not None for value in retained) or bool(self.assignments or self.fixture_paths)

    def _require_observed_feedback(self) -> None:
        if self.initial is None or self.rerun is None or self.rerun.plan is None:
            raise ValueError("feedback requires initial failure and a bound rerun")
        _require_regression_controls(self.initial, self.rerun.plan)
        self._require_rerun_assignments(self.initial, self.rerun)
        self._require_matching_closure(self.rerun, self.rerun.plan)

    def _require_rerun_assignments(self, initial: MatchedExecutionReceipt, rerun: MatchedExecutionReceipt) -> None:
        owners = tuple(item.case_id for item in self.assignments)
        if rerun.lane != initial.lane or owners != _failed_case_ids(initial):
            raise ValueError("feedback must assign every failed case once and preserve its model lane")

    def _require_matching_closure(self, rerun: MatchedExecutionReceipt, plan: MatchedComparisonPlan) -> None:
        before, after = self.fixture_before, self.fixture_after
        if before is None or after is None:
            raise ValueError("feedback requires actual before and after fixture captures")
        self._require_matching_fixture(plan, before)
        closed = _regression_closed(rerun, before, after)
        if (self.status == "closed") != closed or self.blocker is not None:
            raise ValueError("feedback closure must equal complete passing rerun and unchanged fixture evidence")

    def _require_matching_fixture(self, plan: MatchedComparisonPlan, before: PluginPackageValidation) -> None:
        expected = _regression_fixture_paths(plan)
        if before.status != "pass" or before != plan.plugin_scope.candidate:
            raise ValueError("regression fixture must bind the rerun candidate")
        if self.fixture_paths != expected or not _captured_fixture_paths(before, expected):
            raise ValueError("regression fixture must bind the rerun candidate")


def _captured_fixture_paths(before: PluginPackageValidation, paths: tuple[str, ...]) -> bool:
    return set(paths) <= {item.path for item in before.files}


class MatchedCloudRegressionReceipt(_MatchedContractModel):
    """Cloud recovery retains its original execution and local selection lineage."""

    schema_version: Literal["matched-cloud-regression/v1"] = "matched-cloud-regression/v1"
    initial: MatchedCloudExecutionReceipt | None = None
    handoff: MatchedCloudHandoff | None = None
    feedback: MatchedRegressionReceipt
    status: Literal["closed", "open", "blocked"]
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 16000000

    @field_validator("promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        return MatchedRegressionReceipt.false_only(value)

    @model_validator(mode="after")
    def recovery_retains_local_lineage(self) -> MatchedCloudRegressionReceipt:
        if self.status != self.feedback.status:
            raise ValueError("cloud recovery status must match its observed feedback")
        if self.status == "blocked":
            self._require_no_lineage()
        elif not self._retains_selected_lineage():
            raise ValueError("cloud recovery must preserve its initial failure and local candidate selection")
        return self

    def _require_no_lineage(self) -> None:
        if self.initial is not None or self.handoff is not None:
            raise ValueError("input-blocked cloud recovery cannot claim selected lineage")

    def _retains_selected_lineage(self) -> bool:
        initial, handoff = self.initial, self.handoff
        if initial is None or initial.status != "completed" or initial.handoff is None or handoff is None:
            return False
        return self._matches_recovery(initial, initial.handoff, handoff)

    def _matches_recovery(
        self, initial: MatchedCloudExecutionReceipt, original: MatchedCloudHandoff, handoff: MatchedCloudHandoff
    ) -> bool:
        if handoff.status != "ready" or handoff.local != original.local or self.feedback.initial != initial.execution:
            return False
        rerun = self.feedback.rerun
        return rerun is not None and rerun.plan == handoff.cloud_plan
