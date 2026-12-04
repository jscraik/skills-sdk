"""Versioned, candidate-bound local intake-to-check result."""

from __future__ import annotations

from operator import attrgetter
from typing import Literal

from pydantic import ConfigDict, model_validator

from skills_sdk.models.intake import SkillPackageIntakeReceipt
from skills_sdk.models.inventory import _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.scenario_quality import ScenarioQualityReceiptV2
from skills_sdk.models.scorer_quality import ScorerCalibrationReceipt, ScorerQualityReceipt
from skills_sdk.models.validation import SkillPackageValidation

StageName = Literal["intake", "validate", "scenario-quality", "scorer-quality", "scorer-calibration"]
BlockedStage = StageName | Literal["candidate_changed", "context"]
StageReceipt = (
    SkillPackageIntakeReceipt
    | SkillPackageValidation
    | ScenarioQualityReceiptV2
    | ScorerQualityReceipt
    | ScorerCalibrationReceipt
)
_STAGE_TYPES = (
    ("intake", SkillPackageIntakeReceipt),
    ("validate", SkillPackageValidation),
    ("scenario-quality", ScenarioQualityReceiptV2),
    ("scorer-quality", ScorerQualityReceipt),
    ("scorer-calibration", ScorerCalibrationReceipt),
)


class LocalCheckStage(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always")

    name: StageName
    receipt: StageReceipt

    @model_validator(mode="after")
    def name_matches_receipt(self) -> LocalCheckStage:
        """Reject a stage whose receipt type or internal evidence is invalid."""
        receipt_type = dict(_STAGE_TYPES)[self.name]
        if not isinstance(self.receipt, receipt_type):
            raise ValueError("local-check stage name must match its receipt type")
        receipt_type.model_validate(self.receipt.model_dump(mode="json", warnings="error"))
        return self


class LocalCheckResult(_ContractModel):
    schema_version: Literal["local-check/v1"] = "local-check/v1"
    workflow: Literal["local-check"] = "local-check"
    status: Literal["local_checks_passed", "blocked"]
    candidate: PackageCandidateIdentity | None = None
    blocked_stage: BlockedStage | None = None
    stages: tuple[LocalCheckStage, ...] = ()
    blocker: PackageReceiptBlocker | None = None
    promotion_authorized: Literal[False] = False
    mutation_performed: Literal[False] = False
    network_used: Literal[False] = False
    execution_performed: Literal[False] = False

    @model_validator(mode="after")
    def status_matches_stage_evidence(self) -> LocalCheckResult:
        """Validate stage order, candidate binding, and evidence for the reported outcome."""
        if self.blocked_stage == "context":
            self._validate_context_blocker()
            return self
        intake = self._validate_stage_prefix()
        mismatches = self._candidate_mismatches()
        self._validate_stage_progress(intake)
        self._validate_status(intake, mismatches)
        return self

    def _validate_context_blocker(self) -> None:
        if self.status != "blocked" or self.stages or self.candidate is not None:
            raise ValueError("context blocker requires no candidate or stages")
        _validate_context_evidence(self.blocker)

    def _validate_stage_prefix(self) -> SkillPackageIntakeReceipt:
        self._require_stage_evidence()
        expected = _stage_names(len(self.stages))
        if tuple(map(attrgetter("name"), self.stages)) != expected:
            raise ValueError("local-check stages must be a nonempty ordered prefix")
        intake = self.stages[0].receipt
        if not isinstance(intake, SkillPackageIntakeReceipt) or self.candidate != intake.candidate:
            raise ValueError("local-check candidate must match intake")
        return intake

    def _require_stage_evidence(self) -> None:
        if not self.stages or self.blocker is not None:
            raise ValueError("stage results require an intake stage and no context blocker")

    def _candidate_mismatches(self) -> list[int]:
        return [index for index, stage in enumerate(self.stages[1:], 1) if stage.receipt.candidate != self.candidate]

    def _validate_stage_progress(self, intake: SkillPackageIntakeReceipt) -> None:
        if len(self.stages) > 1 and not _admitted(intake):
            raise ValueError("later checks require an admit intake")
        if not _passed_all(self.stages[1:-1]):
            raise ValueError("local check must stop at the first blocked check")

    def _validate_status(self, intake: SkillPackageIntakeReceipt, mismatches: list[int]) -> None:
        if self.blocked_stage == "candidate_changed":
            self._validate_changed_candidate(mismatches)
            return
        if mismatches:
            raise ValueError("local-check stage candidates must match intake")
        if self.status == "local_checks_passed":
            self._validate_passing_result(intake)
        else:
            self._validate_blocked_result(intake)

    def _validate_changed_candidate(self, mismatches: list[int]) -> None:
        if self.status != "blocked" or mismatches != [len(self.stages) - 1]:
            raise ValueError("candidate_changed must stop at the first mismatched stage")

    def _validate_passing_result(self, intake: SkillPackageIntakeReceipt) -> None:
        if not self._all_stages_present():
            raise ValueError("passing local check requires every stage and a candidate")
        if not _admitted(intake):
            raise ValueError("passing local check requires an admit intake")
        if not _passed_all(self.stages[1:]):
            raise ValueError("passing local check requires all checks to pass")

    def _all_stages_present(self) -> bool:
        return self.blocked_stage is None and len(self.stages) == len(_STAGE_TYPES) and self.candidate is not None

    def _validate_blocked_result(self, intake: SkillPackageIntakeReceipt) -> None:
        last = self.stages[-1]
        if not _names_blocked_stage(self.blocked_stage, last.name):
            raise ValueError("blocked local check must identify its last stage")
        if self.blocked_stage == "intake":
            if _admitted(intake):
                raise ValueError("admit intake cannot be the blocked stage")
        elif last.receipt.status != "blocked":
            raise ValueError("blocked local check requires a blocked final receipt")


def _validate_context_evidence(blocker: PackageReceiptBlocker | None) -> None:
    if blocker is None or blocker.code != "unsupported_context_read":
        raise ValueError("context blocker requires no candidate or stages")
    PackageReceiptBlocker.model_validate(blocker.model_dump(mode="json", warnings="error"))


def _names_blocked_stage(blocked_stage: BlockedStage | None, final: StageName) -> bool:
    return blocked_stage is not None and blocked_stage == final


def _stage_names(count: int) -> tuple[str, ...]:
    return tuple(name for name, _ in _STAGE_TYPES[:count])


def _admitted(intake: SkillPackageIntakeReceipt) -> bool:
    return intake.status == "normalized" and intake.decision is not None and intake.decision.decision.value == "admit"


def _passed_all(stages: tuple[LocalCheckStage, ...]) -> bool:
    return all(stage.receipt.status == "pass" for stage in stages)


__all__ = ["LocalCheckResult", "LocalCheckStage"]
