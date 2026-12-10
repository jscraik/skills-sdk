"""Read-only presentation checks over captured plugin bytes and supplied approvals.

The fixed OpenAI icon profile is not public listing, archive, rights-verification
or observed host-display clearance. Approval truth stays with its producer.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypedDict, cast

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginCapturedFile, PluginPackageValidation, PortablePluginManifest
from skills_sdk.models.plugin_presentation import (
    PluginImageApproval,
    PluginPresentationCheck,
    PluginPresentationCopyApproval,
    PluginPresentationImage,
    PluginPresentationRequest,
    PresentationFormat,
    PresentationRole,
)
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation.plugin_capture import capture_plugin_source
from skills_sdk.validation.plugin_images import inspect_plugin_image
from skills_sdk.validation.plugin_manifest import _object
from skills_sdk.validation.plugin_package import validate_plugin_package

_ICON_FIELDS: tuple[PresentationRole, ...] = ("logo", "composerIcon", "logoDark", "composerIconDark")


SettingsSource = Literal["none", "inline", "compatibility"]


class _CaptureIdentity(TypedDict, total=False):
    candidate: PackageCandidateIdentity | None
    mode_manifest_sha256: str | None
    openai_settings_source: SettingsSource
    openai_settings_sha256: str | None


def _finding(code: str, message: str) -> SkillPackageFinding:
    return SkillPackageFinding(code=code, message=message, severity=ValidationSeverity.BLOCKER)


def _result(
    validation: PluginPackageValidation | None,
    findings: tuple[SkillPackageFinding, ...],
    images: tuple[PluginPresentationImage, ...] = (),
    copy: PluginPresentationCopyApproval | None = None,
) -> PluginPresentationCheck:
    identity: _CaptureIdentity = {} if validation is None else _capture_identity(validation)
    return PluginPresentationCheck(
        **identity,
        status=_status(findings),
        images=images,
        copy_approval=copy,
        findings=findings,
    )


def _capture_identity(validation: PluginPackageValidation) -> _CaptureIdentity:
    source, digest = _settings_identity(validation.manifest)
    return {
        "candidate": validation.candidate,
        "mode_manifest_sha256": validation.mode_manifest_sha256,
        "openai_settings_source": source,
        "openai_settings_sha256": digest,
    }


def _status(findings: tuple[SkillPackageFinding, ...]) -> Literal["blocked", "pass"]:
    return "blocked" if any(item.severity == ValidationSeverity.BLOCKER for item in findings) else "pass"


def _settings_identity(
    manifest: PortablePluginManifest | None,
) -> tuple[SettingsSource, str | None]:
    if manifest is None:
        return "none", None
    return manifest.openai_settings_source, manifest.openai_settings_sha256


def _inline_settings(payload: bytes) -> object:
    extensions = _object(payload).get("extensions")
    return extensions.get("com.openai") if type(extensions) is dict else None


def _selected_settings(payloads: dict[str, bytes], validation: PluginPackageValidation) -> dict[str, object]:
    source, digest = _settings_identity(validation.manifest)
    if source == "none":
        raise ValueError("selected OpenAI settings are required")
    if source == "inline":
        selected = _inline_settings(payloads["plugin.json"])
    else:
        selected = _object(payloads[".codex-plugin/plugin.json"])
    return _bind_settings(selected, digest)


def _bind_settings(selected: object, digest: str | None) -> dict[str, object]:
    if type(selected) is not dict or canonical_json_sha256(selected) != digest:
        raise ValueError("selected settings must match captured validation")
    return cast(dict[str, object], selected)


def _reference(value: object, payloads: dict[str, bytes]) -> str:
    if type(value) is not str or not value.startswith("./"):
        raise ValueError("presentation references require explicit plugin-relative paths")
    path = value[2:]
    require_portable_relative_path(path)
    if path not in payloads:
        raise ValueError("presentation reference must name a captured ordinary file")
    return path


def _references(
    settings: dict[str, object], payloads: dict[str, bytes], validation: PluginPackageValidation
) -> dict[str, tuple[PresentationRole, ...]]:
    interface = settings.get("interface")
    if type(interface) is not dict or not {"logo", "composerIcon"}.issubset(interface):
        raise ValueError("presentation requires an interface with logo and composerIcon")
    references = _icon_references(cast(dict[str, object], interface), payloads)
    for path in _screenshot_references(interface.get("screenshots", []), payloads):
        references.setdefault(path, set()).add("screenshot")
    if "onboardingSkill" in settings:
        _validate_onboarding(_reference(settings["onboardingSkill"], payloads), validation)
    return _ordered_references(references)


def _ordered_references(
    references: dict[str, set[PresentationRole]],
) -> dict[str, tuple[PresentationRole, ...]]:
    return {path: tuple(sorted(roles)) for path, roles in sorted(references.items())}


def _icon_references(interface: dict[str, object], payloads: dict[str, bytes]) -> dict[str, set[PresentationRole]]:
    references: dict[str, set[PresentationRole]] = {}
    for role in _ICON_FIELDS:
        if role in interface:
            path = _reference(interface[role], payloads)
            references.setdefault(path, set()).add(role)
    return references


def _screenshot_references(value: object, payloads: dict[str, bytes]) -> list[str]:
    if type(value) is not list or len(value) > 20:
        raise ValueError("screenshots require an array with at most twenty references")
    paths = [_reference(item, payloads) for item in value]
    if len(set(paths)) != len(paths):
        raise ValueError("screenshot references must be unique")
    return paths


def _validate_onboarding(path: str, validation: PluginPackageValidation) -> None:
    valid = {item.path + "/SKILL.md" for item in validation.skills if item.validation.status == "pass"}
    if path not in valid:
        raise ValueError("onboarding must reference a validated direct child skill")


def _inspect_images(
    references: dict[str, tuple[PresentationRole, ...]],
    payloads: dict[str, bytes],
    validation: PluginPackageValidation,
    request: PluginPresentationRequest,
) -> tuple[PluginPresentationImage, ...]:
    approvals = {item.image_path: item for item in request.image_approvals}
    if set(approvals) != set(references):
        raise ValueError("approvals must cover exactly the declared unique images")
    records = {item.path: item for item in validation.files}
    return tuple(
        _inspect_image(records[path], roles, payloads[path], approvals[path]) for path, roles in references.items()
    )


def _inspect_image(
    record: PluginCapturedFile, roles: tuple[PresentationRole, ...], payload: bytes, approval: PluginImageApproval
) -> PluginPresentationImage:
    kind = "icon" if set(_ICON_FIELDS).intersection(roles) else "screenshot"
    if approval.kind != kind or approval.image_sha256 != record.sha256:
        raise ValueError("image approval must match its captured bytes and purpose")
    decoded = inspect_plugin_image(record.path, payload, kind=kind)
    return _image_result(record, roles, decoded, approval)


def _image_result(
    record: PluginCapturedFile,
    roles: tuple[PresentationRole, ...],
    decoded: tuple[PresentationFormat, float, float],
    approval: PluginImageApproval,
) -> PluginPresentationImage:
    image_format, width, height = decoded
    return PluginPresentationImage(
        **_image_capture(record),
        format=image_format,
        width=width,
        height=height,
        roles=roles,
        approval=approval,
    )


class _ImageCapture(TypedDict):
    path: str
    sha256: str
    size_bytes: int


def _image_capture(record: PluginCapturedFile) -> _ImageCapture:
    return {"path": record.path, "sha256": record.sha256, "size_bytes": record.size_bytes}


def _capture_matches(validation: PluginPackageValidation, files: tuple[PluginCapturedFile, ...]) -> bool:
    candidate = validation.candidate
    return (
        candidate is not None
        and files == validation.files
        and candidate_content_sha256(files) == candidate.content_sha256
        and _mode_digest(files) == validation.mode_manifest_sha256
    )


def _mode_digest(files: tuple[PluginCapturedFile, ...]) -> str:
    return canonical_json_sha256([item.model_dump(mode="json") for item in files])


_SOURCE_CHANGED = "plugin_source_changed", "plugin source must remain identical during presentation inspection"


@dataclass
class _PresentationInspection:
    validation: PluginPackageValidation | None = None
    failure: tuple[str, str] = (
        "plugin_presentation_input_invalid",
        "presentation request requires bounded canonical evidence",
    )

    def _failure_result(self) -> PluginPresentationCheck:
        validation = None if self.failure == _SOURCE_CHANGED else self.validation
        return _result(validation, (_finding(*self.failure),))

    def _check(
        self, root: Path, source_revision: str, request: PluginPresentationRequest | dict[str, object]
    ) -> PluginPresentationCheck:
        active = PluginPresentationRequest.model_validate(request)
        if type(source_revision) is not str or active.candidate.source_revision != source_revision:
            raise ValueError("source revision mismatch")
        validation = validate_plugin_package(root, source_revision=source_revision)
        self.validation = validation
        if validation.status != "pass":
            return _result(validation, validation.findings)
        return self._check_bound(root, validation, active)

    def _check_bound(
        self, root: Path, validation: PluginPackageValidation, active: PluginPresentationRequest
    ) -> PluginPresentationCheck:
        self.failure = "plugin_presentation_binding_mismatch", "presentation evidence must bind the current candidate"
        _validate_binding(validation, active)
        self.failure = _SOURCE_CHANGED
        files, payloads, directories = capture_plugin_source(root)
        if not _capture_matches(validation, files):
            return self._failure_result()
        images = self._check_images(payloads, validation, active)
        self.failure = _SOURCE_CHANGED
        final_files, _payloads, final_directories = capture_plugin_source(root)
        if files != final_files or directories != final_directories:
            return self._failure_result()
        return _result(validation, validation.findings, images, active.copy_approval)

    def _check_images(
        self, payloads: dict[str, bytes], validation: PluginPackageValidation, active: PluginPresentationRequest
    ) -> tuple[PluginPresentationImage, ...]:
        self.failure = (
            "plugin_presentation_references_invalid",
            "selected presentation references require captured files and supported field types",
        )
        references = _references(_selected_settings(payloads, validation), payloads, validation)
        self.failure = (
            "plugin_presentation_images_invalid",
            "declared images require matching approvals and bounded complete inspection",
        )
        return _inspect_images(references, payloads, validation, active)


def _validate_binding(validation: PluginPackageValidation, active: PluginPresentationRequest) -> None:
    if validation.candidate != active.candidate or validation.mode_manifest_sha256 != active.mode_manifest_sha256:
        raise ValueError("candidate or mode mismatch")
    if (
        validation.manifest is None
        or active.copy_approval.openai_settings_sha256 != validation.manifest.openai_settings_sha256
    ):
        raise ValueError("copy approval settings mismatch")


def check_plugin_presentation(
    plugin_root: Path, *, source_revision: str, request: PluginPresentationRequest | dict[str, object]
) -> PluginPresentationCheck:
    """Check fresh captured assets against supplied visual and copy approvals."""
    inspection = _PresentationInspection()
    try:
        return inspection._check(plugin_root, source_revision, request)
    except ImportError:
        finding = _finding("image_decoder_unavailable", "install the SDK images extra for raster inspection")
        return _result(inspection.validation, (finding,))
    except (ContractError, OSError, ValueError, TypeError, KeyError, RecursionError):
        return inspection._failure_result()


__all__ = ["check_plugin_presentation"]
