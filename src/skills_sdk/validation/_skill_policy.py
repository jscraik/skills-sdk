"""Apply skill authoring policy to the package's captured entrypoint and references."""

from __future__ import annotations

import json
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

import yaml

from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.package import SkillIdentity
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation.diagnostics import render_untrusted_identifiers
from skills_sdk.validation.skill_ir import SkillIR, UnclosedFrontmatterError, build_skill_ir

_ALLOWED_FRONTMATTER: Final[frozenset[str]] = frozenset(
    {
        "name",
        "description",
        "version",
        "license",
        "compatibility",
        "allowed-tools",
        "metadata",
        "triggers",
        "disable-model-invocation",
    }
)
# Portable Agent Skills format limits (agentskills.io/specification, retrieved 20 December 2026):
# `name` is 1-64 characters and `description` is 1-1024 characters. Counted as Python code points.
_MAX_SKILL_NAME_CHARS: Final[int] = 64
_MAX_SKILL_DESCRIPTION_CHARS: Final[int] = 1024
_MAX_REFERENCE_TEXT_BYTES: Final[int] = 8_388_608
_MAX_YAML_COLLECTION_DEPTH: Final[int] = 128
_MAX_YAML_EVENTS: Final[int] = 100_000
_TEXT_REFERENCE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".md", ".markdown", ".mdown", ".mkd", ".mkdn", ".mdwn", ".mdtxt", ".mdtext", ".txt", ".json", ".yaml", ".yml"}
)


def _finding(code: str, message: str, *refs: str) -> SkillPackageFinding:
    return SkillPackageFinding(
        code=code,
        severity=ValidationSeverity.BLOCKER,
        message=message,
        evidence_refs=tuple(refs),
    )


@dataclass(frozen=True, slots=True)
class SkillValidationPolicy:
    """Injectable authoring limits; repository-specific values stay outside core."""

    max_entrypoint_lines: int | None = None
    max_reference_depth: int | None = None
    allowed_frontmatter: frozenset[str] = _ALLOWED_FRONTMATTER
    required_files: tuple[str, ...] = ()
    check_reference_content: bool = False


def _policy_findings(policy: SkillValidationPolicy) -> list[SkillPackageFinding]:
    """Revalidate applicable-file policy even for forged dataclass instances."""
    if not isinstance(policy, SkillValidationPolicy):
        return [_finding("invalid_validation_policy", "policy must be a SkillValidationPolicy")]
    required = getattr(policy, "required_files", None)
    enabled = getattr(policy, "check_reference_content", None)
    if type(enabled) is not bool or not isinstance(required, tuple):
        return [_finding("invalid_validation_policy", "reference policy requires a boolean and a tuple of paths")]
    try:
        _validate_required_paths(required)
    except (ContractError, ValueError):
        return [_finding("invalid_validation_policy", "required files must be unique portable relative paths")]
    return []


def _validate_required_paths(required: tuple[object, ...]) -> None:
    for path in required:
        if not isinstance(path, str):
            raise ValueError("required file must be a string")
        require_portable_relative_path(path)
    if len(required) != len(set(required)):
        raise ValueError("required paths must be unique")


def _reject_json_constant(value: str) -> None:
    raise ValueError("JSON reference contains a non-standard constant")


def _yaml_within_work_budget(text: str) -> bool:
    """Stop incremental syntax parsing before excessive depth or event work."""
    depth = 0
    events = cast(Generator[yaml.events.Event, None, None], yaml.parse(text, Loader=yaml.SafeLoader))
    try:
        for count, event in enumerate(events, start=1):
            depth += _yaml_depth_change(event)
            if depth > _MAX_YAML_COLLECTION_DEPTH or count > _MAX_YAML_EVENTS:
                return False
        return True
    finally:
        events.close()


def _yaml_depth_change(event: yaml.events.Event) -> int:
    if isinstance(event, yaml.events.CollectionStartEvent):
        return 1
    if isinstance(event, yaml.events.CollectionEndEvent):
        return -1
    return 0


def _reference_findings(path: str, payload: bytes) -> list[SkillPackageFinding]:
    """Check textual reference bytes, not semantic accuracy or external links."""
    suffix = Path(path).suffix.lower()
    if suffix not in _TEXT_REFERENCE_SUFFIXES:
        return []
    if len(payload) > _MAX_REFERENCE_TEXT_BYTES:
        return [_finding("reference_content_limit", "textual reference exceeds the eight MiB parsing limit", path)]
    return _reference_text_findings(path, suffix, payload)


def _reference_text_findings(path: str, suffix: str, payload: bytes) -> list[SkillPackageFinding]:
    try:
        text = payload.decode("utf-8-sig")
        return _reference_syntax_findings(path, suffix, text)
    except UnicodeDecodeError:
        return [_finding("invalid_reference_utf8", "textual reference must be UTF-8", path)]
    except (ValueError, yaml.YAMLError, RecursionError):
        return [_finding("invalid_reference_format", "structured reference must be parseable", path)]


def _reference_syntax_findings(path: str, suffix: str, text: str) -> list[SkillPackageFinding]:
    if not text.strip():
        return [_finding("empty_reference", "textual reference must contain content", path)]
    if suffix == ".json":
        json.loads(text, parse_int=str, parse_constant=_reject_json_constant)
    elif suffix in {".yaml", ".yml"} and not _yaml_within_work_budget(text):
        return [_finding("reference_content_limit", "YAML reference exceeds the syntax work budget", path)]
    return []


def _package_policy_findings(
    captured: dict[str, bytes], policy: SkillValidationPolicy, *, capture_complete: bool = True
) -> list[SkillPackageFinding]:
    """Apply policy to the same safely captured bytes that bind the candidate."""
    findings = _required_file_findings(captured, policy.required_files) if capture_complete else []
    if policy.check_reference_content:
        _check_references(captured, findings)
    return findings


def _required_file_findings(captured: dict[str, bytes], required: tuple[str, ...]) -> list[SkillPackageFinding]:
    return [
        _finding("required_file_missing", "selected policy requires a readable regular file", path)
        for path in required
        if path not in captured
    ]


def _check_references(captured: dict[str, bytes], findings: list[SkillPackageFinding]) -> None:
    for path, payload in sorted(captured.items()):
        if path.startswith("references/"):
            findings.extend(_reference_findings(path, payload))


def _frontmatter_type_findings(frontmatter: dict[str, object]) -> list[SkillPackageFinding]:
    """Check the portable types of optional frontmatter fields."""
    findings = _optional_text_findings(frontmatter)
    if "metadata" in frontmatter and not _metadata_is_text(frontmatter["metadata"]):
        findings.append(
            _finding(
                "invalid_frontmatter_value", "frontmatter metadata must map string keys to string values", "SKILL.md"
            )
        )
    if "disable-model-invocation" in frontmatter and not isinstance(frontmatter["disable-model-invocation"], bool):
        findings.append(
            _finding("invalid_frontmatter_value", "frontmatter disable-model-invocation must be a boolean", "SKILL.md")
        )
    return findings


def _optional_text_findings(frontmatter: dict[str, object]) -> list[SkillPackageFinding]:
    findings: list[SkillPackageFinding] = []
    for key in ("license", "compatibility", "allowed-tools"):
        if key in frontmatter and not isinstance(frontmatter[key], str):
            findings.append(_finding("invalid_frontmatter_value", f"frontmatter {key} must be a string", "SKILL.md"))
    return findings


def _metadata_is_text(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return all(isinstance(key, str) and isinstance(member, str) for key, member in value.items())


def _validate_ir(
    package_root: Path,
    skill_text: str,
    ir: SkillIR,
    policy: SkillValidationPolicy,
) -> tuple[SkillIdentity | None, list[SkillPackageFinding]]:
    findings = _identity_field_findings(package_root, ir)
    findings.extend(_unknown_frontmatter_findings(ir, policy))
    findings.extend(_frontmatter_type_findings(ir.frontmatter))
    findings.extend(_entrypoint_budget_findings(skill_text, policy.max_entrypoint_lines))
    identity = _entrypoint_identity(package_root, ir, findings)
    return identity, findings


def _identity_field_findings(package_root: Path, ir: SkillIR) -> list[SkillPackageFinding]:
    findings: list[SkillPackageFinding] = []
    if not ir.name_declared:
        findings.append(_finding("missing_name", "SKILL.md frontmatter requires a non-empty name", "SKILL.md"))
    elif ir.name != package_root.name:
        findings.append(_finding("name_mismatch", "skill name must match the package directory", "SKILL.md"))
    findings.extend(_length_findings(ir))
    return findings


def _declared_description(ir: SkillIR) -> str:
    """Return the parsed description unstripped, as the reference validator counts it."""
    value = ir.frontmatter.get("description")
    return value if isinstance(value, str) and ir.description else ""


def _length_findings(ir: SkillIR) -> list[SkillPackageFinding]:
    findings = [
        _finding(code, f"skill {field} has {len(value)} characters; the portable limit is {limit}", "SKILL.md")
        for code, field, value, limit in (
            ("name_too_long", "name", ir.name if ir.name_declared else "", _MAX_SKILL_NAME_CHARS),
            ("description_too_long", "description", _declared_description(ir), _MAX_SKILL_DESCRIPTION_CHARS),
        )
        if len(value) > limit
    ]
    if not ir.description:
        findings.append(_finding("missing_description", "SKILL.md frontmatter requires a description", "SKILL.md"))
    return findings


def _unknown_frontmatter_findings(ir: SkillIR, policy: SkillValidationPolicy) -> list[SkillPackageFinding]:
    unknown = sorted(set(ir.frontmatter) - policy.allowed_frontmatter)
    if not unknown:
        return []
    return [
        _finding(
            "unknown_frontmatter", f"unsupported frontmatter keys: {render_untrusted_identifiers(unknown)}", "SKILL.md"
        )
    ]


def _entrypoint_budget_findings(text: str, limit: int | None) -> list[SkillPackageFinding]:
    if limit is None:
        return []
    line_count = len(text.splitlines())
    if line_count <= limit:
        return []
    return [
        _finding(
            "entrypoint_line_budget_exceeded",
            f"SKILL.md has {line_count} lines; configured limit is {limit}",
            "SKILL.md",
        )
    ]


def _entrypoint_identity(package_root: Path, ir: SkillIR, findings: list[SkillPackageFinding]) -> SkillIdentity | None:
    if _identity_is_declared(package_root, ir):
        try:
            return SkillIdentity(package_id=ir.name, name=ir.name, version=ir.version)
        except ValueError:
            findings.append(_finding("invalid_identity", "skill name or version is invalid", "SKILL.md"))
    return None


def _identity_is_declared(package_root: Path, ir: SkillIR) -> bool:
    return ir.name_declared and bool(ir.name) and bool(ir.description) and ir.name == package_root.name


type _SkillIdentityResult = tuple[SkillIdentity | None, list[SkillPackageFinding]]


def _captured_skill_identity(root: Path, payload: bytes | None, policy: SkillValidationPolicy) -> _SkillIdentityResult:
    """Apply existing entrypoint semantics to already captured bytes only."""
    try:
        return _validate_captured_entrypoint(root, payload, policy)
    except UnclosedFrontmatterError:
        return None, [_finding("invalid_frontmatter", "SKILL.md requires closed frontmatter", "SKILL.md")]
    except UnicodeDecodeError:
        return None, [_finding("invalid_utf8", "SKILL.md must be UTF-8", "SKILL.md")]
    except OSError:
        return None, [_finding("unreadable_skill_md", "SKILL.md must remain a readable regular file", "SKILL.md")]
    except (ValueError, yaml.YAMLError, RecursionError):
        return None, [_finding("invalid_frontmatter", "SKILL.md frontmatter must be valid YAML", "SKILL.md")]


def _validate_captured_entrypoint(
    root: Path, payload: bytes | None, policy: SkillValidationPolicy
) -> _SkillIdentityResult:
    if payload is None:
        raise OSError("SKILL.md was not captured as a regular file")
    text = payload.decode("utf-8")
    return _validate_ir(root, text, build_skill_ir(root / "SKILL.md", text=text), policy)
