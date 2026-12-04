"""Candidate-bound discovery, activation and runtime outcome observations."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from skills_sdk.models.inventory import Sha256
from skills_sdk.models.packaging import ReceiptId
from skills_sdk.models.runtime_installation import (
    InstallationResult,
    RuntimeEvidenceBlocker,
    RuntimeEvidenceIdentifier,
    _CandidateBoundRuntimeEvidence,
    _model_sha256,
    _receipt_ref_matches,
    _require_public_text,
)


class DiscoveryObservation(_CandidateBoundRuntimeEvidence):
    """Observation that an adapter did or did not discover the installed candidate."""

    schema_version: Literal["discovery-observation/v1"] = "discovery-observation/v1"
    receipt_id: ReceiptId
    lane: Literal["runtime_discovery"]
    installation_result_id: ReceiptId
    installation_result_sha256: Sha256
    method_id: RuntimeEvidenceIdentifier
    status: Literal["discovered", "not_discovered", "blocked", "indeterminate"]
    mutation_performed: Literal[False] = False
    blocker: RuntimeEvidenceBlocker | None = None

    @field_validator("receipt_id", "installation_result_id", "method_id")
    @classmethod
    def ids_must_be_public_safe(cls, value: str) -> str:
        return _require_public_text(value, "discovery observation identity")

    @model_validator(mode="after")
    def status_must_match_observation(self) -> DiscoveryObservation:
        if self.status == "discovered" and self.blocker is not None:
            raise ValueError("discovered observation cannot contain a blocker")
        if self.status != "discovered" and self.blocker is None:
            raise ValueError("non-discovered observation requires a blocker")
        return self

    def validate_against_installation_result(self, result: InstallationResult) -> None:
        result = InstallationResult.model_validate(result.model_dump(mode="json"))
        if result.status != "completed":
            raise ValueError("discovery observation requires a completed installation result")
        if not _receipt_ref_matches(
            self.installation_result_id, self.installation_result_sha256, result.receipt_id, result
        ):
            raise ValueError("discovery observation must bind the complete installation result")
        if not self._matches_candidate(result):
            raise ValueError("discovery observation must bind the installed candidate, version, and digest")
        if not self._matches_plan(result):
            raise ValueError("discovery observation must bind the installation plan and target")


class ActivationObservation(_CandidateBoundRuntimeEvidence):
    """Observation of activation state; the SDK activates nothing."""

    schema_version: Literal["activation-observation/v1"] = "activation-observation/v1"
    receipt_id: ReceiptId
    lane: Literal["runtime_activation"]
    discovery_receipt_id: ReceiptId
    discovery_receipt_sha256: Sha256
    mechanism_id: RuntimeEvidenceIdentifier
    status: Literal["active", "inactive", "blocked", "indeterminate"]
    mutation_performed: bool
    deactivation_id: RuntimeEvidenceIdentifier | None = None
    blocker: RuntimeEvidenceBlocker | None = None

    @field_validator("receipt_id", "discovery_receipt_id", "mechanism_id", "deactivation_id")
    @classmethod
    def ids_must_be_public_safe(cls, value: str | None) -> str | None:
        return None if value is None else _require_public_text(value, "activation observation identity")

    @model_validator(mode="after")
    def status_must_match_observation(self) -> ActivationObservation:
        self._validate_activation_blocker()
        if self.mutation_performed and self.deactivation_id is None:
            raise ValueError("mutating activation observation requires a deactivation identity")
        return self

    def _validate_activation_blocker(self) -> None:
        if self.status == "active" and self.blocker is not None:
            raise ValueError("active observation cannot contain a blocker")
        if self.status != "active" and self.blocker is None:
            raise ValueError("non-active observation requires a blocker")

    def validate_against_discovery(self, discovery: DiscoveryObservation) -> None:
        discovery = DiscoveryObservation.model_validate(discovery.model_dump(mode="json"))
        if discovery.status != "discovered":
            raise ValueError("activation observation requires a discovered candidate")
        if not _receipt_ref_matches(
            self.discovery_receipt_id, self.discovery_receipt_sha256, discovery.receipt_id, discovery
        ):
            raise ValueError("activation observation must bind the complete discovery observation")
        if not self._matches_candidate(discovery):
            raise ValueError("activation observation must bind the discovered candidate, version, and digest")
        if not self._matches_plan(discovery):
            raise ValueError("activation observation must bind the discovery plan and target")


class RuntimeOutcomeReceipt(_CandidateBoundRuntimeEvidence):
    """Adapter-supplied runtime observation; not an evaluation or usability claim."""

    schema_version: Literal["runtime-outcome/v1"] = "runtime-outcome/v1"
    receipt_id: ReceiptId
    lane: Literal["runtime_outcome"]
    activation_receipt_id: ReceiptId
    activation_receipt_sha256: Sha256
    invocation_id: RuntimeEvidenceIdentifier
    input_sha256: Sha256
    output_sha256: Sha256 | None = None
    duration_ms: int = Field(ge=0)
    status: Literal["completed", "failed", "blocked", "indeterminate"]
    provider_result_id: ReceiptId | None = None
    provider_result_sha256: Sha256 | None = None
    evaluation_receipt_id: ReceiptId | None = None
    evaluation_receipt_sha256: Sha256 | None = None
    mutation_performed: Literal[False] = False
    blocker: RuntimeEvidenceBlocker | None = None

    @field_validator(
        "receipt_id",
        "activation_receipt_id",
        "invocation_id",
        "provider_result_id",
        "evaluation_receipt_id",
    )
    @classmethod
    def ids_must_be_public_safe(cls, value: str | None) -> str | None:
        return None if value is None else _require_public_text(value, "runtime outcome identity")

    @model_validator(mode="after")
    def status_and_optional_refs_must_be_complete(self) -> RuntimeOutcomeReceipt:
        self._validate_completion()
        if (self.provider_result_id is None) != (self.provider_result_sha256 is None):
            raise ValueError("provider result reference id and digest must be supplied together")
        if (self.evaluation_receipt_id is None) != (self.evaluation_receipt_sha256 is None):
            raise ValueError("evaluation receipt reference id and digest must be supplied together")
        return self

    def _validate_completion(self) -> None:
        if self.status == "completed":
            if self.output_sha256 is None or self.blocker is not None:
                raise ValueError("completed runtime outcome requires output digest and no blocker")
        elif self.blocker is None:
            raise ValueError("non-completed runtime outcome requires a blocker")

    def validate_against_activation(self, activation: ActivationObservation) -> None:
        activation = ActivationObservation.model_validate(activation.model_dump(mode="json"))
        if activation.status != "active":
            raise ValueError("runtime outcome requires an active observation")
        if not _receipt_ref_matches(
            self.activation_receipt_id, self.activation_receipt_sha256, activation.receipt_id, activation
        ):
            raise ValueError("runtime outcome must bind the complete activation observation")
        if not self._matches_candidate(activation):
            raise ValueError("runtime outcome must bind the activated candidate, version, and digest")
        if not self._matches_plan(activation):
            raise ValueError("runtime outcome must bind the activation plan and target")

    def validate_against_provider_result(self, result: object) -> None:
        """Require the optional provider reference to bind one exact result."""

        from skills_sdk.models.provider_execution import ProviderExecutionResult

        if not isinstance(result, ProviderExecutionResult):
            raise ValueError("runtime outcome provider reference requires a provider execution result")
        result = ProviderExecutionResult.model_validate(result.model_dump(mode="json"))
        if self.provider_result_id != result.result_id or self.provider_result_sha256 != _model_sha256(result):
            raise ValueError("runtime outcome must bind the complete provider execution result")
        if self.candidate != result.candidate:
            raise ValueError("runtime outcome provider result must bind the same candidate")

    def validate_against_evaluation_receipt(self, receipt: object) -> None:
        """Require the optional evaluation reference to bind one exact receipt."""

        from skills_sdk.models.evaluation import EvaluationReceipt
        from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2

        if not isinstance(receipt, (EvaluationReceipt, EvaluationReceiptV2)):
            raise ValueError("runtime outcome evaluation reference requires an evaluation receipt")
        validated = type(receipt).model_validate(receipt.model_dump(mode="json"))
        if self.evaluation_receipt_id != validated.receipt_id or self.evaluation_receipt_sha256 != _model_sha256(
            validated
        ):
            raise ValueError("runtime outcome must bind the complete evaluation receipt")
        if self.candidate != validated.candidate:
            raise ValueError("runtime outcome evaluation receipt must bind the same candidate")
