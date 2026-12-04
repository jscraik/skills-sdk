"""Run matched cloud handoffs and candidate-bound regression recovery."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, preflight_matched_lane
from skills_sdk.evaluation.matched_execution import execute_matched_lane
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.matched_feedback import (
    MatchedCloudRegressionReceipt,
    MatchedRegressionAssignment,
    MatchedRegressionReceipt,
    _failed_case_ids,
    _regression_closed,
    _regression_fixture_paths,
    _require_regression_controls,
)
from skills_sdk.models.matched_handoff import (
    MatchedCloudExecutionReceipt,
    MatchedCloudHandoff,
    _receipt_digest,
    _require_local_handoff,
)
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.validation import validate_plugin_package


def prepare_matched_cloud_handoff(local: object, cloud_plan: object) -> MatchedCloudHandoff:
    """Revalidate complete local proof and select its candidate as cloud baseline."""
    observed, plan = None, None
    try:
        observed = MatchedExecutionReceipt.model_validate(local)
        plan = MatchedComparisonPlan.model_validate(cloud_plan)
        _require_local_handoff(observed, plan)
    except (TypeError, ValueError, ContractError):
        return _blocked_cloud_handoff(observed, plan)
    return MatchedCloudHandoff(
        local=observed, cloud_plan=plan, local_receipt_sha256=_receipt_digest(observed), status="ready"
    )


def _blocked_cloud_handoff(
    observed: MatchedExecutionReceipt | None, plan: MatchedComparisonPlan | None
) -> MatchedCloudHandoff:
    return MatchedCloudHandoff(
        local=observed,
        cloud_plan=plan,
        local_receipt_sha256=_receipt_digest(observed),
        status="blocked",
        blocker=PackageSafetyBlocker(
            code="invalid_matched_handoff",
            message="Cloud comparison requires a qualified local candidate and unchanged controlled cases.",
        ),
    )


async def execute_matched_cloud(
    handoff: object, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
) -> MatchedCloudExecutionReceipt:
    """Require a qualifying local handoff before accessing cloud adapter capabilities."""
    selection = None
    try:
        selection = MatchedCloudHandoff.model_validate(handoff)
        plan = _ready_cloud_plan(selection)
    except (TypeError, ValueError, ContractError):
        outcome = _blocked_cloud_execution()
    else:
        outcome = await execute_matched_lane(plan, "cloud", calibrations, executions)
    return _cloud_execution_receipt(selection, outcome)


def _ready_cloud_plan(handoff: MatchedCloudHandoff) -> MatchedComparisonPlan:
    if handoff.status != "ready" or handoff.cloud_plan is None:
        raise ValueError("cloud handoff is blocked")
    return handoff.cloud_plan


def _blocked_cloud_execution() -> MatchedExecutionReceipt:
    return MatchedExecutionReceipt(
        status="blocked",
        provider_invocation_count=0,
        judge_invocation_count=0,
        elapsed_seconds=0.0,
        blocker=PackageSafetyBlocker(
            code="invalid_matched_execution", message="Cloud execution requires a qualifying local handoff."
        ),
    )


def _cloud_execution_receipt(
    selection: MatchedCloudHandoff | None, outcome: MatchedExecutionReceipt
) -> MatchedCloudExecutionReceipt:
    return MatchedCloudExecutionReceipt(
        handoff=selection, handoff_sha256=_receipt_digest(selection), execution=outcome, status=outcome.status
    )


@dataclass(frozen=True, slots=True)
class _RegressionInputs:
    initial: MatchedExecutionReceipt
    owners: tuple[MatchedRegressionAssignment, ...]
    plan: MatchedComparisonPlan
    lane: Literal["local", "cloud"]


@dataclass(frozen=True, slots=True)
class _RegressionFixture:
    root: Path
    revision: str
    policy: PluginValidationPolicy | None

    def capture(self) -> PluginPackageValidation:
        return validate_plugin_package(self.root, source_revision=self.revision, policy=self.policy)


async def execute_matched_regression(
    initial: object,
    assignments: tuple[object, ...],
    plan: object,
    calibrations: tuple[object, object],
    executions: tuple[MatchedCaseExecution, ...],
) -> MatchedRegressionReceipt:
    """Observe all ten cases again with owned failures and current fixtures."""
    try:
        admitted = _regression_inputs(initial, assignments, plan)
        fixture, before = _capture_regression_fixture(admitted, calibrations, executions)
    except (AttributeError, TypeError, ValueError, ContractError):
        return _blocked_regression("Regression feedback requires owned failure and current controlled fixtures.")
    rerun = await execute_matched_lane(admitted.plan, admitted.lane, calibrations, executions)
    return _regression_receipt(admitted, rerun, before, fixture.capture())


def _regression_inputs(initial: object, assignments: tuple[object, ...], plan: object) -> _RegressionInputs:
    _require_assignment_shape(assignments)
    failed = MatchedExecutionReceipt.model_validate(initial)
    selected = MatchedComparisonPlan.model_validate(plan)
    owners = tuple(MatchedRegressionAssignment.model_validate(item) for item in assignments)
    _require_regression_controls(failed, selected)
    if _assignment_ids(owners) != _failed_case_ids(failed):
        raise ValueError("every failed case requires an owner")
    if failed.lane is None:
        raise ValueError("complete regression evidence requires its observed lane")
    return _RegressionInputs(failed, owners, selected, failed.lane)


def _require_assignment_shape(assignments: tuple[object, ...]) -> None:
    if type(assignments) is not tuple or len(assignments) > 10:
        raise ValueError("regression ownership must be a bounded explicit tuple")


def _assignment_ids(owners: tuple[MatchedRegressionAssignment, ...]) -> tuple[str, ...]:
    return tuple(item.case_id for item in owners)


def _capture_regression_fixture(
    admitted: _RegressionInputs, calibrations: tuple[object, object], executions: tuple[MatchedCaseExecution, ...]
) -> tuple[_RegressionFixture, PluginPackageValidation]:
    if preflight_matched_lane(admitted.plan, admitted.lane, calibrations, executions) is not None:
        raise ValueError("regression requires an admitted complete batch")
    fixture = _regression_fixture(admitted.plan, executions)
    before = fixture.capture()
    if before.status != "pass" or before != admitted.plan.plugin_scope.candidate:
        raise ValueError("regression fixture source changed")
    return fixture, before


def _regression_fixture(
    plan: MatchedComparisonPlan, executions: tuple[MatchedCaseExecution, ...]
) -> _RegressionFixture:
    context = _candidate_context(executions[0])
    root = context.root.absolute()
    if any(_candidate_context(item).root.absolute() != root for item in executions):
        raise ValueError("regression fixture requires one candidate root for the complete batch")
    return _RegressionFixture(root, plan.candidate.source_revision, context.policy)


def _candidate_context(case: MatchedCaseExecution) -> PluginExecutionContext:
    context = case.candidate.plugin_context
    if context is None:
        raise ValueError("regression fixture requires a captured candidate context")
    return context


def _blocked_regression(message: str) -> MatchedRegressionReceipt:
    return MatchedRegressionReceipt(
        status="blocked", blocker=PackageSafetyBlocker(code="invalid_matched_feedback", message=message)
    )


def _regression_receipt(
    admitted: _RegressionInputs,
    rerun: MatchedExecutionReceipt,
    before: PluginPackageValidation,
    after: PluginPackageValidation,
) -> MatchedRegressionReceipt:
    return MatchedRegressionReceipt(
        initial=admitted.initial,
        assignments=admitted.owners,
        rerun=rerun,
        fixture_before=before,
        fixture_after=after,
        fixture_paths=_regression_fixture_paths(admitted.plan),
        status="closed" if _regression_closed(rerun, before, after) else "open",
    )


async def execute_matched_cloud_regression(
    initial: object,
    assignments: tuple[object, ...],
    plan: object,
    calibrations: tuple[object, object],
    executions: tuple[MatchedCaseExecution, ...],
) -> MatchedCloudRegressionReceipt:
    """Revalidate local lineage before executing an owned cloud regression rerun."""
    try:
        failed, handoff = _recover_cloud_handoff(initial, plan)
    except (TypeError, ValueError, ContractError):
        return _blocked_cloud_regression()
    updated = handoff.cloud_plan
    feedback = await execute_matched_regression(failed.execution, assignments, updated, calibrations, executions)
    return _cloud_regression_receipt(failed, handoff, feedback)


def _recover_cloud_handoff(initial: object, plan: object) -> tuple[MatchedCloudExecutionReceipt, MatchedCloudHandoff]:
    failed = MatchedCloudExecutionReceipt.model_validate(initial)
    if failed.status != "completed" or failed.handoff is None:
        raise ValueError("cloud feedback requires an executed candidate failure")
    handoff = prepare_matched_cloud_handoff(failed.handoff.local, plan)
    if handoff.status != "ready":
        raise ValueError("cloud feedback requires the same qualified local baseline")
    return failed, handoff


def _blocked_cloud_regression() -> MatchedCloudRegressionReceipt:
    feedback = _blocked_regression("Cloud recovery requires retained local candidate selection.")
    return MatchedCloudRegressionReceipt(feedback=feedback, status="blocked")


def _cloud_regression_receipt(
    failed: MatchedCloudExecutionReceipt, handoff: MatchedCloudHandoff, feedback: MatchedRegressionReceipt
) -> MatchedCloudRegressionReceipt:
    return MatchedCloudRegressionReceipt(
        initial=None if feedback.status == "blocked" else failed,
        handoff=None if feedback.status == "blocked" else handoff,
        feedback=feedback,
        status=feedback.status,
    )
