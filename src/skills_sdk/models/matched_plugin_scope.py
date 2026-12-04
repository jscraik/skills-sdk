"""Bound complete plugin captures to the existing ten-case claim coverage map."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import ClassVar, Literal, Self, cast

from pydantic import Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from skills_sdk.core.paths import require_matched_reference_path, require_portable_relative_path
from skills_sdk.models.coverage import ScenarioCoveragePlan
from skills_sdk.models.evaluation import ScorerProfile
from skills_sdk.models.inventory import PortablePath
from skills_sdk.models.matched_ingress import _MatchedContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.models.safety import _public_text_is_redaction_safe


def _skill_path(value: str) -> str:
    """Accept only exact direct child paths in the portable skill namespace."""
    require_portable_relative_path(value)
    parts = value.split("/")
    if len(parts) != 2 or parts[0] != "skills" or value != value.strip():
        raise ValueError("matched plugin skill path requires an exact direct child")
    return value


class MatchedPluginCaseScope(_MatchedContractModel):
    """One declared managed case, its driver scorer and existing coverage claims."""

    case_id: str = Field(min_length=1, max_length=128)
    scope: Literal["per_skill", "cross_skill"]
    driver_skill_path: PortablePath
    selected_skill_paths: tuple[PortablePath, ...] = Field(min_length=1, max_length=9)
    baseline_scorer: ScorerProfile
    candidate_scorer: ScorerProfile
    claim_ids: tuple[str, ...] = Field(min_length=1, max_length=64)
    reference_paths: tuple[PortablePath, ...] = Field(default=(), max_length=64)

    @field_validator("reference_paths", mode="before")
    @classmethod
    def exact_reference_paths(cls, value: object) -> object:
        """Keep case-level reference selection explicit and identical across variants."""
        paths = _reference_path_sequence(value)
        if tuple(paths) != tuple(sorted(set(paths))):
            raise ValueError("matched references require unique sorted paths")
        for path in paths:
            _require_public_reference(path)
        return value

    @field_validator("claim_ids", mode="before")
    @classmethod
    def exact_claim_ids(cls, value: object) -> object:
        """Preserve existing coverage identifier syntax without trimming input."""
        if type(value) not in (list, tuple) or any(
            type(item) is not str or re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", item) is None
            for item in cast(Sequence[object], value)
        ):
            raise ValueError("matched claims require exact existing coverage identifiers")
        return value

    @field_validator("case_id", mode="before")
    @classmethod
    def case_token(cls, value: object) -> object:
        """Avoid silently trimming managed case identifiers."""
        if type(value) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", value) is None:
            raise ValueError("matched plugin case requires an exact public identifier")
        return value

    @field_validator("driver_skill_path", mode="before")
    @classmethod
    def direct_driver(cls, value: object) -> str:
        """Validate the driver as a portable direct skill directory."""
        if type(value) is not str:
            raise ValueError("matched driver path requires an exact string")
        return _skill_path(value)

    @field_validator("selected_skill_paths", mode="before")
    @classmethod
    def exact_selected_paths(cls, value: object) -> object:
        """Check raw selections before shared string normalization."""
        if type(value) not in (list, tuple) or any(
            type(item) is not str or item != item.strip() for item in cast(Sequence[object], value)
        ):
            raise ValueError("matched selections require exact unpadded paths")
        return value

    @field_validator("selected_skill_paths", "claim_ids")
    @classmethod
    def exact_sorted_members(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Canonicalize neither order nor identifiers supplied by the caller."""
        if value != tuple(sorted(set(value))) or any(item != item.strip() for item in value):
            raise ValueError("matched plugin selections require sorted unique exact identifiers")
        return value

    @model_validator(mode="after")
    def scope_matches_selection(self) -> Self:
        """Cross-skill cases select multiple children; per-skill cases select their driver."""
        self._require_selected_scope()
        for path in self.reference_paths:
            require_matched_reference_path(path, self.selected_skill_paths)
        self._require_agreeing_scorers()
        return self

    def _require_selected_scope(self) -> None:
        for path in self.selected_skill_paths:
            _skill_path(path)
        if self.driver_skill_path not in self.selected_skill_paths:
            raise ValueError("matched plugin driver must be selected")
        self._require_scope_cardinality()

    def _require_scope_cardinality(self) -> None:
        if self.scope == "per_skill" and self.selected_skill_paths != (self.driver_skill_path,):
            raise ValueError("per-skill scope selects exactly its driver")
        if self.scope == "cross_skill" and len(self.selected_skill_paths) < 2:
            raise ValueError("cross-skill scope requires at least two selected children")

    def _require_agreeing_scorers(self) -> None:
        if self.baseline_scorer.model_dump(exclude={"candidate"}) != self.candidate_scorer.model_dump(
            exclude={"candidate"}
        ):
            raise ValueError("matched child scorer contracts must agree across variants")
        scorers = (self.baseline_scorer, self.candidate_scorer)
        if not all(map(_scorer_has_required_policy, scorers)):
            raise ValueError("matched child scorers require calibrated deterministic-first policy")


def _reference_path_sequence(value: object) -> Sequence[str]:
    if type(value) not in (list, tuple):
        raise ValueError("matched references require exact string paths")
    paths = cast(Sequence[object], value)
    if any(type(path) is not str for path in paths):
        raise ValueError("matched references require exact string paths")
    return cast(Sequence[str], paths)


def _require_public_reference(path: str) -> None:
    require_portable_relative_path(path)
    if path != path.strip() or not _public_text_is_redaction_safe(path):
        raise ValueError("matched references must be exact public paths")


def _scorer_has_required_policy(scorer: ScorerProfile) -> bool:
    return scorer.calibration_required and scorer.deterministic_checks_first


class MatchedPluginScope(_MatchedContractModel):
    """Ten-case structural scope; claim accuracy and fresh source remain separate proof."""

    baseline: PluginPackageValidation
    candidate: PluginPackageValidation
    cases: tuple[MatchedPluginCaseScope, ...] = Field(min_length=10, max_length=10)
    baseline_coverage: ScenarioCoveragePlan
    candidate_coverage: ScenarioCoveragePlan

    _ingress_work_limit: ClassVar[int] = 524288

    @model_validator(mode="after")
    def complete_scope(self) -> Self:
        """Join passing captures, child drivers and a frozen complete claim map."""
        left, right = self._matching_inventories()
        case_ids = tuple(case.case_id for case in self.cases)
        if len(set(case_ids)) != 10:
            raise ValueError("matched plugin scope requires ten unique ordered case identifiers")
        self._require_driver_coverage(set(left))
        for case in self.cases:
            self._require_case_binding(case, left, right)
        self._require_coverage(case_ids)
        return self

    def _matching_inventories(self) -> tuple[_ChildCandidates, _ChildCandidates]:
        for capture in (self.baseline, self.candidate):
            _require_passing_capture(capture)
        if self.baseline.candidate == self.candidate.candidate:
            raise ValueError("matched plugin scope requires distinct complete candidate identities")
        left = _capture_children(self.baseline)
        right = _capture_children(self.candidate)
        if set(left) != set(right):
            raise ValueError("matched plugin child inventory must agree across variants")
        if not 1 <= len(left) <= 9:
            raise PydanticCustomError(
                "matched_plugin_capacity", "ten-case slice supports one through nine child skills"
            )
        return left, right

    def _require_driver_coverage(self, children: set[str]) -> None:
        drivers = self._per_skill_drivers()
        if drivers != children:
            raise ValueError("every captured child requires a per-skill driver case")
        if len(children) > 1 and not self._has_cross_skill_case():
            raise ValueError("multi-skill plugin scope requires a cross-skill case")

    def _per_skill_drivers(self) -> set[str]:
        return {case.driver_skill_path for case in self.cases if case.scope == "per_skill"}

    def _has_cross_skill_case(self) -> bool:
        return any(case.scope == "cross_skill" for case in self.cases)

    def _require_case_binding(
        self, case: MatchedPluginCaseScope, left: _ChildCandidates, right: _ChildCandidates
    ) -> None:
        if not set(case.selected_skill_paths) <= set(left):
            raise ValueError("matched case selects an unknown captured child")
        if not _case_matches_driver(case, left, right):
            raise ValueError("matched case scorer must bind its exact driver child")
        for capture in (self.baseline, self.candidate):
            if not _capture_has_references(capture, case.reference_paths):
                raise ValueError("matched references require both complete variant captures")

    def _require_coverage(self, case_ids: tuple[str, ...]) -> None:
        """Reuse coverage audits and require the same objective across variants."""
        _require_bound_coverage(self.baseline, self.baseline_coverage, case_ids)
        _require_bound_coverage(self.candidate, self.candidate_coverage, case_ids)
        if self.baseline_coverage.model_dump(exclude={"candidate"}) != self.candidate_coverage.model_dump(
            exclude={"candidate"}
        ):
            raise ValueError("matched plugin variants must freeze the same coverage objective")
        for case in self.cases:
            if case.claim_ids != _coverage_claim_ids(self.baseline_coverage, case.case_id):
                raise ValueError("matched case claims must equal the existing coverage mappings")


_ChildCandidates = dict[str, PackageCandidateIdentity | None]


def _require_passing_capture(capture: PluginPackageValidation) -> None:
    if capture.status != "pass" or capture.candidate is None:
        raise ValueError("matched plugin scope requires passing complete captures")


def _capture_children(capture: PluginPackageValidation) -> _ChildCandidates:
    return {child.path: child.validation.candidate for child in capture.skills}


def _case_matches_driver(case: MatchedPluginCaseScope, left: _ChildCandidates, right: _ChildCandidates) -> bool:
    driver = case.driver_skill_path
    return case.baseline_scorer.candidate == left[driver] and case.candidate_scorer.candidate == right[driver]


def _capture_has_references(capture: PluginPackageValidation, references: tuple[str, ...]) -> bool:
    return set(references) <= {item.path for item in capture.files}


def _require_bound_coverage(
    capture: PluginPackageValidation, coverage: ScenarioCoveragePlan, case_ids: tuple[str, ...]
) -> None:
    if coverage.candidate != capture.candidate or coverage.gaps or coverage.audit(case_ids):
        raise ValueError("matched plugin coverage requires bound complete mapping without open gaps")


def _coverage_claim_ids(coverage: ScenarioCoveragePlan, case_id: str) -> tuple[str, ...]:
    return tuple(sorted(mapping.claim_id for mapping in coverage.mappings if case_id in mapping.case_ids))


__all__ = ["MatchedPluginCaseScope", "MatchedPluginScope"]
