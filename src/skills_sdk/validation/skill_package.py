"""Filesystem-safe validation for standalone Agent Skills packages."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import yaml

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.package_safety import UNSAFE_PACKAGE_DIRECTORIES, unsafe_package_file_reason
from skills_sdk.core.paths import (
    require_distinct_portable_restore_paths,
    require_portable_relative_path,
    require_portable_restore_path,
)
from skills_sdk.models.package import PackageCandidateIdentity, SkillIdentity, _candidate_package_id
from skills_sdk.models.packaging import PackageFileRole, PackageManifestFile, _file_role
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity
from skills_sdk.validation.diagnostics import render_untrusted_identifiers
from skills_sdk.validation.skill_ir import SkillIR, UnclosedFrontmatterError, build_skill_ir

_ALLOWED_FRONTMATTER: Final[frozenset[str]] = frozenset(
    {"name", "description", "version", "license", "compatibility", "allowed-tools", "metadata", "triggers"}
)
_PACKAGE_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
_SOURCE_REVISION_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{40}$")
_MAX_PACKAGE_DIRECTORY_DEPTH: Final[int] = 64
_MAX_PACKAGE_FILE_BYTES: Final[int] = 16 * 1024 * 1024
_MAX_PACKAGE_TOTAL_BYTES: Final[int] = 64 * 1024 * 1024
_MAX_PACKAGE_RESOURCES: Final[int] = 2048
_INCOMPLETE_CAPTURE_CODES: Final[frozenset[str]] = frozenset(
    {"package_resource_limit", "source_changed", "unreadable_package_file"}
)
_MAX_REFERENCE_TEXT_BYTES: Final[int] = 8_388_608
_MAX_YAML_COLLECTION_DEPTH: Final[int] = 128
_MAX_YAML_EVENTS: Final[int] = 100_000
_TEXT_REFERENCE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".md", ".markdown", ".mdown", ".mkd", ".mkdn", ".mdwn", ".mdtxt", ".mdtext", ".txt", ".json", ".yaml", ".yml"}
)


class _UnsupportedSafeTraversal(OSError):
    """The host cannot enforce descriptor-relative no-follow traversal."""


class _CaptureBudgetExceeded(OSError):
    """Untrusted capture would exceed the standalone resource budget."""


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
        for path in required:
            if not isinstance(path, str):
                raise ValueError("required file must be a string")
            require_portable_relative_path(path)
        if len(required) != len(set(required)):
            raise ValueError("required paths must be unique")
    except (ContractError, ValueError):
        return [_finding("invalid_validation_policy", "required files must be unique portable relative paths")]
    return []


def _reject_json_constant(value: str) -> None:
    raise ValueError("JSON reference contains a non-standard constant")


def _yaml_within_work_budget(text: str) -> bool:
    """Stop incremental syntax parsing before excessive depth or event work."""
    depth = 0
    events = yaml.parse(text, Loader=yaml.SafeLoader)
    try:
        for count, event in enumerate(events, start=1):
            if isinstance(event, yaml.events.CollectionStartEvent):
                depth += 1
            elif isinstance(event, yaml.events.CollectionEndEvent):
                depth -= 1
            if depth > _MAX_YAML_COLLECTION_DEPTH or count > _MAX_YAML_EVENTS:
                return False
        return True
    finally:
        events.close()


def _reference_findings(path: str, payload: bytes) -> list[SkillPackageFinding]:
    """Check textual reference bytes, not semantic accuracy or external links."""
    suffix = Path(path).suffix.lower()
    if suffix not in _TEXT_REFERENCE_SUFFIXES:
        return []
    if len(payload) > _MAX_REFERENCE_TEXT_BYTES:
        return [_finding("reference_content_limit", "textual reference exceeds the eight MiB parsing limit", path)]
    try:
        text = payload.decode("utf-8-sig")
        if not text.strip():
            return [_finding("empty_reference", "textual reference must contain content", path)]
        if suffix == ".json":
            json.loads(text, parse_int=str, parse_constant=_reject_json_constant)
        elif suffix in {".yaml", ".yml"} and not _yaml_within_work_budget(text):
            return [_finding("reference_content_limit", "YAML reference exceeds the syntax work budget", path)]
    except UnicodeDecodeError:
        return [_finding("invalid_reference_utf8", "textual reference must be UTF-8", path)]
    except (ValueError, yaml.YAMLError, RecursionError):
        return [_finding("invalid_reference_format", "structured reference must be parseable", path)]
    return []


def _package_policy_findings(
    captured: dict[str, bytes], policy: SkillValidationPolicy, *, capture_complete: bool = True
) -> list[SkillPackageFinding]:
    """Apply policy to the same safely captured bytes that bind the candidate."""
    findings = [
        _finding("required_file_missing", "selected policy requires a readable regular file", path)
        for path in policy.required_files
        if capture_complete and path not in captured
    ]
    if policy.check_reference_content:
        for path, payload in sorted(captured.items()):
            if path.startswith("references/"):
                findings.extend(_reference_findings(path, payload))
    return findings


def _read_regular_bytes(parent_fd: int, name: str, *, byte_limit: int | None = None) -> tuple[bytes, bool]:
    """Reject known special entries before opening and verify the opened descriptor."""
    value = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if not stat.S_ISREG(value.st_mode):
        raise OSError(f"not a regular file: {name}")
    limit = _MAX_PACKAGE_FILE_BYTES if byte_limit is None else min(byte_limit, _MAX_PACKAGE_FILE_BYTES)
    if value.st_size > limit:
        raise _CaptureBudgetExceeded("package file exceeds capture byte budget")
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(name, flags, dir_fd=parent_fd)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise OSError(f"not a regular file: {name}")
        if before.st_size > limit:
            raise _CaptureBudgetExceeded("package file exceeds capture byte budget")
        chunks: list[bytes] = []
        size = 0
        while chunk := os.read(descriptor, min(1024 * 1024, limit - size + 1)):
            size += len(chunk)
            if size > limit:
                raise _CaptureBudgetExceeded("package file exceeds capture byte budget")
            chunks.append(chunk)
        after = os.fstat(descriptor)
        stable = (before.st_size, before.st_mtime_ns, before.st_ino) == (
            after.st_size,
            after.st_mtime_ns,
            after.st_ino,
        )
        return b"".join(chunks), stable
    finally:
        os.close(descriptor)


def _open_directory_tree(path: Path) -> int:
    """Open every absolute path component without following symbolic links."""

    directory_flag = getattr(os, "O_DIRECTORY", None)
    nofollow_flag = getattr(os, "O_NOFOLLOW", None)
    if directory_flag is None or nofollow_flag is None or os.open not in os.supports_dir_fd:
        raise _UnsupportedSafeTraversal("safe descriptor-relative traversal is unavailable")
    flags = os.O_RDONLY | directory_flag | nofollow_flag
    absolute = path.absolute()
    descriptor = os.open(absolute.anchor, flags)
    traversal_completed = False
    try:
        for component in absolute.parts[1:]:
            child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        traversal_completed = True
        return descriptor
    finally:
        if not traversal_completed:
            os.close(descriptor)


def _finding(code: str, message: str, *refs: str) -> SkillPackageFinding:
    return SkillPackageFinding(
        code=code,
        severity=ValidationSeverity.BLOCKER,
        message=message,
        evidence_refs=tuple(refs),
    )


def _source_changed_finding(relative_directory: Path) -> SkillPackageFinding:
    references = (relative_directory.as_posix(),) if relative_directory.parts else ()
    return _finding("source_changed", "package directory changed during validation", *references)


def _candidate(package_root: Path, source_revision: str, files: list[PackageManifestFile]) -> PackageCandidateIdentity:
    content_sha256 = candidate_content_sha256(files)
    return PackageCandidateIdentity(
        package_id=_candidate_package_id(package_root.name, content_sha256),
        source_revision=source_revision,
        content_sha256=content_sha256,
    )


def _regular_file(
    parent_fd: int, relative: Path, role: PackageFileRole, *, byte_limit: int | None = None
) -> tuple[PackageManifestFile | None, SkillPackageFinding | None, bytes | None]:
    relative_text = relative.as_posix()
    try:
        relative_text.encode("utf-8")
        require_portable_restore_path(relative_text)
    except (ContractError, UnicodeError):
        return None, _finding("invalid_package_path", "package filenames must be portable POSIX paths"), None
    name = relative.name
    if unsafe_package_file_reason(name) is not None:
        return (
            None,
            _finding("unsafe_package_file", "credential-like files cannot enter a package", relative_text),
            None,
        )
    try:
        if byte_limit is not None and byte_limit < _MAX_PACKAGE_FILE_BYTES:
            payload, stable = _read_regular_bytes(parent_fd, name, byte_limit=byte_limit)
        else:
            payload, stable = _read_regular_bytes(parent_fd, name)
    except _CaptureBudgetExceeded:
        return None, _finding("package_resource_limit", "package exceeds capture byte budget", relative_text), None
    except OSError:
        return (
            None,
            _finding("unreadable_package_file", "package file must remain a readable regular file", relative_text),
            None,
        )
    if not stable:
        return None, _finding("source_changed", "package source changed during validation", relative_text), None
    return (
        PackageManifestFile(
            path=relative_text,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            role=role,
        ),
        None,
        payload,
    )


def _scan_files(
    package_root: Path, policy: SkillValidationPolicy
) -> tuple[list[PackageManifestFile], list[SkillPackageFinding], dict[str, bytes]]:
    """Return sorted file records, safety findings and bytes captured through directory descriptors."""
    files: list[PackageManifestFile] = []
    findings: list[SkillPackageFinding] = []
    captured: dict[str, bytes] = {}
    resource_count = 0
    total_bytes = 0
    capture_stopped = False
    try:
        root_fd = _open_directory_tree(package_root)
    except _UnsupportedSafeTraversal:
        return (
            files,
            [_finding("unsupported_platform", "host cannot enforce safe descriptor-relative traversal")],
            captured,
        )
    except OSError:
        return (
            files,
            [_finding("unreadable_package_root", "package root must support safe descriptor traversal")],
            captured,
        )

    def visit(directory_fd: int, relative_directory: Path, depth: int) -> None:
        """Walk one directory safely, accumulating captured files and policy or source-drift findings."""
        nonlocal resource_count, total_bytes, capture_stopped
        before = os.fstat(directory_fd)
        try:
            entries = []
            with os.scandir(directory_fd) as iterator:
                for entry in iterator:
                    resource_count += 1
                    if resource_count > _MAX_PACKAGE_RESOURCES:
                        findings.append(_finding("package_resource_limit", "package exceeds capture resource budget"))
                        capture_stopped = True
                        return
                    entries.append(entry)
            entries.sort(key=lambda entry: entry.name)
        except OSError:
            findings.append(
                _finding(
                    "unreadable_package_directory",
                    "package directory must remain readable",
                    relative_directory.as_posix(),
                )
            )
            return
        for entry in entries:
            if capture_stopped:
                return
            relative_path = relative_directory / entry.name
            relative = relative_path.as_posix()
            try:
                relative.encode("utf-8")
                require_portable_restore_path(relative)
            except (ContractError, UnicodeError):
                findings.append(_finding("invalid_package_path", "package filenames must be portable POSIX paths"))
                continue
            if entry.name.lower() in UNSAFE_PACKAGE_DIRECTORIES:
                findings.append(
                    _finding(
                        "unsafe_package_directory",
                        "runtime and source-control directories cannot enter a package",
                        relative,
                    )
                )
                continue
            if entry.is_symlink():
                findings.append(_finding("symlink_not_allowed", "package paths must not be symbolic links", relative))
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth >= _MAX_PACKAGE_DIRECTORY_DEPTH:
                    findings.append(
                        _finding(
                            "package_depth_exceeded",
                            f"package directory depth exceeds {_MAX_PACKAGE_DIRECTORY_DEPTH}",
                            relative,
                        )
                    )
                    continue
                try:
                    child_fd = os.open(
                        entry.name,
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=directory_fd,
                    )
                except OSError:
                    findings.append(
                        _finding("unreadable_package_directory", "package directory must remain readable", relative)
                    )
                    continue
                try:
                    visit(child_fd, relative_path, depth + 1)
                finally:
                    os.close(child_fd)
                continue
            if (
                relative_path.parts[0] == "references"
                and policy.max_reference_depth is not None
                and len(relative_path.parts) - 1 > policy.max_reference_depth
            ):
                findings.append(
                    _finding(
                        "reference_depth_exceeded",
                        "reference depth "
                        f"{len(relative_path.parts) - 1} exceeds configured limit {policy.max_reference_depth}",
                        relative,
                    )
                )
            record, finding, payload = _regular_file(
                directory_fd,
                relative_path,
                _file_role(relative_path.as_posix()),
                byte_limit=_MAX_PACKAGE_TOTAL_BYTES - total_bytes,
            )
            if record is not None and payload is not None:
                total_bytes += len(payload)
                files.append(record)
                captured[relative] = payload
            if finding is not None:
                findings.append(finding)
                if finding.code in _INCOMPLETE_CAPTURE_CODES:
                    capture_stopped = True
                    return
        after = os.fstat(directory_fd)
        if (before.st_mtime_ns, before.st_ino) != (after.st_mtime_ns, after.st_ino):
            findings.append(_source_changed_finding(relative_directory))

    try:
        visit(root_fd, Path(), 0)
    finally:
        os.close(root_fd)
    files.sort(key=lambda item: item.path)
    return files, findings, captured


def _restore_path_findings(files: list[PackageManifestFile]) -> list[SkillPackageFinding]:
    """Reject a capture that cannot retain distinct names on supported hosts."""

    try:
        require_distinct_portable_restore_paths(tuple(item.path for item in files), include_parents=True)
    except ContractError as error:
        refs = tuple(item for item in error.details if isinstance(item, str))
        return [_finding("invalid_package_path", "package paths must remain distinct on portable restore", *refs)]
    return []


def _frontmatter_type_findings(frontmatter: dict[str, object]) -> list[SkillPackageFinding]:
    """Check the portable types of optional frontmatter fields."""
    findings: list[SkillPackageFinding] = []
    for key in ("license", "compatibility", "allowed-tools"):
        if key in frontmatter and not isinstance(frontmatter[key], str):
            findings.append(_finding("invalid_frontmatter_value", f"frontmatter {key} must be a string", "SKILL.md"))
    metadata = frontmatter.get("metadata")
    if "metadata" in frontmatter and (
        not isinstance(metadata, dict)
        or any(not isinstance(key, str) or not isinstance(value, str) for key, value in metadata.items())
    ):
        findings.append(
            _finding(
                "invalid_frontmatter_value",
                "frontmatter metadata must map string keys to string values",
                "SKILL.md",
            )
        )
    return findings


def _validate_ir(
    package_root: Path,
    skill_text: str,
    ir: SkillIR,
    policy: SkillValidationPolicy,
) -> tuple[SkillIdentity | None, list[SkillPackageFinding]]:
    findings: list[SkillPackageFinding] = []
    if not ir.name_declared:
        findings.append(_finding("missing_name", "SKILL.md frontmatter requires a non-empty name", "SKILL.md"))
    elif ir.name != package_root.name:
        findings.append(_finding("name_mismatch", "skill name must match the package directory", "SKILL.md"))
    if not ir.description:
        findings.append(_finding("missing_description", "SKILL.md frontmatter requires a description", "SKILL.md"))
    unknown = sorted(set(ir.frontmatter) - policy.allowed_frontmatter)
    if unknown:
        findings.append(
            _finding(
                "unknown_frontmatter",
                f"unsupported frontmatter keys: {render_untrusted_identifiers(unknown)}",
                "SKILL.md",
            )
        )
    findings.extend(_frontmatter_type_findings(ir.frontmatter))
    if policy.max_entrypoint_lines is not None:
        line_count = len(skill_text.splitlines())
        if line_count > policy.max_entrypoint_lines:
            findings.append(
                _finding(
                    "entrypoint_line_budget_exceeded",
                    f"SKILL.md has {line_count} lines; configured limit is {policy.max_entrypoint_lines}",
                    "SKILL.md",
                )
            )
    identity: SkillIdentity | None = None
    if ir.name_declared and ir.name and ir.description and ir.name == package_root.name:
        try:
            identity = SkillIdentity(package_id=ir.name, name=ir.name, version=ir.version)
        except ValueError:
            findings.append(_finding("invalid_identity", "skill name or version is invalid", "SKILL.md"))
    return identity, findings


def _captured_skill_identity(
    root: Path,
    payload: bytes | None,
    policy: SkillValidationPolicy,
) -> tuple[SkillIdentity | None, list[SkillPackageFinding]]:
    """Apply existing entrypoint semantics to already captured bytes only."""
    try:
        if payload is None:
            raise OSError("SKILL.md was not captured as a regular file")
        text = payload.decode("utf-8")
        return _validate_ir(root, text, build_skill_ir(root / "SKILL.md", text=text), policy)
    except UnclosedFrontmatterError:
        return None, [_finding("invalid_frontmatter", "SKILL.md requires closed frontmatter", "SKILL.md")]
    except UnicodeDecodeError:
        return None, [_finding("invalid_utf8", "SKILL.md must be UTF-8", "SKILL.md")]
    except OSError:
        return None, [_finding("unreadable_skill_md", "SKILL.md must remain a readable regular file", "SKILL.md")]
    except (ValueError, yaml.YAMLError, RecursionError):
        return None, [_finding("invalid_frontmatter", "SKILL.md frontmatter must be valid YAML", "SKILL.md")]


def validate_skill_package(
    package_root: Path,
    *,
    source_revision: str,
    policy: SkillValidationPolicy | None = None,
) -> SkillPackageValidation:
    """Validate a package without executing it or mutating its source tree."""

    active_policy = policy if policy is not None else SkillValidationPolicy()
    policy_findings = _policy_findings(active_policy)
    if policy_findings:
        return SkillPackageValidation(status="blocked", findings=tuple(policy_findings))
    root = package_root.absolute()
    findings: list[SkillPackageFinding] = []
    files: list[PackageManifestFile] = []
    identity: SkillIdentity | None = None
    revision_is_valid = bool(_SOURCE_REVISION_RE.fullmatch(source_revision))
    if not revision_is_valid:
        findings.append(
            _finding("invalid_source_revision", "source revision must be a 40-character lowercase hexadecimal digest")
        )
    if not package_root.exists() or not package_root.is_dir() or package_root.is_symlink():
        findings.append(_finding("invalid_package_root", "package root must be a regular directory"))
    else:
        try:
            root.name.encode("utf-8")
        except UnicodeError:
            findings.append(_finding("invalid_package_path", "package directory name must be valid UTF-8"))
        if not _PACKAGE_ID_RE.fullmatch(root.name):
            findings.append(
                _finding("invalid_package_root", "package directory must use a portable package identifier")
            )
        skill_md = root / "SKILL.md"
        if not skill_md.exists() or not skill_md.is_file() or skill_md.is_symlink():
            findings.append(_finding("missing_skill_md", "package requires a regular SKILL.md", "SKILL.md"))
        else:
            files, file_findings, captured = _scan_files(root, active_policy)
            findings.extend(file_findings)
            findings.extend(_restore_path_findings(files))
            capture_incomplete = any(finding.code in _INCOMPLETE_CAPTURE_CODES for finding in file_findings)
            findings.extend(_package_policy_findings(captured, active_policy, capture_complete=not capture_incomplete))
            if "SKILL.md" in captured or not capture_incomplete:
                identity, ir_findings = _captured_skill_identity(root, captured.get("SKILL.md"), active_policy)
                findings.extend(ir_findings)
    candidate = _candidate(root, source_revision, files) if revision_is_valid else None
    status: Literal["pass", "blocked"] = (
        "blocked" if any(item.severity is ValidationSeverity.BLOCKER for item in findings) else "pass"
    )
    return SkillPackageValidation(
        candidate=candidate,
        status=status,
        identity=identity,
        files=tuple(files),
        findings=tuple(findings),
    )


__all__ = ["SkillValidationPolicy", "validate_skill_package"]
