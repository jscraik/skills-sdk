"""Whole-plugin local build and hardening evidence, without archive authority."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.package_safety import unsafe_package_path_reason
from skills_sdk.models.inventory import Sha256, _ContractModel
from skills_sdk.models.plugin import PluginCapturedFile, PluginPackageValidation, PortablePluginManifest
from skills_sdk.models.plugin_presentation import PluginPresentationCheck


class _LocalPluginEvidence(_ContractModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False, revalidate_instances="always")
    mutation_performed: Literal[False] = False
    archive_emitted: Literal[False] = False
    publication_performed: Literal[False] = False
    execution_authorized: Literal[False] = False
    release_ready: Literal[False] = False

    @model_validator(mode="before")
    @classmethod
    def canonical_input(cls, value: object) -> object:
        """Inspect copied instances before serialization can discard forged members."""
        if isinstance(value, BaseModel):
            value = _copied_plugin_members(value, cls)
        if type(value) is not dict:
            raise ValueError("local plugin evidence requires an object")
        _check_projected_authority(cast(dict[str, object], value))
        return value


def _copied_plugin_members(value: BaseModel, model: type[BaseModel]) -> dict[str, object]:
    if type(value) is not model or value.__pydantic_extra__:
        raise ValueError("local plugin evidence requires its canonical model")
    if set(value.__dict__) - set(model.model_fields):
        raise ValueError("local plugin evidence contains unknown copied fields")
    return value.__dict__


def _check_projected_authority(value: dict[str, object]) -> None:
    for name in (
        "mutation_performed",
        "archive_emitted",
        "publication_performed",
        "execution_authorized",
        "release_ready",
    ):
        if name in value and value[name] is not False:
            raise ValueError("local plugin evidence cannot grant or coerce authority")


class PluginBuildReceipt(_LocalPluginEvidence):
    """Deterministic build over a complete capture, including its permission ledger."""

    schema_version: Literal["plugin-build/v1"] = "plugin-build/v1"
    status: Literal["built", "blocked"]
    validation: PluginPackageValidation
    build_digest: Sha256 | None = None

    @model_validator(mode="after")
    def bind_build(self) -> Self:
        """A build must retain passing versioned capture and its exact canonical digest."""
        capture = self.validation
        valid = _versioned_capture_passed(capture)
        if (self.status == "built") != valid:
            raise ValueError("build status must agree with the complete versioned capture")
        expected = canonical_json_sha256(capture.model_dump(mode="json")) if valid else None
        if self.build_digest != expected:
            raise ValueError("build digest must bind complete capture, children, root metadata and modes")
        return self


def _versioned_capture_passed(capture: PluginPackageValidation) -> bool:
    manifest = capture.manifest
    return capture.status == "pass" and manifest is not None and bool((manifest.version or "").strip())


class PluginHardeningPolicy(_ContractModel):
    """Local structural budgets; presentation approval remains a separate supplied assertion."""

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    max_file_count: int = Field(default=1024, strict=True, ge=1, le=1024)
    max_total_bytes: int = Field(default=64 * 1024 * 1024, strict=True, ge=1, le=64 * 1024 * 1024)
    require_readme: bool = Field(default=True, strict=True)

    @model_validator(mode="before")
    @classmethod
    def inspect_policy(cls, value: object) -> object:
        """Retain unknown copied fields for normal extra-field rejection."""
        if isinstance(value, BaseModel):
            if type(value) is not cls or value.__pydantic_extra__:
                raise ValueError("hardening policy requires its canonical model")
            return value.__dict__
        return value


def plugin_hardening_blockers(
    build: PluginBuildReceipt,
    fresh: PluginPackageValidation,
    presentation: PluginPresentationCheck | None,
    policy: PluginHardeningPolicy,
    source_stable: bool = True,
) -> tuple[str, ...]:
    """Derive structural blockers; never infer authenticated review or release clearance."""
    return (
        *_build_blockers(build, fresh, source_stable),
        *_file_blockers(build.validation.files, policy),
        *_presentation_blockers(presentation, fresh),
    )


def _build_blockers(
    build: PluginBuildReceipt,
    fresh: PluginPackageValidation,
    source_stable: bool,
) -> Iterator[str]:
    if build.status != "built":
        yield "plugin_build_blocked"
    if not source_stable or fresh.status != "pass" or fresh != build.validation:
        yield "plugin_source_changed_or_blocked"


def _file_blockers(files: tuple[PluginCapturedFile, ...], policy: PluginHardeningPolicy) -> Iterator[str]:
    if any(map(_has_forbidden_path, files)):
        yield "plugin_forbidden_path"
    if _files_exceed_budget(files, policy):
        yield "plugin_size_budget"
    if policy.require_readme:
        yield from _readme_blockers(files)
    if any(map(_writable_by_others, files)):
        yield "plugin_writable_by_others"


def _has_forbidden_path(item: PluginCapturedFile) -> bool:
    return unsafe_package_path_reason(item.path) is not None


def _files_exceed_budget(files: tuple[PluginCapturedFile, ...], policy: PluginHardeningPolicy) -> bool:
    return len(files) > policy.max_file_count or sum(item.size_bytes for item in files) > policy.max_total_bytes


def _readme_blockers(files: tuple[PluginCapturedFile, ...]) -> Iterator[str]:
    if not any(item.path == "README.md" for item in files):
        yield "plugin_readme_required"


def _writable_by_others(item: PluginCapturedFile) -> bool:
    return bool(item.permission_mode & 0o022)


def _presentation_blockers(
    presentation: PluginPresentationCheck | None, fresh: PluginPackageValidation
) -> tuple[str, ...]:
    if presentation is None or presentation.status != "pass":
        return ("plugin_presentation_required",)
    if not _presentation_identifies_capture(presentation, fresh):
        return ("plugin_presentation_mismatch",)
    if not _approved_images_match(presentation, fresh.files):
        return ("plugin_presentation_mismatch",)
    return ()


def _presentation_identifies_capture(presentation: PluginPresentationCheck, capture: PluginPackageValidation) -> bool:
    return (
        presentation.candidate == capture.candidate
        and presentation.mode_manifest_sha256 == capture.mode_manifest_sha256
        and _settings_match(presentation, capture.manifest)
    )


def _settings_match(presentation: PluginPresentationCheck, manifest: PortablePluginManifest | None) -> bool:
    return (
        manifest is not None
        and presentation.openai_settings_sha256 == manifest.openai_settings_sha256
        and presentation.openai_settings_source == manifest.openai_settings_source
    )


def _approved_images_match(presentation: PluginPresentationCheck, files: tuple[PluginCapturedFile, ...]) -> bool:
    captured = {(item.path, item.sha256, item.size_bytes) for item in files}
    return all((image.path, image.sha256, image.size_bytes) in captured for image in presentation.images)


class PluginHardeningReceipt(_LocalPluginEvidence):
    """Fresh-source local hardening result; supplied approvals are not authenticated here."""

    schema_version: Literal["plugin-hardening/v1"] = "plugin-hardening/v1"
    status: Literal["pass", "blocked"]
    build: PluginBuildReceipt
    fresh_validation: PluginPackageValidation
    presentation: PluginPresentationCheck | None = None
    policy: PluginHardeningPolicy = PluginHardeningPolicy()
    source_stable: bool = Field(strict=True)
    blockers: tuple[str, ...]

    @model_validator(mode="after")
    def bind_hardening(self) -> Self:
        """Recompute every blocker so copied positive results cannot conceal failed checks."""
        expected = plugin_hardening_blockers(
            self.build, self.fresh_validation, self.presentation, self.policy, self.source_stable
        )
        if self.blockers != expected or (self.status == "blocked") != bool(expected):
            raise ValueError("hardening result must retain all derived blockers")
        return self
