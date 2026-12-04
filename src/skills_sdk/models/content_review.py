"""Candidate-bound, supplied description and reference review evidence."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from operator import attrgetter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticSerializationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import NonEmptyText, PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.safety import (
    PackageSafetyEvidenceReference,
    PackageSafetyReviewer,
    SafetyEvidenceId,
    _public_text_is_redaction_safe,
)
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity

CONTENT_REVIEW_ASSESSMENT_MAX_BYTES = 8_388_608


def _reject_byte_strings(value: object) -> None:
    pending = [value]
    visited: set[int] = set()
    while pending:
        item = pending.pop()
        if isinstance(item, (bytes, bytearray, memoryview)):
            raise ValueError("review input requires JSON text, not byte strings")
        if id(item) in visited:
            continue
        if isinstance(item, (BaseModel, Mapping, list, tuple)):
            visited.add(id(item))
        pending.extend(_review_members(item))


def _review_members(item: object) -> Iterator[object]:
    if isinstance(item, BaseModel):
        yield _canonical_review_model_input(item)
    elif isinstance(item, Mapping):
        yield from item.keys()
        yield from item.values()
    elif isinstance(item, (list, tuple)):
        yield from item


def _canonical_review_model_input(item: BaseModel) -> dict[str, object]:
    if type(item) not in _REVIEW_MODELS:
        raise ValueError("review input requires canonical nested contract models")
    return item.model_dump(mode="python", warnings="error")


def _normalize_review_findings(value: list[object] | tuple[object, ...]) -> tuple[object, ...]:
    try:
        return tuple(map(_serialize_finding, value))
    except PydanticSerializationError:
        raise ValueError("review findings failed revalidation") from None


def _serialize_finding(item: object) -> object:
    if isinstance(item, SkillPackageFinding):
        return item.model_dump(mode="python", warnings="error")
    return item


def _validate_finding_refs(finding: object) -> None:
    if isinstance(finding, Mapping) and not isinstance(finding.get("evidence_refs", ()), (list, tuple)):
        raise ValueError("review finding evidence refs require list or tuple containers")


def _has_blocker(findings: tuple[SkillPackageFinding, ...]) -> bool:
    return any(item.severity == ValidationSeverity.BLOCKER for item in findings)


class _ReviewModel(_ContractModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    @field_validator("items", "findings", "evidence_ids", mode="before", check_fields=False)
    @classmethod
    def collections_are_materialized(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            raise ValueError("review collections require list or tuple containers")
        return value

    @model_validator(mode="before")
    @classmethod
    def input_has_no_byte_strings(cls, value: object) -> object:
        """Reject non-JSON text before nested contracts can coerce it."""
        _reject_byte_strings(value)
        return value

    @field_validator("findings", mode="before", check_fields=False)
    @classmethod
    def nested_findings_are_revalidated(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            raise ValueError("review findings require list or tuple containers")
        normalized = _normalize_review_findings(value)
        for finding in normalized:
            _validate_finding_refs(finding)
        return normalized

    @field_validator(
        "semantic_review_executed",
        "promotion_authorized",
        "network_used",
        "mutation_performed",
        "adapter_invoked",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def proof_flags_are_exact_booleans(cls, value: object) -> bool:
        if type(value) is not bool:
            raise ValueError("review proof flags require exact booleans")
        return value

    @field_validator("reviewer", mode="before", check_fields=False)
    @classmethod
    def nested_reviewer_is_revalidated(cls, value: object) -> object:
        if isinstance(value, PackageSafetyReviewer):
            try:
                return value.model_dump(mode="python", warnings="error")
            except PydanticSerializationError:
                raise ValueError("reviewer failed revalidation") from None
        return value


class ContentReviewItem(_ReviewModel):
    """One review disposition, not an SDK-generated semantic judgement."""

    dimension: Literal["description", "progressive_disclosure", "reference"]
    path: PortablePath
    status: Literal["clear", "finding", "gap"]
    rationale: NonEmptyText
    evidence_ids: tuple[SafetyEvidenceId, ...] = ()
    owner: NonEmptyText | None = None

    @field_validator("path")
    @classmethod
    def path_is_safe(cls, value: str) -> str:
        require_portable_relative_path(value)
        if not _public_text_is_redaction_safe(value):
            raise ValueError("review paths must be redaction-safe")
        return value

    @field_validator("evidence_ids")
    @classmethod
    def evidence_ids_are_safe(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not _public_text_is_redaction_safe(value) for value in values):
            raise ValueError("review evidence ids must be redaction-safe")
        return values

    @field_validator("rationale", "owner")
    @classmethod
    def public_text_is_safe(cls, value: str | None) -> str | None:
        if value is not None and not _public_text_is_redaction_safe(value):
            raise ValueError("review text must be redaction-safe")
        return value

    @model_validator(mode="after")
    def disposition_has_evidence_or_owner(self) -> ContentReviewItem:
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("review evidence ids must be unique")
        self._validate_disposition()
        self._validate_dimension_path()
        return self

    def _validate_disposition(self) -> None:
        if self.status == "gap":
            if self.owner is None:
                raise ValueError("review gaps require an owner")
        elif not self.evidence_ids:
            raise ValueError("completed review dispositions require evidence")

    def _validate_dimension_path(self) -> None:
        if self.dimension != "reference" and self.path != "SKILL.md":
            raise ValueError("entrypoint review dimensions target SKILL.md")
        if self.dimension == "reference" and not self.path.startswith("references/"):
            raise ValueError("reference review targets a package reference")


class ContentReviewAssessment(_ReviewModel):
    """Closed supplied assessment; its claims still belong to its reviewer."""

    model_config = ConfigDict(json_schema_extra={"x-max-normalized-json-bytes": CONTENT_REVIEW_ASSESSMENT_MAX_BYTES})

    schema_version: Literal["content-review-assessment/v1"] = "content-review-assessment/v1"
    candidate: PackageCandidateIdentity
    reviewer: PackageSafetyReviewer
    evidence: tuple[PackageSafetyEvidenceReference, ...] = Field(min_length=1)
    items: tuple[ContentReviewItem, ...] = Field(min_length=2)

    @model_validator(mode="after")
    def normalized_assessment_is_bounded(self) -> ContentReviewAssessment:
        if len(self.model_dump_json().encode("utf-8")) > CONTENT_REVIEW_ASSESSMENT_MAX_BYTES:
            raise ValueError("normalized review assessment exceeds eight MiB")
        return self

    @field_validator("evidence", mode="before")
    @classmethod
    def nested_evidence_is_revalidated(cls, value: object) -> object:
        if not isinstance(value, (tuple, list)):
            raise ValueError("review evidence must be a list or tuple")
        try:
            return tuple(
                item.model_dump(mode="python", warnings="error")
                if isinstance(item, PackageSafetyEvidenceReference)
                else item
                for item in value
            )
        except PydanticSerializationError:
            raise ValueError("review evidence failed revalidation") from None

    @model_validator(mode="after")
    def review_has_closed_coverage(self) -> ContentReviewAssessment:
        ids = tuple(map(attrgetter("evidence_id"), self.evidence))
        _validate_review_coverage(ids, self.items)
        evidence_paths = {item.evidence_id: item.ref for item in self.evidence}
        _validate_evidence_paths(self.items, evidence_paths)
        return self


def _validate_review_coverage(ids: tuple[str, ...], items: tuple[ContentReviewItem, ...]) -> None:
    keys = _reviewed_paths(items)
    if len(ids) != len(set(ids)) or len(keys) != len(set(keys)):
        raise ValueError("review evidence and dimension-path pairs must be unique")
    if not {("description", "SKILL.md"), ("progressive_disclosure", "SKILL.md")}.issubset(keys):
        raise ValueError("review must cover description and progressive disclosure")
    if _used_evidence(items) != set(ids):
        raise ValueError("every review evidence id must be declared and used")


def _reviewed_paths(items: tuple[ContentReviewItem, ...]) -> list[tuple[str, str]]:
    return [(item.dimension, item.path) for item in items]


def _used_evidence(items: tuple[ContentReviewItem, ...]) -> set[str]:
    return {evidence_id for item in items for evidence_id in item.evidence_ids}


def _validate_evidence_paths(items: tuple[ContentReviewItem, ...], evidence_paths: Mapping[str, str]) -> None:
    for item in items:
        if item.status != "gap" and item.path not in {evidence_paths[key] for key in item.evidence_ids}:
            raise ValueError("completed dispositions require evidence for their own path")


class ContentReviewResult(_ReviewModel):
    """Result of binding supplied review evidence to the current package."""

    schema_version: Literal["content-review/v1"] = "content-review/v1"
    candidate: PackageCandidateIdentity | None
    status: Literal["pass", "blocked"]
    assessment: ContentReviewAssessment | None = None
    findings: tuple[SkillPackageFinding, ...] = ()
    semantic_review_executed: Literal[False] = False
    promotion_authorized: Literal[False] = False
    network_used: Literal[False] = False
    mutation_performed: Literal[False] = False

    @model_validator(mode="after")
    def result_matches_supplied_review(self) -> ContentReviewResult:
        if self.assessment is not None:
            ContentReviewAssessment.model_validate(self.assessment.model_dump(mode="json", warnings="error"))
        if self.status == "pass":
            self._validate_passing_result()
        elif not _has_blocker(self.findings):
            raise ValueError("blocked review requires a blocker-severity finding")
        return self

    def _validate_passing_result(self) -> None:
        if self.findings or self.assessment is None or self.candidate != self.assessment.candidate:
            raise ValueError("passing review requires matching assessment and no findings")
        if not _assessment_is_clear(self.assessment):
            raise ValueError("passing review cannot retain findings or gaps")


def _assessment_is_clear(assessment: ContentReviewAssessment) -> bool:
    return all(item.status == "clear" for item in assessment.items)


class ContentReviewExecutionResult(_ReviewModel):
    """Observed local callback invocation, separate from semantic truth."""

    schema_version: Literal["content-review-execution/v1"] = "content-review-execution/v1"
    candidate: PackageCandidateIdentity | None
    status: Literal["pass", "blocked"]
    adapter_invoked: bool = False
    reviewer: PackageSafetyReviewer | None = None
    review: ContentReviewResult | None = None
    assessment_sha256: Sha256 | None = None
    findings: tuple[SkillPackageFinding, ...] = ()
    promotion_authorized: Literal[False] = False

    @model_validator(mode="after")
    def execution_matches_observed_review(self) -> ContentReviewExecutionResult:
        self._validate_invocation()
        assessment = _revalidate_returned_review(self.review)
        self._bind_returned_assessment(assessment)
        if self.status == "pass":
            self._validate_passing_execution()
        elif not _has_blocker(self.findings):
            raise ValueError("blocked execution requires a blocker-severity finding")
        return self

    def _validate_invocation(self) -> None:
        if self.adapter_invoked:
            self._validate_invocation_identity()
        elif self.review is not None or self.assessment_sha256 is not None:
            raise ValueError("returned review evidence requires observed invocation")

    def _validate_invocation_identity(self) -> None:
        if self.candidate is None or self.reviewer is None:
            raise ValueError("adapter invocation requires candidate and reviewer binding")

    def _bind_returned_assessment(self, assessment: ContentReviewAssessment | None) -> None:
        expected = _assessment_digest(assessment)
        if self.assessment_sha256 != expected:
            raise ValueError("execution must bind the returned assessment digest")
        if self.status == "pass" and assessment is not None and self.reviewer != assessment.reviewer:
            raise ValueError("execution reviewer must match the returned assessment")

    def _validate_passing_execution(self) -> None:
        if not self.adapter_invoked or self.findings:
            raise ValueError("passing execution requires an invoked adapter and passing review")
        review = _require_passing_review(self.review)
        if self.candidate != review.candidate:
            raise ValueError("passing execution must bind the reviewed candidate")


def _assessment_digest(assessment: ContentReviewAssessment | None) -> str | None:
    if assessment is None:
        return None
    return canonical_json_sha256(assessment.model_dump(mode="json"))


def _require_passing_review(review: ContentReviewResult | None) -> ContentReviewResult:
    if review is None or review.status != "pass":
        raise ValueError("passing execution requires an invoked adapter and passing review")
    return review


def _revalidate_returned_review(review: ContentReviewResult | None) -> ContentReviewAssessment | None:
    if review is None:
        return None
    ContentReviewResult.model_validate(review.model_dump(mode="json", warnings="error"))
    return review.assessment


_REVIEW_MODELS = frozenset(
    {
        PackageCandidateIdentity,
        PackageSafetyReviewer,
        PackageSafetyEvidenceReference,
        SkillPackageFinding,
        ContentReviewItem,
        ContentReviewAssessment,
        ContentReviewResult,
        ContentReviewExecutionResult,
    }
)


__all__ = [
    "CONTENT_REVIEW_ASSESSMENT_MAX_BYTES",
    "ContentReviewAssessment",
    "ContentReviewExecutionResult",
    "ContentReviewItem",
    "ContentReviewResult",
]
