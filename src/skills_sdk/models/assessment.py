"""Evidence for one validation or build attempt, separate from candidate identity."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.inventory import Sha256, _ContractModel
from skills_sdk.models.packaging import PackageReceiptV2
from skills_sdk.models.validation import SkillPackageValidation

type Operation = Literal["validate", "build"]


type _Checks = tuple[Operation, ...]


def _coverage(operation: Operation, outcome: str) -> tuple[_Checks, _Checks, _Checks]:
    required: _Checks = ("validate", "build") if operation == "build" else ("validate",)
    if outcome == "pass":
        return required, required, ()
    return required, ("validate",), required


class _PolicyIdentity(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always", str_strip_whitespace=False)
    policy_id: Literal["skill-validation"]
    version: Literal["1"]
    sha256: Sha256


class _AssessmentEvidence(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always", str_strip_whitespace=False)
    schema_version: Literal["skill-package-assessment/v1"]
    operation: Operation
    policy: _PolicyIdentity
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)
    required_checks: tuple[Operation, ...] = Field(min_length=1)
    completed_checks: tuple[Operation, ...] = Field(min_length=1)
    outstanding: tuple[Operation, ...]
    validation: SkillPackageValidation
    receipt: PackageReceiptV2 | None
    outcome: Literal["pass", "blocked"]

    @model_validator(mode="after")
    def check_coverage(self) -> Self:
        observed = (self.required_checks, self.completed_checks, self.outstanding)
        if observed != _coverage(self.operation, self.validation.status) or self.outcome != self.validation.status:
            raise ValueError("assessment coverage or outcome disagrees with the operation")
        self._check_receipt()
        return self

    def _check_receipt(self) -> None:
        if self.operation == "validate":
            if self.receipt is not None:
                raise ValueError("validation cannot claim a build receipt")
            return
        receipt = self.receipt
        if receipt is None or receipt.candidate != self.validation.candidate:
            raise ValueError("build assessment requires the matching candidate receipt")
        self._check_result(receipt)

    def _check_result(self, receipt: PackageReceiptV2) -> None:
        if self.outcome == "pass":
            self._check_built(receipt)
        else:
            self._check_blocked(receipt)

    def _check_built(self, receipt: PackageReceiptV2) -> None:
        manifest = receipt.manifest
        identity = self.validation.identity
        if receipt.status != "built" or manifest is None or identity is None:
            raise ValueError("passing build requires a manifest and identity")
        if (manifest.files, manifest.version) != (self.validation.files, identity.version):
            raise ValueError("manifest disagrees with the assessed validation")

    def _check_blocked(self, receipt: PackageReceiptV2) -> None:
        blocker = receipt.blocker
        first = self.validation.findings[0]
        if receipt.status != "blocked" or blocker is None:
            raise ValueError("blocked build requires its blocker")
        if (blocker.code, blocker.message, blocker.evidence_refs) != (first.code, first.message, first.evidence_refs):
            raise ValueError("receipt does not match the validation blocker")

    def _digest(self) -> str:
        return canonical_json_sha256(self.model_dump(mode="json", exclude={"assessment_id"}))


class SkillPackageAssessment(_AssessmentEvidence):
    """Index one attempt by its complete evidence. The digest grants no authority."""

    assessment_id: Sha256

    @model_validator(mode="after")
    def verify_id(self) -> Self:
        if self.assessment_id != self._digest():
            raise ValueError("assessment identity does not match the supplied evidence")
        return self
