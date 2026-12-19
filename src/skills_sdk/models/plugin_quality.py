"""Whole-plugin binding for the existing local skill-quality workflow."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from skills_sdk.models.intake import SkillPackageIntakeContextV2
from skills_sdk.models.inventory import PortablePath, Sha256, _ContractModel, _literal_field, _model_field
from skills_sdk.models.package import ArchiveSourceSnapshot, PackageCandidateIdentity, SavedReleaseSnapshot
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.plugin import PluginPackageValidation, PluginSkillBinding
from skills_sdk.models.plugin_presentation import PluginPresentationCheck
from skills_sdk.models.plugin_quality_bindings import (
    _SUCCESS_EVIDENCE,
    _bind_children,
    _check_presentation_revision,
    _has_mcp,
    _plugin_quality_capture_policy,
    _require_blocker_stage,
    _require_success,
)
from skills_sdk.models.plugin_quality_bindings import (
    supported_quality_root as supported_quality_root,
)
from skills_sdk.models.plugin_quality_envelope import (
    _envelope_is_safe,
    _reject_excess_children,
    _reject_padded_identity,
)
from skills_sdk.models.plugin_quality_envelope import (
    bounded_json_size as bounded_json_size,
)
from skills_sdk.models.quality_workflow import (
    LocalCheckRequestV2,
    LocalCheckRequestV3,
    LocalCheckRequestV4,
    LocalCheckResultV2,
    LocalCheckResultV3,
    LocalCheckResultV4,
    _revalidate_quality_input,
)

_PluginQualityRequestVersions = Literal[
    "plugin-quality-request/v1", "plugin-quality-request/v2", "plugin-quality-request/v3", "plugin-quality-request/v4"
]
_PluginQualityResultVersions = Literal[
    "plugin-quality/v1", "plugin-quality/v2", "plugin-quality/v3", "plugin-quality/v4"
]

PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES = 32 * 1_048_576
"""Aggregate supplied-assessment budget: four maximum-sized content-review assessments."""

PLUGIN_QUALITY_REQUEST_MAX_BYTES = 1_048_576
PLUGIN_QUALITY_RESULT_MAX_BYTES = 64 * 1_048_576

_RESULT_SCHEMA_EXTRA: dict[str, JsonValue] = {
    "if": {"properties": {"status": {"const": "local_checks_passed"}}, "required": ["status"]},
    "then": {
        "required": [*_SUCCESS_EVIDENCE],
        "properties": {
            "request": {"type": "object"},
            "initial_capture": {"type": "object"},
            "final_capture": {"type": "object"},
            "presentation": {"type": "object"},
            "children": {"minItems": 1},
            "blocker": {"type": "null"},
        },
    },
    "else": {"required": ["blocker"], "properties": {"blocker": {"type": "object"}}},
}


def _public_envelope_is_safe(value: object) -> bool:
    """Screen retained keys and text after charging the configured envelope budget."""
    return _envelope_is_safe(value, PLUGIN_QUALITY_RESULT_MAX_BYTES)


def _canonical_quality_request(value: object) -> object:
    _reject_excess_children(value)
    bounded_json_size(value, PLUGIN_QUALITY_REQUEST_MAX_BYTES)
    if not _public_envelope_is_safe(value):
        raise ValueError("plugin quality request text must be redaction-safe")
    normalized = _revalidate_quality_input(value)
    _reject_padded_identity(normalized)
    return normalized


_SourceSnapshot = SavedReleaseSnapshot | ArchiveSourceSnapshot


class PluginQualityChild(_ContractModel):
    """One explicit skill request in root-capture order."""

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    path: PortablePath = Field(json_schema_extra={"allOf": [{"pattern": "^skills/[^/]+$"}]})
    request: LocalCheckRequestV2

    @model_validator(mode="after")
    def supported_child(self) -> Self:
        """Keep this first composition create/external-check only."""
        PluginSkillBinding.direct_skill(self.path)
        if self.request.intent == "update" or self.request.content_review_mode != "supplied":
            raise ValueError("plugin quality requires create/external-check and supplied review")
        if not _public_envelope_is_safe(self):
            raise ValueError("plugin quality child request text must be redaction-safe")
        return self


class PluginQualityRequest(_ContractModel):
    """Expected complete content, modes and exact child requests."""

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    schema_version: Annotated[_PluginQualityRequestVersions, _literal_field("plugin-quality-request/v1")] = (
        "plugin-quality-request/v1"
    )
    candidate: PackageCandidateIdentity
    mode_manifest_sha256: Sha256
    children: tuple[PluginQualityChild, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def canonical_inputs(cls, value: object) -> object:
        """Reuse bounded revalidation of nested local-quality evidence."""
        return _canonical_quality_request(value)

    @model_validator(mode="after")
    def child_order(self) -> Self:
        """Reject duplicate, unordered or foreign-revision requests."""
        bounded_json_size(self, PLUGIN_QUALITY_REQUEST_MAX_BYTES)
        paths = tuple(child.path for child in self.children)
        if paths != tuple(sorted(set(paths))):
            raise ValueError("plugin quality children must be sorted and unique")
        if any(child.request.candidate.source_revision != self.candidate.source_revision for child in self.children):
            raise ValueError("plugin quality children must share the root revision")
        return self


def _capture_metadata_is_safe(capture: PluginPackageValidation) -> bool:
    """Keep retained free-form manifest fields within the public-text boundary."""
    return _public_envelope_is_safe(capture)


def _child_metadata_is_safe(child: LocalCheckResultV2) -> bool:
    """Cover initial stage, intake and final child captures in the retained result."""
    return _public_envelope_is_safe(child)


def _presentation_metadata_is_safe(presentation: PluginPresentationCheck) -> bool:
    """Screen both image and copy approval reference text before composition retention."""
    return _public_envelope_is_safe(presentation)


class PluginQualityResult(_ContractModel):
    """Local composition evidence; never an independent approval or release."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, revalidate_instances="always", json_schema_extra=_RESULT_SCHEMA_EXTRA
    )
    schema_version: Annotated[_PluginQualityResultVersions, _literal_field("plugin-quality/v1")] = "plugin-quality/v1"
    status: Literal["local_checks_passed", "blocked"]
    request: PluginQualityRequest | None = None
    initial_capture: PluginPackageValidation | None = None
    children: tuple[LocalCheckResultV2, ...] = Field(default=(), max_length=128)
    presentation: PluginPresentationCheck | None = None
    final_capture: PluginPackageValidation | None = None
    blocker: PackageReceiptBlocker | None = None
    mutation_performed: Literal[False] = False
    evaluation_executed: Literal[False] = False
    execution_authorized: Literal[False] = False
    release_ready: Literal[False] = False

    @model_validator(mode="before")
    @classmethod
    def canonical_inputs(cls, value: object) -> object:
        """Revalidate typed envelopes rather than trusting copied instances."""
        _reject_excess_children(value)
        data = value.__dict__ if isinstance(value, BaseModel) else value
        if isinstance(data, Mapping):
            _reject_excess_children(data.get("request"))
        if not _public_envelope_is_safe(value):
            raise ValueError("plugin quality retained text or envelope budget is unsafe")
        normalized = _revalidate_quality_input(value)
        _reject_padded_identity(normalized)
        _require_false_authority_flags(normalized)
        return normalized

    @model_validator(mode="after")
    def binds_complete_plugin(self) -> Self:
        """Require complete root and child evidence for any successful result."""
        bounded_json_size(self, PLUGIN_QUALITY_RESULT_MAX_BYTES)
        _verify_retained_metadata(self)
        if (self.status == "blocked") != (self.blocker is not None):
            raise ValueError("plugin quality status requires its blocker")
        _check_presentation_revision(self)
        if self.children:
            _bind_children(self)
            self._bound_assessments()
        if self.status == "local_checks_passed":
            _require_success(self)
        else:
            self._check_blocker()
        return self

    def _check_blocker(self) -> None:
        _require_blocker_stage(self)

    def _bound_assessments(self) -> None:
        """Reapply the aggregate budget to the normalized assessments this envelope retains."""
        assert self.request is not None
        retained = _retained_assessments(self.request.children, self.children)
        try:
            bounded_json_size(retained, PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES)
        except (ValueError, RecursionError) as error:
            raise ValueError("retained assessments exceed the aggregate evidence budget") from error


def _retained_assessments(
    requested: tuple[PluginQualityChild, ...], results: tuple[LocalCheckResultV2, ...]
) -> dict[str, object]:
    retained: dict[str, object] = {}
    for expected, result in zip(requested, results, strict=False):
        for stage in result.stages:
            assessment = getattr(stage.receipt, "assessment", None)
            if stage.name == "content-review" and assessment is not None:
                retained[expected.path] = assessment.model_dump(mode="json")
    return retained


def _verify_retained_metadata(result: PluginQualityResult) -> None:
    if not _safe_child_and_presentation_text(result):
        raise ValueError("plugin quality retained child and presentation metadata must be redaction-safe")
    if not all(map(_safe_optional_capture, (result.initial_capture, result.final_capture))):
        raise ValueError("plugin quality captured metadata must be redaction-safe")


def _safe_child_and_presentation_text(result: PluginQualityResult) -> bool:
    if not all(map(_child_metadata_is_safe, result.children)):
        return False
    return result.presentation is None or _presentation_metadata_is_safe(result.presentation)


def _safe_optional_capture(capture: PluginPackageValidation | None) -> bool:
    return capture is None or _capture_metadata_is_safe(capture)


def _require_false_authority_flags(value: object) -> None:
    flags = ("mutation_performed", "evaluation_executed", "execution_authorized", "release_ready")
    if isinstance(value, dict) and any(value.get(flag, False) is not False for flag in flags):
        raise ValueError("plugin quality authority flags must be literal false")


class PluginQualityChildV2(PluginQualityChild):
    """Explicit saved-release child quality request."""

    request: LocalCheckRequestV3


class PluginQualityRequestV2(PluginQualityRequest):
    """Whole-plugin saved snapshot and children bound before any child checks."""

    schema_version: Annotated[_PluginQualityRequestVersions, _literal_field("plugin-quality-request/v2")] = (
        "plugin-quality-request/v2"
    )
    source_snapshot: Annotated[_SourceSnapshot, _model_field(SavedReleaseSnapshot)]
    children: tuple[PluginQualityChildV2, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def snapshot_matches_children(self) -> Self:
        """Reject mixed releases, root identities, modes and selected child paths."""
        if (
            self.source_snapshot.root_candidate != self.candidate
            or self.source_snapshot.root_mode_manifest_sha256 != self.mode_manifest_sha256
            or not all(self._child_matches_snapshot(child) for child in self.children)
        ):
            raise ValueError("saved-release quality must bind one whole snapshot and its child paths")
        return self

    def _child_matches_snapshot(self, child: PluginQualityChildV2) -> bool:
        source = cast(SkillPackageIntakeContextV2, child.request.intake).source
        return source.snapshot == self.source_snapshot and source.path == child.path


class PluginQualityResultV2(PluginQualityResult):
    """Retain saved-release provenance throughout the existing quality sequence."""

    schema_version: Annotated[_PluginQualityResultVersions, _literal_field("plugin-quality/v2")] = "plugin-quality/v2"
    request: PluginQualityRequestV2 | None = None
    children: tuple[LocalCheckResultV3, ...] = Field(default=(), max_length=128)


class PluginQualityChildV3(PluginQualityChildV2):
    """An archive-backed child selected from the containing plugin."""

    request: LocalCheckRequestV4


class PluginQualityRequestV3(PluginQualityRequestV2):
    """Whole archive snapshot checked through the existing quality caller."""

    schema_version: Annotated[_PluginQualityRequestVersions, _literal_field("plugin-quality-request/v3")] = (
        "plugin-quality-request/v3"
    )
    source_snapshot: Annotated[_SourceSnapshot, _model_field(ArchiveSourceSnapshot)]
    children: tuple[PluginQualityChildV3, ...] = Field(min_length=1, max_length=128)


class PluginQualityResultV3(PluginQualityResultV2):
    """Archive provenance retained without upstream release claims."""

    schema_version: Annotated[_PluginQualityResultVersions, _literal_field("plugin-quality/v3")] = "plugin-quality/v3"
    request: PluginQualityRequestV3 | None = None
    children: tuple[LocalCheckResultV4, ...] = Field(default=(), max_length=128)


class PluginQualityChildV4(PluginQualityChild):
    """Each retained skill needs its own supplied review and prior identity."""

    request: LocalCheckRequestV2 = Field(
        json_schema_extra={"properties": {"intent": {"const": "update"}, "content_review_mode": {"const": "supplied"}}}
    )

    @model_validator(mode="after")
    def supported_child(self) -> Self:
        PluginSkillBinding.direct_skill(self.path)
        if self.request.intent != "update" or self.request.content_review_mode != "supplied":
            raise ValueError("plugin updates require update intent and supplied review")
        if not _public_envelope_is_safe(self):
            raise ValueError("plugin update child metadata must be redaction-safe")
        return self


class PluginQualityRequestV4(PluginQualityRequest):
    """Update an existing local plugin without adding or dropping skills."""

    schema_version: Annotated[_PluginQualityRequestVersions, _literal_field("plugin-quality-request/v4")] = (
        "plugin-quality-request/v4"
    )
    children: tuple[PluginQualityChildV4, ...] = Field(min_length=1, max_length=128)
    baseline: PluginPackageValidation

    @model_validator(mode="after")
    def bind_baseline(self) -> Self:
        prior = self.baseline
        self._check_prior_identity()
        if _has_mcp(prior):
            raise ValueError("plugin updates require a skill-only baseline")
        expected = tuple((child.path, child.request.update_baseline) for child in self.children)
        if expected != tuple((skill.path, skill.validation.candidate) for skill in prior.skills):
            raise ValueError("update baselines must cover the complete prior plugin in order")
        return self

    def _check_prior_identity(self) -> None:
        prior = self.baseline
        if prior.status != "pass" or prior.candidate is None or prior.candidate.package_id != self.candidate.package_id:
            raise ValueError("plugin update requires the same validated plugin")
        if prior.policy != _plugin_quality_capture_policy():
            raise ValueError("plugin update requires a strict baseline capture")


_UPDATE_CAPTURE_SCHEMA: dict[str, JsonValue] = {
    "if": _RESULT_SCHEMA_EXTRA["if"],
    "then": {
        "required": ["baseline_final_capture"],
        "properties": {"baseline_final_capture": {"type": "object"}},
    },
    "else": {"properties": {"baseline_final_capture": {"type": "null"}}},
}


class PluginQualityResultV4(PluginQualityResult):
    """A passing update binds both trees before and after local checks."""

    model_config = ConfigDict(json_schema_extra={"allOf": [_RESULT_SCHEMA_EXTRA, _UPDATE_CAPTURE_SCHEMA]})

    schema_version: Annotated[_PluginQualityResultVersions, _literal_field("plugin-quality/v4")] = "plugin-quality/v4"
    request: PluginQualityRequestV4
    baseline_final_capture: PluginPackageValidation | None = None

    @model_validator(mode="after")
    def unchanged_baseline(self) -> Self:
        expected = self.request.baseline if self.status == "local_checks_passed" else None
        if self.baseline_final_capture != expected:
            raise ValueError("only successful updates retain a matching final baseline")
        return self

    def _check_blocker(self) -> None:
        assert self.blocker is not None
        if self.blocker.code == "plugin_quality_baseline_changed":
            _require_success(self)
        elif self.blocker.code == "plugin_quality_baseline_mismatch":
            self._check_baseline_stop()
        else:
            super()._check_blocker()

    def _check_baseline_stop(self) -> None:
        initial = self.initial_capture
        if initial is None or not supported_quality_root(self.request, initial):
            raise ValueError("baseline check requires a matching current plugin")
        if any((self.children, self.presentation, self.final_capture)):
            raise ValueError("initial baseline failure precedes child checks")


__all__ = [
    "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES",
    "PluginQualityChild",
    "PluginQualityChildV2",
    "PluginQualityChildV3",
    "PluginQualityChildV4",
    "PluginQualityRequest",
    "PluginQualityRequestV2",
    "PluginQualityRequestV3",
    "PluginQualityRequestV4",
    "PluginQualityResult",
    "PluginQualityResultV2",
    "PluginQualityResultV3",
    "PluginQualityResultV4",
    "bounded_json_size",
]
