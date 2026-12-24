"""In-process Stage 1 inputs, verifier evidence and quality handoffs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import AfterValidator, AwareDatetime, ConfigDict, Field, StrictBool, StringConstraints

from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.content_review import ContentReviewAssessment
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.inventory import NonEmptyText, PortablePath, RightsStatus, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin_presentation import PluginPresentationRequest
from skills_sdk.models.plugin_quality import PluginQualityRequest
from skills_sdk.models.quality_workflow import LocalCheckRequestV2, LocalQualityPolicy

type IntakeIntent = Literal["create", "update", "external-check"]
type IntakeGate = Literal["A", "B", "C", "D", "E", "F", "G", "H"]


def _portable_path(value: str) -> str:
    return require_portable_relative_path(value).as_posix()


_StageOnePath = Annotated[PortablePath, AfterValidator(_portable_path)]
_OpaqueVersion = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, max_length=256)]


class _StageOneModel(_ContractModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")


class StageOneChild(_StageOneModel):
    """Pin one immediate child and its repository-backed context."""

    path: _StageOnePath
    candidate: PackageCandidateIdentity
    intake: SkillPackageIntakeContext


class StageOneBaseline(_StageOneModel):
    """Keep local directory access separate from portable baseline identity."""

    root: Path
    candidate: PackageCandidateIdentity


class StageOneRequest(_StageOneModel):
    """Prepared source, capture pins and caller-supplied quality inputs."""

    root: Path
    intent: IntakeIntent
    kind: Literal["skill", "plugin"]
    source_family: Literal["repository", "saved-release", "recovery-archive"] = "repository"
    candidate: PackageCandidateIdentity
    intake: SkillPackageIntakeContext
    mode_manifest_sha256: Sha256 | None = None
    children: tuple[StageOneChild, ...] = Field(default=(), max_length=128)
    baseline: StageOneBaseline | None = None
    skill_policy: LocalQualityPolicy = Field(default_factory=LocalQualityPolicy)
    quality_request: object = None
    assessment: object = None
    assessments: object = None
    presentation_request: object = None


class StageOneSubject(_StageOneModel):
    """A captured subject and its file coverage, relative to the selected root."""

    repository: NonEmptyText
    source_path: _StageOnePath
    child_path: _StageOnePath | None = None
    candidate: PackageCandidateIdentity
    requested_owner: NonEmptyText
    requested_rights: RightsStatus
    files: tuple[_StageOnePath, ...]


class StageOneBinding(_StageOneModel):
    """Bind a verifier view to the route and its observed inputs."""

    intent: IntakeIntent
    candidate: PackageCandidateIdentity
    mode_manifest_sha256: Sha256 | None = None
    baseline: PackageCandidateIdentity | None = None
    baseline_mode_manifest_sha256: Sha256 | None = None


class StageOneSelection(_StageOneModel):
    """Immutable root and ordered children passed to the configured verifier."""

    binding: StageOneBinding
    subjects: tuple[StageOneSubject, ...] = Field(min_length=1, max_length=129)


class StageOneRight(_StageOneModel):
    """A verified rights claim for one captured path and the selected intent."""

    path: _StageOnePath
    permits_check: StrictBool
    reference: _StageOnePath
    rights_holder: NonEmptyText | None = None


class StageOneOwnerRecord(_StageOneModel):
    """Current record from the trusted owner history."""

    owner: NonEmptyText
    version: _OpaqueVersion
    previous_version: _OpaqueVersion | None = None
    decision_ref: _StageOnePath | None = None


class StageOneOwnershipDecision(_StageOneModel):
    """A verified prior-record decision, with its original attempt binding."""

    binding: StageOneBinding
    subject: StageOneSubject
    prior_owner: NonEmptyText
    prior_version: _OpaqueVersion
    proposed_owner: NonEmptyText
    issuer: NonEmptyText
    issuer_delegated: StrictBool = False
    approved: StrictBool
    expires_at: AwareDatetime
    reference: _StageOnePath


class StageOneOwnerClaim(_StageOneModel):
    """An additional claim about another subject in the same repository."""

    source_path: _StageOnePath
    owner: NonEmptyText
    reference: _StageOnePath


class StageOneSubjectEvidence(_StageOneModel):
    """Verifier assertions for one subject in the view, including root attestation."""

    subject: StageOneSubject
    owner_record: StageOneOwnerRecord
    identity_confirmed: StrictBool
    provenance_confirmed: StrictBool
    attester: NonEmptyText
    attester_delegated: StrictBool = False
    attestation_ref: _StageOnePath
    rights: tuple[StageOneRight, ...]
    verified_rights: RightsStatus
    claimed_owner: NonEmptyText
    owner_claims: tuple[StageOneOwnerClaim, ...] = ()
    decision: StageOneOwnershipDecision | None = None


class StageOneEvidenceView(_StageOneModel):
    """Immutable evidence used by both admission gates in a single attempt."""

    binding: StageOneBinding
    version: _OpaqueVersion
    evaluated_at: AwareDatetime
    subjects: tuple[StageOneSubjectEvidence, ...] = Field(min_length=1, max_length=129)


class StageOneEvidenceConfirmation(_StageOneModel):
    """The verifier's current view and validity at the instant of confirmation."""

    current_version: _OpaqueVersion
    confirmed_at: AwareDatetime
    valid: StrictBool
    reason: Literal["changed", "revoked", "expired", "unavailable"] | None = None


class StageOneEvidenceVerifier(Protocol):
    """Operator-provided verifier. Unavailable evidence can be reported as None."""

    def open_view(self, selection: StageOneSelection) -> StageOneEvidenceView | None:
        """Authenticate and supply an immutable view for this exact selection."""

    def confirm(self, selection: StageOneSelection, version: str) -> StageOneEvidenceConfirmation | None:
        """Check current revision and validity for this selection and version."""


@dataclass(frozen=True, slots=True)
class StageOneSkillHandoff:
    """Arguments for check_local_quality."""

    root: Path
    request: LocalCheckRequestV2
    assessment: ContentReviewAssessment
    baseline_root: Path | None
    command: Literal["check-quality"] = "check-quality"


@dataclass(frozen=True, slots=True)
class StageOnePluginHandoff:
    """Arguments for check_plugin_quality."""

    root: Path
    request: PluginQualityRequest
    assessment_items: tuple[tuple[str, ContentReviewAssessment], ...]
    presentation_request: PluginPresentationRequest
    command: Literal["check-plugin-quality"] = "check-plugin-quality"
    baseline_root: Path | None = None

    @property
    def assessments(self) -> dict[str, ContentReviewAssessment]:
        """Return the concrete mapping required by the plugin consumer."""
        return dict(self.assessment_items)


type StageOneHandoff = StageOneSkillHandoff | StageOnePluginHandoff


@dataclass(frozen=True, slots=True)
class StageOneBlocked:
    """First failed gate and any retained portable evidence references."""

    gate: IntakeGate
    code: str
    evidence_refs: tuple[str, ...] = ()
    candidate: PackageCandidateIdentity | None = None
    evidence_version: str | None = None
    status: Literal["blocked"] = "blocked"


@dataclass(frozen=True, slots=True)
class StageOneNeedsOwnerDecision:
    """Subjects on hold in this attempt, in root-first capture order."""

    selection: StageOneSelection
    evidence: StageOneEvidenceView
    pending: tuple[StageOneSubjectEvidence, ...]
    status: Literal["needs_owner_decision"] = "needs_owner_decision"


@dataclass(frozen=True, slots=True)
class StageOneReady:
    """Locally admissible handoff with its time-bounded observed evidence."""

    selection: StageOneSelection
    evidence: StageOneEvidenceView
    confirmed_at: datetime
    handoff: StageOneHandoff
    status: Literal["ready"] = "ready"


type StageOneResult = StageOneBlocked | StageOneNeedsOwnerDecision | StageOneReady
