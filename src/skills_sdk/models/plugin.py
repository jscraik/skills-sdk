"""Read-only portable plugin capture; not admission or release clearance."""

from __future__ import annotations

import hashlib
from typing import Final, Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.inventory import PortablePath, Sha256, _ContractModel
from skills_sdk.models.package import PackageCandidateIdentity, SkillIdentity, _candidate_package_id
from skills_sdk.models.packaging import PackageFileRole, PackageManifestFile, _file_role
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity

PLUGIN_SCHEMA_URI: Final = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
PLUGIN_MANIFEST_MAX_BYTES = 1_048_576


def _is_skill_entrypoint(path: str) -> bool:
    """Recognise only literal immediate skill entrypoints, not lookalike names."""
    parts = path.split("/")
    return len(parts) == 3 and parts[0] == "skills" and bool(parts[1]) and parts[2] == "SKILL.md"


def plugin_candidate_id(name: str) -> str:
    """Map every portable name into frozen SDK PackageId without lossy aliases."""
    return "plugin-" + hashlib.sha256(name.encode("utf-8")).hexdigest()


def _model_members(value: BaseModel) -> dict[str, object]:
    if type(value) not in _PLUGIN_MODELS or value.__pydantic_extra__:
        raise ValueError("plugin evidence requires canonical SDK model classes")
    if set(value.__dict__) - set(type(value).model_fields):
        raise ValueError("plugin evidence contains unknown copied members")
    return value.__dict__


def _canonical_identifier(value: object) -> bool:
    return type(value) is str and value == value.strip()


def _check_identifiers(mapping: dict[str, object]) -> None:
    for key in ("package_id", "source_revision", "content_sha256", "sha256", "name", "code"):
        if key in mapping and not _canonical_identifier(mapping[key]):
            raise ValueError("plugin evidence requires canonical identifiers without padding")


def _check_authority_flags(mapping: dict[str, object]) -> None:
    for flag in ("mutation_performed", "execution_authorized", "release_ready"):
        if flag in mapping and mapping[flag] is not False:
            raise ValueError("plugin evidence cannot coerce authority flags")


def _check_mapping_shape(value: dict[str, object]) -> None:
    if any(type(key) is not str for key in value):
        raise ValueError("plugin evidence requires string keys")
    if "size_bytes" in value and type(value["size_bytes"]) is not int:
        raise ValueError("plugin evidence requires integer file sizes without coercion")


def _normalise_mapping(value: dict[str, object], budget: list[int], depth: int) -> dict[str, object]:
    _check_mapping_shape(value)
    _check_identifiers(value)
    _check_authority_flags(value)
    return {key: _normalise(item, budget, depth + 1) for key, item in value.items()}


def _normalise_scalar(value: object) -> object:
    if type(value) in (PackageFileRole, ValidationSeverity):
        return cast(PackageFileRole | ValidationSeverity, value).value
    if value is None or type(value) in (str, int, bool):
        return value
    raise ValueError("plugin evidence requires canonical JSON values")


def _normalise(value: object, budget: list[int], depth: int = 0) -> object:
    """Inspect copied model members before serializers can hide forged input."""
    budget[0] -= 1
    if budget[0] < 0 or depth > 40:
        raise ValueError("plugin evidence exceeds its input budget")
    if isinstance(value, BaseModel):
        value = _model_members(value)
    return _normalise_value(value, budget, depth)


def _normalise_value(value: object, budget: list[int], depth: int) -> object:
    if type(value) is dict:
        return _normalise_mapping(cast(dict[str, object], value), budget, depth)
    if type(value) is list or type(value) is tuple:
        return [_normalise(item, budget, depth + 1) for item in value]
    return _normalise_scalar(value)


class PortablePluginManifest(_ContractModel):
    """Bounded projection of root metadata; optional base fields stay optional."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False, revalidate_instances="always")
    manifest_schema_uri: Literal["https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"] = PLUGIN_SCHEMA_URI
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
    version: str | None = None
    description: str | None = None
    source_sha256: Sha256
    openai_settings_source: Literal["inline", "compatibility", "none"] = "none"
    openai_settings_sha256: Sha256 | None = None

    @field_validator("name")
    @classmethod
    def portable_name(cls, value: str) -> str:
        """Reject repeated separators in an otherwise valid portable plugin name."""
        if "--" in value or ".." in value:
            raise ValueError("portable plugin name cannot contain repeated separators")
        return value

    @model_validator(mode="after")
    def selected_settings(self) -> Self:
        """Require a settings digest exactly when a settings source is selected."""
        if (self.openai_settings_source == "none") != (self.openai_settings_sha256 is None):
            raise ValueError("selected settings require exactly one object digest")
        return self


class PluginCapturedFile(_ContractModel):
    """Captured bytes plus ordinary permissions; no new legacy file role."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False, revalidate_instances="always")
    path: PortablePath
    sha256: Sha256
    size_bytes: int = Field(strict=True, ge=0, le=16 * 1024 * 1024)
    permission_mode: int = Field(strict=True, ge=0, le=0o777)

    @field_validator("path")
    @classmethod
    def portable_path(cls, value: str) -> str:
        """Require a UTF-8 encodable portable relative path for a captured file."""
        value.encode("utf-8")
        require_portable_relative_path(value)
        return value


class PluginSkillBinding(_ContractModel):
    """The existing standalone validator result for one direct skill subtree."""

    path: PortablePath
    validation: SkillPackageValidation

    @field_validator("path")
    @classmethod
    def direct_skill(cls, value: str) -> str:
        """Require the binding path to name a direct child of skills/."""
        path = require_portable_relative_path(value)
        if len(path.parts) != 2 or path.parts[0] != "skills":
            raise ValueError("plugin skills must be direct children of skills/")
        return value


class PluginValidationPolicy(_ContractModel):
    """Opt-in SDK metadata policy, separate from portable base conformance."""

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    require_version: bool = Field(default=False, strict=True)
    require_description: bool = Field(default=False, strict=True)

    @model_validator(mode="before")
    @classmethod
    def canonical_policy(cls, value: object) -> object:
        """Normalize policy input within a fixed budget before validating its fields."""
        return _normalise(value, [128])


def _child_has_captured_files(binding: PluginSkillBinding, files: tuple[PluginCapturedFile, ...]) -> bool:
    prefix = binding.path + "/"
    expected = tuple(
        (path, item.sha256, item.size_bytes, _file_role(path))
        for path, item in ((item.path[len(prefix) :], item) for item in files if item.path.startswith(prefix))
    )
    actual = tuple((item.path, item.sha256, item.size_bytes, item.role) for item in binding.validation.files)
    return expected == actual


def _validate_child(binding: PluginSkillBinding, files: tuple[PluginCapturedFile, ...], revision: str) -> None:
    child = binding.validation
    if not _child_has_captured_files(binding, files) or child.candidate is None:
        raise ValueError("child validation must cover its entire captured subtree")
    _validate_child_candidate(child.candidate, child.files, revision)
    _validate_child_identity(child.candidate, child.identity, binding.path.split("/")[1])


def _validate_child_candidate(
    candidate: PackageCandidateIdentity, files: tuple[PackageManifestFile, ...], revision: str
) -> None:
    if candidate.source_revision != revision or candidate.content_sha256 != candidate_content_sha256(files):
        raise ValueError("child candidate must bind captured content and revision")


def _validate_child_identity(candidate: PackageCandidateIdentity, identity: SkillIdentity | None, leaf: str) -> None:
    if candidate.package_id != _candidate_package_id(leaf, candidate.content_sha256):
        raise ValueError("child candidate must match the direct skill directory")
    if identity is not None and (identity.name != leaf or identity.package_id != candidate.package_id):
        raise ValueError("child identity must bind the direct skill name")


def _invalid_component_path(path: str) -> bool:
    parts = path.split("/")
    return path.startswith("mcp.json/") or (len(parts) > 3 and _is_skill_entrypoint("/".join(parts[:3])))


def _validate_component_kinds(paths: set[str], findings: tuple[SkillPackageFinding, ...]) -> None:
    """Retain kind blockers proved by files or their nonempty ancestor paths."""
    if "skills" not in paths and not any(map(_invalid_component_path, paths)):
        return
    expected = ("plugin_component_kind_invalid", ValidationSeverity.BLOCKER)
    if expected not in _finding_codes(findings):
        raise ValueError("captured component kinds require their blocker finding")


def _finding_codes(findings: tuple[SkillPackageFinding, ...]) -> set[tuple[str, ValidationSeverity]]:
    return {(item.code, item.severity) for item in findings}


def _validate_retained_findings(
    manifest: PortablePluginManifest,
    policy: PluginValidationPolicy,
    paths: set[str],
    skills: tuple[PluginSkillBinding, ...],
    findings: tuple[SkillPackageFinding, ...],
) -> None:
    """Retain typed reasons and limitations independently proved by the envelope."""
    required = _required_metadata_findings(manifest, policy)
    if "mcp.json" in paths:
        required.add(("plugin_mcp_not_assessed", ValidationSeverity.WARNING))
    if any(child.validation.status == "blocked" for child in skills):
        required.add(("plugin_child_blocked", ValidationSeverity.BLOCKER))
    if not required.issubset(_finding_codes(findings)):
        raise ValueError("plugin evidence must retain its required typed findings")


def _required_metadata_findings(
    manifest: PortablePluginManifest, policy: PluginValidationPolicy
) -> set[tuple[str, ValidationSeverity]]:
    return {
        ("sdk_plugin_" + field + "_required", ValidationSeverity.BLOCKER)
        for field in ("version", "description")
        if getattr(policy, "require_" + field) and not (getattr(manifest, field) or "").strip()
    }


def _validate_capture_paths(paths: tuple[str, ...], findings: tuple[SkillPackageFinding, ...]) -> set[str]:
    path_set = set(paths)
    if paths != tuple(sorted(path_set)) or "plugin.json" not in path_set:
        raise ValueError("plugin capture requires unique sorted paths and root plugin.json")
    _validate_component_kinds(path_set, findings)
    if any(_has_captured_ancestor(path, path_set) for path in paths):
        raise ValueError("captured file cannot also be a directory ancestor")
    return path_set


def _has_captured_ancestor(path: str, paths: set[str]) -> bool:
    parts = path.split("/")
    return any("/".join(parts[:index]) in paths for index in range(1, len(parts)))


def _validate_capture_digests(
    candidate: PackageCandidateIdentity,
    manifest: PortablePluginManifest,
    files: tuple[PluginCapturedFile, ...],
    mode_digest: str | None,
) -> None:
    _validate_capture_budget(files)
    if candidate.package_id != plugin_candidate_id(manifest.name):
        raise ValueError("plugin candidate must bind the canonical portable name")
    if candidate.content_sha256 != candidate_content_sha256(files):
        raise ValueError("plugin candidate digest must bind the complete capture")
    if mode_digest != _capture_mode_digest(files):
        raise ValueError("plugin permissions require the exact captured mode digest")


def _validate_capture_budget(files: tuple[PluginCapturedFile, ...]) -> None:
    if sum(item.size_bytes for item in files) > 64 * 1024 * 1024:
        raise ValueError("plugin capture exceeds its byte budget")


def _capture_mode_digest(files: tuple[PluginCapturedFile, ...]) -> str:
    return canonical_json_sha256([item.model_dump(mode="json") for item in files])


def _validate_manifest_capture(
    manifest: PortablePluginManifest, files: tuple[PluginCapturedFile, ...], paths: set[str]
) -> None:
    manifest_file = next(item for item in files if item.path == "plugin.json")
    if manifest_file.sha256 != manifest.source_sha256:
        raise ValueError("manifest projection must bind captured root bytes")
    _validate_overlay_capture(manifest.openai_settings_source, ".codex-plugin/plugin.json" in paths)


def _validate_overlay_capture(source: str, captured_overlay: bool) -> None:
    if source == "compatibility" and not captured_overlay:
        raise ValueError("compatibility settings require the captured overlay")
    if captured_overlay and source == "none":
        raise ValueError("captured overlay must be selected or superseded by inline settings")


def _validate_child_captures(
    skills: tuple[PluginSkillBinding, ...], paths: set[str], files: tuple[PluginCapturedFile, ...], revision: str
) -> None:
    expected = _captured_skill_paths(paths)
    if tuple(item.path for item in skills) != expected:
        raise ValueError("retained children must equal all discovered immediate skills")
    for child in skills:
        _validate_child(child, files, revision)


def _captured_skill_paths(paths: set[str]) -> tuple[str, ...]:
    return tuple(sorted(path.rsplit("/", 1)[0] for path in paths if _is_skill_entrypoint(path)))


class PluginPackageValidation(_ContractModel):
    """Whole-plugin structural proof, with no execution or release authority."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False, revalidate_instances="always")
    schema_version: Literal["plugin-package-validation/v1"] = "plugin-package-validation/v1"
    status: Literal["pass", "blocked"]
    candidate: PackageCandidateIdentity | None = None
    manifest: PortablePluginManifest | None = None
    policy: PluginValidationPolicy = PluginValidationPolicy()
    files: tuple[PluginCapturedFile, ...] = Field(default=(), max_length=1024)
    mode_manifest_sha256: Sha256 | None = None
    skills: tuple[PluginSkillBinding, ...] = Field(default=(), max_length=128)
    findings: tuple[SkillPackageFinding, ...] = Field(default=(), max_length=2048)
    mutation_performed: Literal[False] = False
    execution_authorized: Literal[False] = False
    release_ready: Literal[False] = False

    @model_validator(mode="before")
    @classmethod
    def copied_inputs(cls, value: object) -> object:
        """Normalize the full envelope and reject forged model members before validation."""
        return _normalise(value, [131072])

    @model_validator(mode="after")
    def bind_capture(self) -> Self:
        """Require status, digests, manifest and children to agree with the retained capture."""
        blockers = any(item.severity == ValidationSeverity.BLOCKER for item in self.findings)
        if (self.status == "blocked") != blockers:
            raise ValueError("plugin status must agree with blocker findings")
        if self.candidate is None:
            self._validate_unbound_capture()
        else:
            self._validate_bound_capture(self.candidate)
        return self

    def _validate_unbound_capture(self) -> None:
        capture = (self.manifest, self.files, self.skills, self.mode_manifest_sha256)
        if self.status != "blocked" or any(capture):
            raise ValueError("unbound plugin input must be an empty blocked capture")

    def _validate_bound_capture(self, candidate: PackageCandidateIdentity) -> None:
        if self.manifest is None or not self.files:
            raise ValueError("bound plugin validation requires root manifest and files")
        paths = _validate_capture_paths(tuple(item.path for item in self.files), self.findings)
        _validate_capture_digests(candidate, self.manifest, self.files, self.mode_manifest_sha256)
        _validate_manifest_capture(self.manifest, self.files, paths)
        _validate_child_captures(self.skills, paths, self.files, candidate.source_revision)
        _validate_retained_findings(self.manifest, self.policy, paths, self.skills, self.findings)


_PLUGIN_MODELS: frozenset[type[BaseModel]] = frozenset(
    {
        PortablePluginManifest,
        PluginCapturedFile,
        PluginSkillBinding,
        PluginValidationPolicy,
        PluginPackageValidation,
        PackageCandidateIdentity,
        PackageManifestFile,
        SkillIdentity,
        SkillPackageValidation,
        SkillPackageFinding,
    }
)

__all__ = [
    "PluginCapturedFile",
    "PluginPackageValidation",
    "PluginSkillBinding",
    "PluginValidationPolicy",
    "PortablePluginManifest",
]
