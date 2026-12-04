"""Filesystem-safe validation for standalone Agent Skills packages."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field
from operator import attrgetter
from pathlib import Path
from typing import Final, Literal

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.package_safety import UNSAFE_PACKAGE_DIRECTORIES, unsafe_package_file_reason
from skills_sdk.core.paths import (
    require_distinct_portable_restore_paths,
    require_portable_restore_path,
)
from skills_sdk.models.package import PackageCandidateIdentity, SkillIdentity, _candidate_package_id
from skills_sdk.models.packaging import PackageFileRole, PackageManifestFile, _file_role
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity
from skills_sdk.validation._skill_policy import (
    SkillValidationPolicy,
    _captured_skill_identity,
    _finding,
    _package_policy_findings,
    _policy_findings,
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


class _UnsupportedSafeTraversal(OSError):
    """The host cannot enforce descriptor-relative no-follow traversal."""


class _CaptureBudgetExceeded(OSError):
    """Untrusted capture would exceed the standalone resource budget."""


def _read_regular_bytes(parent_fd: int, name: str, *, byte_limit: int | None = None) -> tuple[bytes, bool]:
    """Reject known special entries before opening and verify the opened descriptor."""
    value = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    limit = _MAX_PACKAGE_FILE_BYTES if byte_limit is None else min(byte_limit, _MAX_PACKAGE_FILE_BYTES)
    _require_bounded_regular(value, name, limit)
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(name, flags, dir_fd=parent_fd)
    try:
        return _read_captured_descriptor(descriptor, name, limit)
    finally:
        os.close(descriptor)


def _require_bounded_regular(metadata: os.stat_result, name: str, limit: int) -> None:
    if not stat.S_ISREG(metadata.st_mode):
        raise OSError(f"not a regular file: {name}")
    if metadata.st_size > limit:
        raise _CaptureBudgetExceeded("package file exceeds capture byte budget")


def _read_captured_descriptor(descriptor: int, name: str, limit: int) -> tuple[bytes, bool]:
    before = os.fstat(descriptor)
    _require_bounded_regular(before, name, limit)
    payload = _read_file_payload(descriptor, limit)
    after = os.fstat(descriptor)
    return payload, _file_identity(before) == _file_identity(after)


def _read_file_payload(descriptor: int, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := os.read(descriptor, min(1024 * 1024, limit - size + 1)):
        size += len(chunk)
        if size > limit:
            raise _CaptureBudgetExceeded("package file exceeds capture byte budget")
        chunks.append(chunk)
    return b"".join(chunks)


def _file_identity(metadata: os.stat_result) -> tuple[int, int, int]:
    return metadata.st_size, metadata.st_mtime_ns, metadata.st_ino


def _open_directory_tree(path: Path) -> int:
    """Open every absolute path component without following symbolic links."""
    flags = _traversal_flags()
    absolute = path.absolute()
    return _walk_directory_path(absolute, flags)


def _traversal_flags() -> int:
    directory_flag = getattr(os, "O_DIRECTORY", None)
    nofollow_flag = getattr(os, "O_NOFOLLOW", None)
    if directory_flag is None or nofollow_flag is None or os.open not in os.supports_dir_fd:
        raise _UnsupportedSafeTraversal("safe descriptor-relative traversal is unavailable")
    return os.O_RDONLY | directory_flag | nofollow_flag


def _walk_directory_path(absolute: Path, flags: int) -> int:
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


type _CapturedFile = tuple[PackageManifestFile | None, SkillPackageFinding | None, bytes | None]
type _CapturedSkill = tuple[list[PackageManifestFile], list[SkillPackageFinding], dict[str, bytes]]


def _regular_file(
    parent_fd: int, relative: Path, role: PackageFileRole, *, byte_limit: int | None = None
) -> _CapturedFile:
    relative_text = relative.as_posix()
    if not _portable_capture_path(relative_text):
        return _invalid_capture_path()
    if unsafe_package_file_reason(relative.name) is not None:
        return (
            None,
            _finding("unsafe_package_file", "credential-like files cannot enter a package", relative_text),
            None,
        )
    return _capture_file(parent_fd, relative.name, relative_text, role, byte_limit)


def _portable_capture_path(path: str) -> bool:
    try:
        path.encode("utf-8")
        require_portable_restore_path(path)
    except (ContractError, UnicodeError):
        return False
    return True


def _invalid_capture_path() -> _CapturedFile:
    return None, _finding("invalid_package_path", "package filenames must be portable POSIX paths"), None


def _capture_file(parent: int, name: str, path: str, role: PackageFileRole, limit: int | None) -> _CapturedFile:
    try:
        payload, stable = _read_capture_bytes(parent, name, limit)
    except _CaptureBudgetExceeded:
        return None, _finding("package_resource_limit", "package exceeds capture byte budget", path), None
    except OSError:
        return None, _finding("unreadable_package_file", "package file must remain a readable regular file", path), None
    if not stable:
        return None, _finding("source_changed", "package source changed during validation", path), None
    return _manifest_file(path, payload, role), None, payload


def _read_capture_bytes(parent: int, name: str, limit: int | None) -> tuple[bytes, bool]:
    if limit is not None and limit < _MAX_PACKAGE_FILE_BYTES:
        return _read_regular_bytes(parent, name, byte_limit=limit)
    return _read_regular_bytes(parent, name)


def _manifest_file(path: str, payload: bytes, role: PackageFileRole) -> PackageManifestFile:
    return PackageManifestFile(
        path=path, sha256=hashlib.sha256(payload).hexdigest(), size_bytes=len(payload), role=role
    )


def _scan_files(package_root: Path, policy: SkillValidationPolicy) -> _CapturedSkill:
    """Capture sorted files, findings, and payload bytes through directory descriptors."""
    capture = _SkillCapture(policy)
    try:
        root_fd = _open_directory_tree(package_root)
    except _UnsupportedSafeTraversal:
        return [], [_finding("unsupported_platform", "host cannot enforce safe descriptor-relative traversal")], {}
    except OSError:
        return [], [_finding("unreadable_package_root", "package root must support safe descriptor traversal")], {}
    try:
        capture._visit(root_fd, Path(), 0)
    finally:
        os.close(root_fd)
    capture.files.sort(key=attrgetter("path"))
    return capture.files, capture.findings, capture.captured


@dataclass
class _SkillCapture:
    policy: SkillValidationPolicy
    files: list[PackageManifestFile] = field(default_factory=list)
    findings: list[SkillPackageFinding] = field(default_factory=list)
    captured: dict[str, bytes] = field(default_factory=dict)
    resource_count: int = 0
    total_bytes: int = 0
    stopped: bool = False

    def _visit(self, descriptor: int, relative: Path, depth: int) -> None:
        before = os.fstat(descriptor)
        entries = self._directory_entries(descriptor, relative)
        if entries is None:
            return
        if not self._visit_entries(descriptor, relative, entries, depth):
            return
        after = os.fstat(descriptor)
        if (before.st_mtime_ns, before.st_ino) != (after.st_mtime_ns, after.st_ino):
            self.findings.append(_source_changed_finding(relative))

    def _visit_entries(self, descriptor: int, relative: Path, entries: list[os.DirEntry[str]], depth: int) -> bool:
        for entry in entries:
            if self.stopped:
                return False
            if not self._visit_entry(descriptor, relative / entry.name, entry, depth):
                return False
        return True

    def _directory_entries(self, descriptor: int, relative: Path) -> list[os.DirEntry[str]] | None:
        try:
            with os.scandir(descriptor) as iterator:
                return self._collect_entries(iterator)
        except OSError:
            self.findings.append(_unreadable_directory(relative))
            return None

    def _collect_entries(self, iterator: Iterator[os.DirEntry[str]]) -> list[os.DirEntry[str]] | None:
        entries: list[os.DirEntry[str]] = []
        for entry in iterator:
            self.resource_count += 1
            if self.resource_count > _MAX_PACKAGE_RESOURCES:
                self.findings.append(_finding("package_resource_limit", "package exceeds capture resource budget"))
                self.stopped = True
                return None
            entries.append(entry)
        return sorted(entries, key=attrgetter("name"))

    def _visit_entry(self, parent: int, path: Path, entry: os.DirEntry[str], depth: int) -> bool:
        problem = _entry_path_finding(path, entry)
        if problem is not None:
            self.findings.append(problem)
            return True
        if entry.is_dir(follow_symlinks=False):
            self._visit_subdirectory(parent, path, depth)
            return True
        self._capture_leaf(parent, path)
        return not self.stopped

    def _visit_subdirectory(self, parent: int, path: Path, depth: int) -> None:
        if depth >= _MAX_PACKAGE_DIRECTORY_DEPTH:
            self.findings.append(_directory_depth_finding(path))
            return
        try:
            child = _open_child_directory(parent, path.name)
        except OSError:
            self.findings.append(_unreadable_directory(path))
            return
        try:
            self._visit(child, path, depth + 1)
        finally:
            os.close(child)

    def _capture_leaf(self, parent: int, path: Path) -> None:
        if depth_finding := _reference_depth_finding(path, self.policy.max_reference_depth):
            self.findings.append(depth_finding)
        relative = path.as_posix()
        result = _regular_file(
            parent, path, _file_role(relative), byte_limit=_MAX_PACKAGE_TOTAL_BYTES - self.total_bytes
        )
        self._retain_file(relative, result)

    def _retain_file(self, path: str, result: _CapturedFile) -> None:
        record, finding, payload = result
        if record is not None and payload is not None:
            self.total_bytes += len(payload)
            self.files.append(record)
            self.captured[path] = payload
        if finding is not None:
            self.findings.append(finding)
            self.stopped = _capture_failed(finding)


def _capture_failed(finding: SkillPackageFinding) -> bool:
    return finding.code in _INCOMPLETE_CAPTURE_CODES


def _open_child_directory(parent: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    return os.open(name, flags, dir_fd=parent)


def _unreadable_directory(path: Path) -> SkillPackageFinding:
    return _finding("unreadable_package_directory", "package directory must remain readable", path.as_posix())


def _directory_depth_finding(path: Path) -> SkillPackageFinding:
    return _finding(
        "package_depth_exceeded", f"package directory depth exceeds {_MAX_PACKAGE_DIRECTORY_DEPTH}", path.as_posix()
    )


def _entry_path_finding(path: Path, entry: os.DirEntry[str]) -> SkillPackageFinding | None:
    relative = path.as_posix()
    if not _portable_capture_path(relative):
        return _finding("invalid_package_path", "package filenames must be portable POSIX paths")
    if entry.name.lower() in UNSAFE_PACKAGE_DIRECTORIES:
        return _finding(
            "unsafe_package_directory", "runtime and source-control directories cannot enter a package", relative
        )
    if entry.is_symlink():
        return _finding("symlink_not_allowed", "package paths must not be symbolic links", relative)
    return None


def _reference_depth_finding(path: Path, limit: int | None) -> SkillPackageFinding | None:
    depth = len(path.parts) - 1
    if path.parts[0] != "references" or limit is None or depth <= limit:
        return None
    return _finding(
        "reference_depth_exceeded", f"reference depth {depth} exceeds configured limit {limit}", path.as_posix()
    )


def _restore_path_findings(files: list[PackageManifestFile]) -> list[SkillPackageFinding]:
    """Reject a capture that cannot retain distinct names on supported hosts."""

    try:
        require_distinct_portable_restore_paths(tuple(item.path for item in files), include_parents=True)
    except ContractError as error:
        refs = tuple(item for item in error.details if isinstance(item, str))
        return [_finding("invalid_package_path", "package paths must remain distinct on portable restore", *refs)]
    return []


def validate_skill_package(
    package_root: Path,
    *,
    source_revision: str,
    policy: SkillValidationPolicy | None = None,
) -> SkillPackageValidation:
    """Validate captured package content and return its candidate evidence."""
    active_policy = policy if policy is not None else SkillValidationPolicy()
    policy_findings = _policy_findings(active_policy)
    if policy_findings:
        return SkillPackageValidation(status="blocked", findings=tuple(policy_findings))
    return _validate_captured_package(package_root, source_revision, active_policy)


def _validate_captured_package(
    package_root: Path, revision: str, policy: SkillValidationPolicy
) -> SkillPackageValidation:
    root = package_root.absolute()
    inspection = _SkillInspection()
    revision_is_valid = bool(_SOURCE_REVISION_RE.fullmatch(revision))
    if not revision_is_valid:
        inspection.findings.append(_invalid_source_revision())
    if _plain_directory(package_root):
        _inspect_entrypoint(root, policy, inspection)
    else:
        inspection.findings.append(_finding("invalid_package_root", "package root must be a regular directory"))
    candidate = _candidate(root, revision, inspection.files) if revision_is_valid else None
    return inspection._result(candidate)


@dataclass
class _SkillInspection:
    files: list[PackageManifestFile] = field(default_factory=list)
    findings: list[SkillPackageFinding] = field(default_factory=list)
    identity: SkillIdentity | None = None

    def _result(self, candidate: PackageCandidateIdentity | None) -> SkillPackageValidation:
        return SkillPackageValidation(
            candidate=candidate,
            status=_validation_status(self.findings),
            identity=self.identity,
            files=tuple(self.files),
            findings=tuple(self.findings),
        )


def _validation_status(findings: list[SkillPackageFinding]) -> Literal["pass", "blocked"]:
    return "blocked" if any(item.severity is ValidationSeverity.BLOCKER for item in findings) else "pass"


def _invalid_source_revision() -> SkillPackageFinding:
    return _finding("invalid_source_revision", "source revision must be a 40-character lowercase hexadecimal digest")


def _plain_directory(path: Path) -> bool:
    return path.exists() and path.is_dir() and not path.is_symlink()


def _plain_entrypoint(path: Path) -> bool:
    return path.exists() and path.is_file() and not path.is_symlink()


def _inspect_entrypoint(root: Path, policy: SkillValidationPolicy, inspection: _SkillInspection) -> None:
    inspection.findings.extend(_root_name_findings(root))
    if not _plain_entrypoint(root / "SKILL.md"):
        inspection.findings.append(_finding("missing_skill_md", "package requires a regular SKILL.md", "SKILL.md"))
        return
    _inspect_package_files(root, policy, inspection)


def _root_name_findings(root: Path) -> list[SkillPackageFinding]:
    findings: list[SkillPackageFinding] = []
    try:
        root.name.encode("utf-8")
    except UnicodeError:
        findings.append(_finding("invalid_package_path", "package directory name must be valid UTF-8"))
    if not _PACKAGE_ID_RE.fullmatch(root.name):
        findings.append(_finding("invalid_package_root", "package directory must use a portable package identifier"))
    return findings


def _inspect_package_files(root: Path, policy: SkillValidationPolicy, inspection: _SkillInspection) -> None:
    files, file_findings, captured = _scan_files(root, policy)
    inspection.files = files
    inspection.findings.extend(file_findings)
    inspection.findings.extend(_restore_path_findings(files))
    capture_complete = not any(map(_capture_failed, file_findings))
    inspection.findings.extend(_package_policy_findings(captured, policy, capture_complete=capture_complete))
    if "SKILL.md" in captured or capture_complete:
        identity, ir_findings = _captured_skill_identity(root, captured.get("SKILL.md"), policy)
        inspection.identity = identity
        inspection.findings.extend(ir_findings)


__all__ = ["SkillValidationPolicy", "validate_skill_package"]
