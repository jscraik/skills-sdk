"""Candidate-bound scenario quality and claim coverage contracts."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, field_validator, model_validator

from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import (
    NonEmptyText,
    PackageId,
    PortablePath,
    _ContractModel,
    _literal_field,
    _model_field,
)
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import BlockerCode

_ScenarioQualityReceiptVersions = Literal["scenario-quality/v1", "scenario-quality/v2"]


class ScenarioQualityFinding(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always")

    code: BlockerCode
    message: NonEmptyText
    case_id: NonEmptyText | None = None
    evidence_refs: tuple[PortablePath, ...] = ()

    @field_validator("evidence_refs")
    @classmethod
    def evidence_refs_must_be_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            require_portable_relative_path(value)
        return values


class ScenarioQualityAppliedPolicy(_ContractModel):
    minimum_release_cases: Literal[5] = 5
    target_release_cases: Literal[8] = 8
    maximum_release_cases: Literal[10] = 10
    minimum_pressure_or_regression: Literal[1] = 1
    minimum_negative_or_edge: Literal[1] = 1


class ScenarioQualityAppliedPolicyV2(_ContractModel):
    minimum_release_cases: Literal[10]
    target_release_cases: Literal[10]
    maximum_release_cases: Literal[10]
    minimum_pressure_or_regression: Literal[1]
    minimum_negative_or_edge: Literal[1]


_AppliedPolicy = ScenarioQualityAppliedPolicy | ScenarioQualityAppliedPolicyV2


class ScenarioQualityReceipt(_ContractModel):
    schema_version: Annotated[_ScenarioQualityReceiptVersions, _literal_field("scenario-quality/v1")] = (
        "scenario-quality/v1"
    )
    candidate: PackageCandidateIdentity | None = None
    scenario_set_id: NonEmptyText | None = None
    scope: Literal["all", "release"]
    status: Literal["pass", "blocked"]
    scenario_count: int = Field(ge=0)
    pressure_or_regression_count: int = Field(default=0, ge=0)
    negative_or_edge_count: int = Field(default=0, ge=0)
    effective_policy: Annotated[_AppliedPolicy, _model_field(ScenarioQualityAppliedPolicy)]
    findings: tuple[ScenarioQualityFinding, ...] = ()
    mutation_performed: Literal[False] = False
    network_used: Literal[False] = False
    execution_performed: Literal[False] = False

    @model_validator(mode="after")
    def status_matches_evidence(self) -> ScenarioQualityReceipt:
        if (self.scope == "release") != (self.scenario_set_id is not None):
            raise ValueError("release scope requires exactly one scenario set identifier")
        if self.status == "pass":
            self._require_passing_evidence()
        self._require_valid_category_counts()
        self._require_status_policy()
        return self

    def _require_status_policy(self) -> None:
        if self.status == "pass" and self.scope == "release":
            self._require_release_policy()
        if self.status == "blocked" and not self.findings:
            raise ValueError("blocked scenario quality requires findings")

    def _require_passing_evidence(self) -> None:
        if self.findings or self.candidate is None:
            raise ValueError("passing scenario quality requires a candidate and no findings")
        if self.scenario_count == 0:
            raise ValueError("passing scenario quality requires at least one scenario")

    def _require_valid_category_counts(self) -> None:
        if self.pressure_or_regression_count > self.scenario_count:
            raise ValueError("pressure or regression count cannot exceed scenario count")
        if self.negative_or_edge_count > self.scenario_count:
            raise ValueError("negative or edge count cannot exceed scenario count")

    def _require_release_policy(self) -> None:
        policy = self.effective_policy
        if not policy.minimum_release_cases <= self.scenario_count <= policy.maximum_release_cases:
            raise ValueError("passing release quality must satisfy the effective policy")
        if not self._meets_release_category_minima():
            raise ValueError("passing release quality must satisfy the effective policy")

    def _meets_release_category_minima(self) -> bool:
        policy = self.effective_policy
        return (
            self.pressure_or_regression_count >= policy.minimum_pressure_or_regression
            and self.negative_or_edge_count >= policy.minimum_negative_or_edge
        )


class ScenarioQualityReceiptV2(ScenarioQualityReceipt):
    schema_version: Annotated[_ScenarioQualityReceiptVersions, _literal_field("scenario-quality/v2")] = (
        "scenario-quality/v2"
    )
    effective_policy: Annotated[_AppliedPolicy, _model_field(ScenarioQualityAppliedPolicyV2)]

    @model_validator(mode="after")
    def passing_active_set_has_ten_cases(self) -> ScenarioQualityReceiptV2:
        if self.status == "pass" and (self.scope != "release" or self.scenario_count != 10):
            raise ValueError("passing active scenario quality requires one explicit set of ten cases")
        return self


CoverageId = PackageId
ExactCaseId = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, pattern=r"\S")]


class _CoverageModel(_ContractModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")


class CoverageClaim(_CoverageModel):
    id: CoverageId
    statement: NonEmptyText


class CoverageGap(_CoverageModel):
    id: CoverageId
    reason: NonEmptyText
    owner: NonEmptyText


class ClaimCoverage(_CoverageModel):
    claim_id: CoverageId
    case_ids: tuple[ExactCaseId, ...] = ()
    gap_ids: tuple[CoverageId, ...] = ()


class ScenarioCoveragePlan(_CoverageModel):
    schema_version: Literal["scenario-coverage-plan/v1"] = "scenario-coverage-plan/v1"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    claims: tuple[CoverageClaim, ...] = Field(min_length=1)
    mappings: tuple[ClaimCoverage, ...] = ()
    gaps: tuple[CoverageGap, ...] = ()

    def _declaration_findings(self) -> tuple[ScenarioQualityFinding, ...]:
        """Check contradictions that do not require an active-case inventory."""
        findings: list[ScenarioQualityFinding] = []
        claim_ids, gap_ids, mapped_ids = self._declared_ids()
        if any(_has_duplicates(ids) for ids in (claim_ids, gap_ids, mapped_ids)):
            findings.append(ScenarioQualityFinding(code="duplicate_coverage_id", message="coverage ids must be unique"))
        findings.extend(self._invalid_declaration_mappings(set(claim_ids), set(gap_ids)))
        if self._referenced_gaps() != set(gap_ids):
            findings.append(ScenarioQualityFinding(code="unused_coverage_gap", message="every gap must map to a claim"))
        return tuple(findings)

    def _declared_ids(self) -> tuple[list[str], list[str], list[str]]:
        return (
            [claim.id for claim in self.claims],
            [gap.id for gap in self.gaps],
            [item.claim_id for item in self.mappings],
        )

    def _invalid_declaration_mappings(self, claims: set[str], gaps: set[str]) -> list[ScenarioQualityFinding]:
        return [_invalid_mapping() for item in self.mappings if not _valid_declaration_mapping(item, claims, gaps)]

    def _referenced_gaps(self) -> set[str]:
        return {gap for item in self.mappings for gap in item.gap_ids}

    @model_validator(mode="after")
    def declarations_are_consistent(self) -> ScenarioCoveragePlan:
        """Reject contradictory declarations at every model-validation boundary."""
        if findings := self._declaration_findings():
            raise ValueError("; ".join(finding.message for finding in findings))
        return self

    def audit(self, active_case_ids: tuple[str, ...]) -> tuple[ScenarioQualityFinding, ...]:
        """Check coverage completeness and membership against an active inventory."""
        findings = list(self._declaration_findings())
        claims, _, mapped = self._declared_ids()
        if set(mapped) != set(claims):
            findings.append(
                ScenarioQualityFinding(code="unmapped_claim", message="map every declared claim exactly once")
            )
        findings.extend(self._unknown_case_findings(active_case_ids))
        return tuple(findings)

    def _unknown_case_findings(self, active_case_ids: tuple[str, ...]) -> list[ScenarioQualityFinding]:
        active = set(active_case_ids)
        return [_invalid_mapping() for item in self.mappings if not active.issuperset(item.case_ids)]


def _has_duplicates(ids: list[str] | tuple[str, ...]) -> bool:
    return len(ids) != len(set(ids))


def _valid_declaration_mapping(mapping: ClaimCoverage, claims: set[str], gaps: set[str]) -> bool:
    if not (mapping.case_ids or mapping.gap_ids) or mapping.claim_id not in claims:
        return False
    return _unique_targets(mapping) and gaps.issuperset(mapping.gap_ids)


def _unique_targets(mapping: ClaimCoverage) -> bool:
    return not _has_duplicates(mapping.case_ids) and not _has_duplicates(mapping.gap_ids)


def _invalid_mapping() -> ScenarioQualityFinding:
    return ScenarioQualityFinding(
        code="invalid_claim_mapping", message="map claims only to active cases or declared gaps"
    )


class ScenarioCoverageResult(_CoverageModel):
    schema_version: Literal["scenario-coverage/v1"] = "scenario-coverage/v1"
    candidate: PackageCandidateIdentity | None
    scenario_set_id: NonEmptyText | None
    status: Literal["pass", "blocked"]
    quality: ScenarioQualityReceiptV2
    plan: ScenarioCoveragePlan | None = None
    active_case_ids: tuple[ExactCaseId, ...] = ()
    open_gap_ids: tuple[CoverageId, ...] = ()
    coverage_complete: bool = False
    findings: tuple[ScenarioQualityFinding, ...] = ()
    promotion_authorized: Literal[False] = False
    mutation_performed: Literal[False] = False
    network_used: Literal[False] = False
    execution_performed: Literal[False] = False

    @model_validator(mode="after")
    def result_matches_evidence(self) -> ScenarioCoverageResult:
        ScenarioQualityReceiptV2.model_validate(self.quality.model_dump(mode="json", warnings="error"))
        if self.candidate != self.quality.candidate or self.scenario_set_id != self.quality.scenario_set_id:
            raise ValueError("coverage must bind its quality receipt")
        if _has_duplicates(self.active_case_ids):
            raise ValueError("active coverage case ids must be unique")
        self._require_plan_gaps()
        self._require_status_evidence()
        return self

    def _require_plan_gaps(self) -> None:
        if self.plan is not None:
            ScenarioCoveragePlan.model_validate(self.plan.model_dump(mode="json", warnings="error"))
        expected_gaps = tuple(sorted(gap.id for gap in self.plan.gaps)) if self.plan else ()
        if self.open_gap_ids != expected_gaps:
            raise ValueError("coverage must preserve all declared gaps")

    def _require_status_evidence(self) -> None:
        if self.status == "pass":
            self._require_passing_audit()
        elif not self.findings:
            raise ValueError("blocked coverage requires findings")
        if self.coverage_complete != (self.status == "pass" and not self.open_gap_ids):
            raise ValueError("coverage completeness requires a passing audit without open gaps")

    def _require_passing_audit(self) -> None:
        plan = self._passing_plan()
        self._require_plan_binding(plan)
        if plan.audit(self.active_case_ids):
            raise ValueError("passing coverage requires a complete declared map")

    def _passing_plan(self) -> ScenarioCoveragePlan:
        if self.findings or self.quality.status != "pass" or self.plan is None or len(self.active_case_ids) != 10:
            raise ValueError("passing coverage requires quality, a plan, ten active cases and no findings")
        return self.plan

    def _require_plan_binding(self, plan: ScenarioCoveragePlan) -> None:
        if plan.candidate != self.candidate or plan.scenario_set_id != self.scenario_set_id:
            raise ValueError("passing coverage plan must bind the same candidate and set")


__all__ = [
    "ScenarioQualityAppliedPolicy",
    "ScenarioQualityAppliedPolicyV2",
    "ScenarioQualityFinding",
    "ScenarioQualityReceipt",
    "ScenarioQualityReceiptV2",
]
