"""Judge evidence for one selected behavioral evaluation case."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import Field, field_validator
from pydantic_core import PydanticSerializationError

from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.safety import _public_text_is_redaction_safe


class SelectedCaseJudgeEvidence(_ContractModel):
    """Digest-bound semantic judgment supplied by an external judge adapter."""

    schema_version: Literal["selected-case-judge-evidence/v1"] = "selected-case-judge-evidence/v1"
    candidate: PackageCandidateIdentity
    scenario_set_id: NonEmptyText
    case_id: NonEmptyText
    provider: ProviderIdentityV2
    output_sha256: Sha256
    assertion_contract_sha256: Sha256
    judge: ProviderIdentityV2
    satisfied_assertion_ids: tuple[NonEmptyText, ...] = ()
    evidence_refs: tuple[PortablePath, ...] = Field(min_length=1)
    judge_result_sha256: Sha256
    credentials_included: Literal[False] = False
    raw_output_included: Literal[False] = False
    mutation_performed: Literal[False] = False

    @field_validator("candidate", mode="before")
    @classmethod
    def candidate_id_must_be_public(cls: type[SelectedCaseJudgeEvidence], value: object) -> object:
        """Revalidate the candidate and require a public package identifier."""
        if isinstance(value, PackageCandidateIdentity):
            value = _dump_for_revalidation(value, "selected-case judge candidate failed revalidation")
        if isinstance(value, Mapping):
            return _public_candidate(dict(value))
        return value

    @field_validator("provider", "judge", mode="before")
    @classmethod
    def provider_identities_must_be_valid(cls: type[SelectedCaseJudgeEvidence], value: object) -> object:
        if isinstance(value, ProviderIdentityV2):
            value = _dump_for_revalidation(value, "selected-case judge provider identity failed revalidation")
        identity = ProviderIdentityV2.model_validate(value)
        if not _provider_identity_is_public(identity):
            raise ValueError("selected-case judge provider identity contains credential-shaped values")
        return identity

    @field_validator("scenario_set_id", "case_id", "satisfied_assertion_ids", mode="before")
    @classmethod
    def identity_fields_must_already_be_normalized(cls, value: object) -> object:
        """Require selected-case identities to be normalized public strings."""
        values = value if isinstance(value, (list, tuple)) else (value,)
        if any(map(_has_surrounding_space, values)):
            raise ValueError("selected-case judge identity fields must already be normalized")
        if any(map(_unsafe_public_text, values)):
            raise ValueError("selected-case judge identity fields must not contain credential-shaped values")
        return value

    @field_validator("output_sha256", "assertion_contract_sha256", "judge_result_sha256", mode="before")
    @classmethod
    def digests_must_already_be_normalized(cls, value: object) -> object:
        """Require judge digests without surrounding whitespace."""
        if _has_surrounding_space(value):
            raise ValueError("selected-case judge digests must already be normalized")
        return value

    @field_validator("credentials_included", "raw_output_included", "mutation_performed", mode="before")
    @classmethod
    def false_claims_must_be_json_booleans(cls, value: object) -> object:
        """Reject truthy coercions for judge-owned false-only claims."""
        if type(value) is not bool:
            raise ValueError("selected-case judge false-only claims must be JSON booleans")
        return value

    @field_validator("satisfied_assertion_ids")
    @classmethod
    def assertion_ids_must_be_unique(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Require unique satisfied assertion identifiers."""
        if len(values) != len(set(values)):
            raise ValueError("selected-case judge assertion ids must be unique")
        if any(value != value.strip() or not _public_text_is_redaction_safe(value) for value in values):
            raise ValueError("selected-case judge assertion ids must be normalized public strings")
        return values

    @field_validator("evidence_refs")
    @classmethod
    def evidence_refs_must_be_unique_and_portable(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Require unique portable evidence references without credentials."""
        if len(values) != len(set(values)):
            raise ValueError("selected-case judge evidence refs must be unique")
        for value in values:
            _require_public_evidence_ref(value)
        return values


def _require_public_evidence_ref(value: str) -> None:
    require_portable_relative_path(value)
    if not _public_text_is_redaction_safe(value):
        raise ValueError("selected-case judge evidence refs must not contain credential-shaped values")


def _dump_for_revalidation(model: PackageCandidateIdentity | ProviderIdentityV2, message: str) -> dict[str, object]:
    try:
        return model.model_dump(mode="json")
    except PydanticSerializationError:
        raise ValueError(message) from None


def _public_candidate(raw: dict[object, object]) -> PackageCandidateIdentity:
    candidate_fields = ("package_id", "source_revision", "content_sha256")
    if any(_has_surrounding_space(raw.get(field)) for field in candidate_fields):
        raise ValueError("selected-case judge candidate fields must already be normalized")
    _require_public_package_id(raw.get("package_id"))
    candidate = PackageCandidateIdentity.model_validate(raw)
    _require_public_package_id(candidate.package_id)
    return candidate


def _require_public_package_id(package_id: object) -> None:
    if _unsafe_public_text(package_id):
        raise ValueError("selected-case judge candidate id must not contain credential-shaped values")


def _provider_identity_is_public(identity: ProviderIdentityV2) -> bool:
    names = (
        identity.provider_id,
        identity.model_id,
        identity.version_or_digest,
        identity.adapter_id,
        identity.adapter_version_or_digest,
    )
    return all(map(_public_text_is_redaction_safe, names))


def _has_surrounding_space(value: object) -> bool:
    return isinstance(value, str) and value != value.strip()


def _unsafe_public_text(value: object) -> bool:
    return isinstance(value, str) and not _public_text_is_redaction_safe(value)


__all__ = ["SelectedCaseJudgeEvidence"]
