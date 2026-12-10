"""Wheel-only content-review evidence and controlled offline callback proof."""

from __future__ import annotations

import asyncio
from collections import UserDict
from pathlib import Path
from typing import ClassVar, Never

from installed_content_review_workers import FixtureReviewer, _active_children, _assert_recovered
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import ContentReviewInput, execute_content_review
from skills_sdk.evaluation import content_review as review_module
from skills_sdk.models import ContentReviewAssessment, ContentReviewExecutionResult, ContentReviewResult
from skills_sdk.models.safety import PackageSafetyReviewer
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation import assess_content_review


class MetadataFailureReviewer(FixtureReviewer):
    @property
    def reviewer(self) -> PackageSafetyReviewer:
        raise RuntimeError("private metadata diagnostic")


class FailingAssessmentSerializer(ContentReviewAssessment):
    dump_error: ClassVar[type[Exception]] = RuntimeError

    def model_dump(self, **kwargs: object) -> dict[str, object]:
        raise self.dump_error("private serializer diagnostic")


class OrdinarySerializerError(Exception):
    """Caller-defined failure outside built-in exception families."""


class TypedReviewer(FixtureReviewer):
    def __init__(self, canonical: bool) -> None:
        self.canonical = canonical

    async def review(self, inputs: ContentReviewInput) -> object:
        model = ContentReviewAssessment if self.canonical else FailingAssessmentSerializer
        return model.model_validate(await super().review(inputs))


class NestedSerializerFailure(PackageSafetyReviewer):
    def model_dump(self, **kwargs: object) -> dict[str, object]:
        raise OSError("private nested serializer diagnostic")


class OrdinaryTransferFailure(Exception):
    """Caller-defined ordinary transfer failure."""


class CustomTransferFailureReviewer(FixtureReviewer):
    def __reduce_ex__(self, protocol: object, /) -> Never:
        raise OrdinaryTransferFailure("private transfer diagnostic")


class OversizedMetadataReviewer(FixtureReviewer):
    def __init__(self, marker: Path) -> None:
        self.marker = marker

    @property
    def reviewer(self) -> PackageSafetyReviewer:
        review_module._REVIEW_WIRE_LIMIT = 256
        return PackageSafetyReviewer(adapter_id="a" * 300, adapter_version_or_digest="1", method="static_analysis")

    async def review(self, inputs: ContentReviewInput) -> object:
        self.marker.write_text("invoked")
        return await super().review(inputs)


def _assert_contract_rejects(
    model: type[ContentReviewResult] | type[ContentReviewExecutionResult] | type[ContentReviewAssessment],
    schema: str,
    data: object,
) -> None:
    try:
        model.model_validate(data)
    except ValidationError:
        pass
    else:
        raise AssertionError("malformed content-review proof accepted")
    _assert_registry_rejects(schema, data)


def _assert_registry_rejects(schema: str, data: object) -> None:
    try:
        SchemaRegistry().validate(schema, data)
    except ContractError:
        pass
    else:
        raise AssertionError("malformed content-review proof accepted by registry")


def _assert_byte_text(root: Path, assessment: ContentReviewAssessment) -> None:
    malformed = assessment.model_dump(mode="python")
    malformed["items"][0]["rationale"] = b"Known fixture comparison completed."
    _assert_contract_rejects(ContentReviewAssessment, "content-review-assessment.v1", malformed)
    rejected = assess_content_review(root, source_revision="1" * 40, assessment=malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    malformed = assessment.model_dump(mode="python")
    forged = assessment.evidence[0].model_copy(update={"sha256": "invalid"})
    malformed["evidence"] = (item for item in (forged, *assessment.evidence[1:]))
    rejected = assess_content_review(root, source_revision="1" * 40, assessment=malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"


def _assert_host_boundary_recovery(root: Path, assessment: ContentReviewAssessment) -> None:
    malformed = assessment.model_dump(mode="json")
    malformed["reviewer"] = NestedSerializerFailure.model_validate(malformed["reviewer"])
    rejected = assess_content_review(root, source_revision="1" * 40, assessment=malformed)
    assert rejected.findings[0].code == "invalid_content_review"
    assert "private nested serializer" not in rejected.model_dump_json()
    _assert_host_transfer_rejections(root)
    _assert_recovered(root)


def _assert_host_transfer_rejections(root: Path) -> None:
    marker = root.parent / "metadata-callback"
    existing = _active_children()
    for adapter, code in (
        (CustomTransferFailureReviewer(), "unsupported_content_review_isolation"),
        (OversizedMetadataReviewer(marker), "content_review_output_limit"),
    ):
        result = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=adapter))
        assert result.findings[0].code == code and result.adapter_invoked is False
        assert "private transfer" not in result.model_dump_json() and not marker.exists()
        assert _active_children() == existing


def _assert_contract_boundaries(root: Path, assessment: ContentReviewAssessment) -> None:
    malformed = assessment.model_dump(mode="json")
    malformed["reviewer"] = assessment.reviewer.model_copy(update={"method": "invalid"})
    _assert_contract_rejects(ContentReviewAssessment, "content-review-assessment.v1", malformed)
    _assert_invalid_proof_flags()
    _assert_serialization_failures(root, assessment)
    recovered = _assert_metadata_and_worker_boundaries(root, assessment)
    _assert_new_receipt_invariants(root, assessment, recovered)


def _blocked_finding() -> SkillPackageFinding:
    return SkillPackageFinding(code="fixture_blocked", severity=ValidationSeverity.BLOCKER, message="Blocked fixture")


def _assert_invalid_proof_flags() -> None:
    blocked = {"candidate": None, "status": "blocked", "findings": [_blocked_finding().model_dump(mode="json")]}
    _assert_contract_rejects(ContentReviewResult, "content-review.v1", {**blocked, "promotion_authorized": 0})
    for invoked in ("false", True):
        _assert_contract_rejects(
            ContentReviewExecutionResult, "content-review-execution.v1", {**blocked, "adapter_invoked": invoked}
        )


def _assert_serialization_failures(root: Path, assessment: ContentReviewAssessment) -> None:
    for error in (RuntimeError, OSError, OrdinarySerializerError):
        FailingAssessmentSerializer.dump_error = error
        failing = FailingAssessmentSerializer.model_validate(assessment.model_dump(mode="json"))
        rejected = assess_content_review(root, source_revision="1" * 40, assessment=failing)
        assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
        assert "private serializer" not in rejected.model_dump_json()


def _assert_metadata_and_worker_boundaries(
    root: Path, assessment: ContentReviewAssessment
) -> ContentReviewExecutionResult:
    metadata = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=MetadataFailureReviewer()))
    assert metadata.findings[0].code == "invalid_content_review_adapter" and metadata.adapter_invoked is False
    assert "private metadata" not in metadata.model_dump_json()
    assert assess_content_review(root, source_revision="1" * 40, assessment=assessment).status == "pass"
    return _assert_typed_reviewer_recovery(root)


def _assert_typed_reviewer_recovery(root: Path) -> ContentReviewExecutionResult:
    rejected = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=TypedReviewer(False)))
    assert rejected.findings[0].code == "invalid_content_review" and rejected.adapter_invoked is True
    assert "private serializer" not in rejected.model_dump_json()
    assert (
        asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=TypedReviewer(True))).status
        == "pass"
    )
    recovered = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=FixtureReviewer()))
    assert recovered.status == "pass" and recovered.adapter_invoked is True
    return recovered


_BLOCKED_MODELS = (
    (ContentReviewResult, "content-review.v1"),
    (ContentReviewExecutionResult, "content-review-execution.v1"),
)


def _assert_new_receipt_invariants(
    root: Path, assessment: ContentReviewAssessment, execution: ContentReviewExecutionResult
) -> None:
    malformed = execution.model_dump(mode="json")
    malformed["status"] = "blocked"
    malformed["adapter_invoked"] = False
    blocker = _blocked_finding()
    malformed["findings"] = [blocker.model_dump(mode="json")]
    _assert_contract_rejects(ContentReviewExecutionResult, "content-review-execution.v1", malformed)
    for model, schema in _BLOCKED_MODELS:
        _assert_finding_invariants(model, schema, blocker)
    _assert_streaming_assessment_rejected(root, assessment)
    SchemaRegistry().validate("content-review-execution.v1", execution.model_dump(mode="json"))


def _assert_finding_invariants(
    model: type[ContentReviewResult] | type[ContentReviewExecutionResult], schema: str, blocker: SkillPackageFinding
) -> None:
    finding = blocker.model_dump(mode="json")
    warning_only: dict[str, object] = {
        "candidate": None,
        "status": "blocked",
        "findings": [{**finding, "severity": "warning"}],
    }
    _assert_contract_rejects(model, schema, warning_only)
    corrected = {**warning_only, "findings": [finding]}
    model.model_validate(corrected)
    SchemaRegistry().validate(schema, corrected)
    _assert_materialized_references(model, schema, corrected, blocker)


def _assert_materialized_references(
    model: type[ContentReviewResult] | type[ContentReviewExecutionResult],
    schema: str,
    corrected: dict[str, object],
    blocker: SkillPackageFinding,
) -> None:
    references = (value for value in (b"docs/a.md",))
    streaming_finding = {**blocker.model_dump(mode="python"), "evidence_refs": references}
    _assert_contract_rejects(model, schema, {**corrected, "findings": [streaming_finding]})
    assert list(references) == [b"docs/a.md"]
    for materialized in (["docs/a.md"], ("docs/a.md",)):
        ref_finding = {**blocker.model_dump(mode="python"), "evidence_refs": materialized}
        recovered = {**corrected, "findings": [ref_finding]}
        assert model.model_validate(recovered).findings[0].evidence_refs == ("docs/a.md",)
        SchemaRegistry().validate(schema, recovered)


def _assert_streaming_assessment_rejected(root: Path, assessment: ContentReviewAssessment) -> None:
    streaming = assessment.model_dump(mode="json")
    iterator = iter(streaming["items"])
    streaming["items"] = iterator
    _assert_contract_rejects(ContentReviewAssessment, "content-review-assessment.v1", streaming)
    rejected = assess_content_review(root, source_revision="1" * 40, assessment=streaming)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    assert list(iterator) == assessment.model_dump(mode="json")["items"]
    assert assess_content_review(root, source_revision="1" * 40, assessment=assessment).status == "pass"


def _assert_mapping_and_finding_recovery(root: Path, assessment: ContentReviewAssessment) -> None:
    malformed = assessment.model_dump(mode="json")
    malformed["candidate"] = UserDict(
        {**malformed["candidate"], "package_id": assessment.candidate.package_id.encode()}
    )
    _assert_contract_rejects(ContentReviewAssessment, "content-review-assessment.v1", malformed)
    rejected = assess_content_review(root, source_revision="1" * 40, assessment=malformed)
    assert rejected.status == "blocked" and rejected.findings[0].code == "invalid_content_review"
    for model, schema in _BLOCKED_MODELS:
        _assert_finding_code_recovery(model, schema, _blocked_finding())
    assert assess_content_review(root, source_revision="1" * 40, assessment=assessment).status == "pass"


def _assert_finding_code_recovery(
    model: type[ContentReviewResult] | type[ContentReviewExecutionResult], schema: str, finding: SkillPackageFinding
) -> None:
    payload = {"candidate": None, "status": "blocked", "findings": (finding.model_copy(update={"code": "INVALID"}),)}
    _assert_contract_rejects(model, schema, payload)
    corrected = {**payload, "findings": (finding,)}
    model.model_validate(corrected)
    SchemaRegistry().validate(schema, model.model_validate(corrected).model_dump(mode="json"))
