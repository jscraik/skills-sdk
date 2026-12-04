"""Candidate-bound local selection before an independently matched cloud lane."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.matched_comparison import MatchedCaseBinding, MatchedComparisonPlan
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.matched_ingress import _MatchedContractModel
from skills_sdk.models.matched_plugin_scope import MatchedPluginCaseScope
from skills_sdk.models.safety import PackageSafetyBlocker


def _require_local_handoff(local: MatchedExecutionReceipt, cloud: MatchedComparisonPlan) -> None:
    selected = _qualified_local_plan(local)
    if not _cloud_follows_local(selected, cloud):
        raise ValueError("cloud experiment must preserve the selected local candidate, cases and scoring policy")


def _qualified_local_plan(local: MatchedExecutionReceipt) -> MatchedComparisonPlan:
    if local.status != "completed" or local.lane != "local" or local.plan is None or local.requires_regression:
        raise ValueError("cloud handoff requires complete local evidence without unresolved regressions")
    _require_local_improvement(local)
    return local.plan


def _require_local_improvement(local: MatchedExecutionReceipt) -> None:
    if local.summary is None or local.summary.decision != "candidate":
        raise ValueError("cloud handoff requires qualifying within-model local improvement")


def _cloud_follows_local(local: MatchedComparisonPlan, cloud: MatchedComparisonPlan) -> bool:
    return (
        _cloud_baseline_matches_local(local, cloud)
        and _cloud_case_contracts_match(local, cloud)
        and _cloud_scorer_cases_match(local, cloud)
    )


def _cloud_baseline_matches_local(local: MatchedComparisonPlan, cloud: MatchedComparisonPlan) -> bool:
    if cloud.plugin_scope.baseline != local.plugin_scope.candidate:
        return False
    if cloud.plugin_scope.baseline == cloud.plugin_scope.candidate:
        return False
    selected = local.candidate_scenarios, local.plugin_scope.candidate_coverage, local.rubric, local.selection_policy
    baseline = cloud.baseline_scenarios, cloud.plugin_scope.baseline_coverage, cloud.rubric, cloud.selection_policy
    return selected == baseline


def _cloud_case_contracts_match(local: MatchedComparisonPlan, cloud: MatchedComparisonPlan) -> bool:
    if len(local.case_bindings) != len(cloud.case_bindings):
        return False
    return all(
        _cloud_case_binding_matches(before, after)
        for before, after in zip(local.case_bindings, cloud.case_bindings, strict=True)
    )


def _cloud_case_binding_matches(local: MatchedCaseBinding, cloud: MatchedCaseBinding) -> bool:
    selected = local.candidate_input_sha256, local.candidate_scenario_set_id, _case_contracts(local)
    baseline = cloud.baseline_input_sha256, cloud.baseline_scenario_set_id, _case_contracts(cloud)
    return baseline == selected


def _case_contracts(binding: MatchedCaseBinding) -> tuple[tuple[str, ...], str, str]:
    return binding.semantic_signal_ids, binding.assertion_contract_sha256, binding.check_contract_sha256


def _cloud_scorer_cases_match(local: MatchedComparisonPlan, cloud: MatchedComparisonPlan) -> bool:
    return all(
        _matches_local_scorer(before, after)
        for before, after in zip(local.plugin_scope.cases, cloud.plugin_scope.cases, strict=True)
    )


def _matches_local_scorer(local: MatchedPluginCaseScope, cloud: MatchedPluginCaseScope) -> bool:
    if local.candidate_scorer != cloud.baseline_scorer:
        return False
    excluded = {"baseline_scorer", "candidate_scorer"}
    return local.model_dump(exclude=excluded) == cloud.model_dump(exclude=excluded)


class MatchedCloudHandoff(_MatchedContractModel):
    """Recomputed local-to-cloud selection, never permission for spending or promotion."""

    schema_version: Literal["matched-cloud-handoff/v1"] = "matched-cloud-handoff/v1"
    local: MatchedExecutionReceipt | None = None
    cloud_plan: MatchedComparisonPlan | None = None
    local_receipt_sha256: str | None = None
    status: Literal["ready", "blocked"]
    blocker: PackageSafetyBlocker | None = None
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 4500000

    @field_validator("promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        if value is not False:
            raise ValueError("cloud handoff cannot authorise promotion")
        return value

    @model_validator(mode="after")
    def selection_matches_evidence(self) -> MatchedCloudHandoff:
        if self.local_receipt_sha256 != _receipt_digest(self.local):
            raise ValueError("cloud handoff must bind the complete retained local receipt")
        eligible = self._qualifies()
        if self.status == "ready":
            self._require_ready_evidence(eligible)
        else:
            self._require_blocked_evidence(eligible)
        return self

    def _qualifies(self) -> bool:
        if self.local is None or self.cloud_plan is None:
            return False
        try:
            _require_local_handoff(self.local, self.cloud_plan)
        except ValueError:
            return False
        return True

    def _require_ready_evidence(self, eligible: bool) -> None:
        if not eligible or self.blocker is not None:
            raise ValueError("ready cloud handoff requires qualifying local evidence and matching cloud baseline")

    def _require_blocked_evidence(self, eligible: bool) -> None:
        if eligible or self.blocker is None or self.blocker.code != "invalid_matched_handoff":
            raise ValueError("blocked cloud handoff must describe an ineligible selection")


def _receipt_digest(receipt: _MatchedContractModel | None) -> str | None:
    return None if receipt is None else canonical_json_sha256(receipt.model_dump(mode="json"))


class MatchedCloudExecutionReceipt(_MatchedContractModel):
    """Retain the local selection alongside its bound cloud callback evidence."""

    schema_version: Literal["matched-cloud-execution/v1"] = "matched-cloud-execution/v1"
    handoff: MatchedCloudHandoff | None = None
    handoff_sha256: str | None = None
    execution: MatchedExecutionReceipt
    status: Literal["completed", "blocked"]
    promotion_authorized: Literal[False] = False

    _ingress_work_limit: ClassVar[int] = 8000000

    @field_validator("promotion_authorized", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        return MatchedCloudHandoff.false_only(value)

    @model_validator(mode="after")
    def cloud_evidence_retains_local_selection(self) -> MatchedCloudExecutionReceipt:
        if self.handoff_sha256 != _receipt_digest(self.handoff) or self.status != self.execution.status:
            raise ValueError("cloud execution must bind its handoff digest and actual outcome")
        if self.handoff is None or self.handoff.status != "ready":
            self._require_unqualified_outcome()
        else:
            self._require_selected_outcome(self.handoff)
        return self

    def _require_unqualified_outcome(self) -> None:
        if self.status != "blocked" or self.execution.plan is not None or self.execution.provider_invocation_count:
            raise ValueError("unqualified cloud handoff cannot retain execution")

    def _require_selected_outcome(self, handoff: MatchedCloudHandoff) -> None:
        if self.execution.plan != handoff.cloud_plan or self.execution.lane != "cloud":
            raise ValueError("cloud execution must retain its selected candidate and frozen cloud plan")
