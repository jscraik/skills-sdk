"""Digest-bound maintenance of an existing host SKILL.md, never package install."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import uuid
from collections.abc import Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from yaml import YAMLError

from skills_sdk.host._entrypoint_files import (
    CapturedFile,
    _capture,
    _exchange,
    _locked_file,
    _opened_directories,
    _remove_captured,
    _remove_owned,
    _same_published,
    _same_snapshot,
    _write_snapshot,
    _write_stage,
)
from skills_sdk.models.maintenance import EntrypointMaintenanceBlocker, EntrypointMaintenanceResult
from skills_sdk.validation.skill_ir import read_frontmatter
from skills_sdk.validation.skill_package import _open_directory_tree

_LOCK_ROOT = Path(tempfile.gettempdir()).resolve(strict=True) / f"skills-sdk-{os.getuid()}"


class EntrypointRequest(BaseModel):
    """Local-only host arguments; never a portable receipt or authorization grant."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    source: Path
    target: Path
    backup_root: Path
    expected_source: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_current: str = Field(pattern=r"^[a-f0-9]{64}$")
    supporting_document: bool = False


def _lock_name(target_parent: int, target_name: str) -> str:
    """Return one host-stable cooperative lock name for an opened target."""
    parent = os.fstat(target_parent)
    identity = f"{parent.st_dev}:{parent.st_ino}:{target_name}".encode()
    lock_key = hashlib.sha256(identity).hexdigest()[:32]
    return f".skills-sdk-entrypoint-{os.getuid()}-{lock_key}.lock"


def _validated_lock_root() -> int:
    """Open the host-provided per-user temporary directory for lock files."""
    with suppress(FileExistsError):
        _LOCK_ROOT.mkdir(mode=0o700)
    descriptor = _open_directory_tree(_LOCK_ROOT)
    observed = os.fstat(descriptor)
    if observed.st_uid != os.getuid() or stat.S_IMODE(observed.st_mode) & 0o077:
        os.close(descriptor)
        raise ValueError("runtime lock directory must be private and owned by the current user")
    return descriptor


def _validated_entrypoint(parent: int, expected_name: str) -> CapturedFile:
    captured = _capture(parent, "SKILL.md")
    _validate_entrypoint(captured, expected_name)
    return captured


def _validate_entrypoint(captured: CapturedFile, expected_name: str) -> None:
    """Validate the exact captured entrypoint bytes selected for use."""
    try:
        metadata, _body, closed = read_frontmatter(captured.data.decode("utf-8"))
    except (RecursionError, UnicodeError, YAMLError) as exc:
        raise ValueError("entrypoint metadata is malformed") from exc
    description = metadata.get("description")
    if not closed or metadata.get("name") != expected_name:
        raise ValueError("entrypoint must declare the existing target skill name")
    if not _nonempty_description(description):
        raise ValueError("entrypoint must contain a non-empty description")


def _nonempty_description(description: object) -> bool:
    return isinstance(description, str) and bool(description.strip())


def _source(request: EntrypointRequest, parent: int, target_parent: int) -> CapturedFile:
    """Capture and validate the selected maintained source file."""
    _validate_source_names(request)
    captured = _capture(parent, request.source.name)
    if captured.digest != request.expected_source:
        raise ValueError("source digest differs from the selected candidate")
    expected_name = request.target.parent.name
    if request.supporting_document:
        _validate_supporting_document(captured)
        _validated_entrypoint(parent, expected_name)
        _validated_entrypoint(target_parent, expected_name)
    else:
        _validate_entrypoint(captured, expected_name)
    return captured


def _validate_source_names(request: EntrypointRequest) -> None:
    if request.source.name != request.target.name:
        raise ValueError("source and target must name the same existing file")
    if request.supporting_document:
        if not _is_supporting_source(request.source):
            raise ValueError("supporting-document maintenance accepts only sibling Markdown documents")
    elif request.source.name != "SKILL.md":
        raise ValueError("maintenance accepts only existing SKILL.md entrypoints")


def _is_supporting_source(path: Path) -> bool:
    return path.suffix == ".md" and path.name != "SKILL.md"


def _validate_supporting_document(captured: CapturedFile) -> None:
    _require_document_mode(captured)
    try:
        text = captured.data.decode("utf-8")
    except UnicodeError as exc:
        raise ValueError("supporting documents must be valid UTF-8 text") from exc
    if "\x00" in text:
        raise ValueError("supporting documents must be valid UTF-8 text")


def _require_document_mode(captured: CapturedFile) -> None:
    if captured.mode & 0o111:
        raise ValueError("supporting documents must not be executable")


def check_entrypoint(request: EntrypointRequest) -> EntrypointMaintenanceResult:
    """Return matching or repairable; reject unexpected state without writing."""
    request = EntrypointRequest.model_validate(dict(request))
    _validate_backup_root(request)
    with _opened_directories(request.source.parent, request.target.parent) as parents:
        source_parent, target_parent = parents
        source = _source(request, source_parent, target_parent)
        current = _current_target(request, target_parent)
        if current.digest == source.digest:
            return EntrypointMaintenanceResult(status="matching")
        if current.digest != request.expected_current:
            raise ValueError("runtime digest differs from the approved repair input")
        return EntrypointMaintenanceResult(status="repairable")


def _current_target(request: EntrypointRequest, parent: int) -> CapturedFile:
    current = _capture(parent, request.target.name)
    if request.supporting_document:
        _require_document_mode(current)
    return current


def _validate_private_backup_root(descriptor: int) -> None:
    """Require sensitive recovery state to remain in a caller-private directory."""
    observed = os.fstat(descriptor)
    if observed.st_uid != os.geteuid() or stat.S_IMODE(observed.st_mode) & 0o077:
        raise ValueError("backup root must be private and owned by the current effective user")


def _validate_backup_root(request: EntrypointRequest) -> None:
    backup = request.backup_root.resolve(strict=True)
    backup_parent = _open_directory_tree(backup)
    try:
        _validate_private_backup_root(backup_parent)
    finally:
        os.close(backup_parent)
    for package_root in (request.source.parent.resolve(strict=True), request.target.parent.resolve(strict=True)):
        if backup == package_root or backup.is_relative_to(package_root):
            raise ValueError("backup root must be outside source and runtime package trees")


def _verify_parents(request: EntrypointRequest, parents: tuple[int, int, int]) -> None:
    """Verify that each request directory still has its captured identity."""
    for path, original in zip(
        (request.source.parent, request.target.parent, request.backup_root), parents, strict=True
    ):
        reopened = _open_directory_tree(path)
        try:
            current, expected = os.fstat(reopened), os.fstat(original)
            if (current.st_dev, current.st_ino) != (expected.st_dev, expected.st_ino):
                raise ValueError("source, runtime, or backup directory was replaced")
        finally:
            os.close(reopened)


@dataclass(slots=True)
class _Publication:
    request: EntrypointRequest
    parents: tuple[int, int, int]
    source: CapturedFile
    current: CapturedFile
    stage_name: str
    backup_name: str
    recovery_name: str
    retain_stage: bool = False

    @property
    def target_parent(self) -> int:
        return self.parents[1]

    @property
    def backup_parent(self) -> int:
        return self.parents[2]


def _publication(
    request: EntrypointRequest, parents: tuple[int, int, int], source: CapturedFile, current: CapturedFile
) -> _Publication:
    operation = uuid.uuid4().hex
    key = hashlib.sha256(os.fsencode(request.target)).hexdigest()[:16]
    return _Publication(
        request,
        parents,
        source,
        current,
        stage_name=f".skills-sdk-stage-{operation}",
        backup_name=f"entrypoint-{key}-{operation}.bak",
        recovery_name=f"entrypoint-{key}-{operation}.recovery",
    )


def _publish(
    request: EntrypointRequest, parents: tuple[int, int, int], source: CapturedFile
) -> EntrypointMaintenanceResult:
    """Publish a staged replacement after backup and concurrency checks."""
    _, target_parent, backup_parent = parents
    if os.fstat(target_parent).st_dev != os.fstat(backup_parent).st_dev:
        raise ValueError("backup root must be on the runtime target filesystem")
    current = _current_target(request, target_parent)
    if current.digest == source.digest:
        _verify_parents(request, parents)
        return EntrypointMaintenanceResult(status="matching")
    if current.digest != request.expected_current:
        raise ValueError("runtime changed before repair")
    return _publish_staged(_publication(request, parents, source, current))


def _publish_staged(publication: _Publication) -> EntrypointMaintenanceResult:
    parent, name = publication.target_parent, publication.stage_name
    stage = _write_stage(parent, name, publication.source, publication.current)
    try:
        return _publish_with_backup(publication)
    finally:
        if not publication.retain_stage:
            with suppress(ValueError):
                _remove_owned(parent, name, stage)
        os.close(stage)


def _publish_with_backup(publication: _Publication) -> EntrypointMaintenanceResult:
    failure = _write_publication_backup(publication)
    if failure is not None:
        return failure
    backup = _capture(publication.backup_parent, publication.backup_name)
    failure = _verify_before_exchange(publication, backup)
    if failure is not None:
        return failure
    return _publish_exchange(publication)


def _publication_blocked(publication: _Publication, code: str, message: str) -> EntrypointMaintenanceResult:
    blocker = EntrypointMaintenanceBlocker(code=code, message=message)
    return EntrypointMaintenanceResult(status="blocked", blocker=blocker, backup_name=publication.backup_name)


def _publication_indeterminate(
    publication: _Publication, code: str, message: str, recovery_name: str
) -> EntrypointMaintenanceResult:
    publication.retain_stage = True
    return EntrypointMaintenanceResult(
        status="indeterminate",
        blocker=EntrypointMaintenanceBlocker(code=code, message=message),
        backup_name=publication.backup_name,
        recovery_name=recovery_name,
    )


def _write_publication_backup(publication: _Publication) -> EntrypointMaintenanceResult | None:
    parent, name = publication.backup_parent, publication.backup_name
    try:
        _write_snapshot(parent, name, publication.current)
    except OSError:
        with suppress(OSError, ValueError):
            if _same_snapshot(_capture(parent, name), publication.current):
                return _publication_blocked(
                    publication,
                    "backup_sync_failed",
                    "snapshot was retained but directory durability could not be confirmed",
                )
        raise
    return None


def _verify_before_exchange(publication: _Publication, backup: CapturedFile) -> EntrypointMaintenanceResult | None:
    try:
        _check_publication_inputs(publication, backup)
    except (OSError, ValueError):
        return _publication_blocked(
            publication,
            "prepublication_verification_failed",
            "source, runtime, or parent changed before publication; snapshot retained",
        )
    return None


def _check_publication_inputs(publication: _Publication, backup: CapturedFile) -> None:
    source_parent, target_parent, _ = publication.parents
    request, current = publication.request, publication.current
    latest = _capture(target_parent, request.target.name)
    if not _same_snapshot(backup, current) or latest != current:
        raise ValueError("source or runtime changed before publication")
    if _source(request, source_parent, target_parent) != publication.source:
        raise ValueError("source or runtime changed before publication")
    _verify_parents(request, publication.parents)


def _publish_exchange(publication: _Publication) -> EntrypointMaintenanceResult:
    try:
        _exchange(publication.target_parent, publication.stage_name, publication.request.target.name)
    except OSError:
        return _publication_blocked(
            publication,
            "publication_unavailable",
            "atomic publication was unavailable; snapshot retained",
        )
    return _verify_exchanged_entry(publication)


def _verify_exchanged_entry(publication: _Publication) -> EntrypointMaintenanceResult:
    try:
        displaced = _sync_exchange(publication)
        if displaced != publication.current:
            return _changed_during_exchange(publication)
        _check_published_bytes(publication)
    except (OSError, ValueError):
        return _publication_indeterminate(
            publication,
            "publication_verification_failed",
            "publication occurred but durable verification did not complete",
            publication.stage_name,
        )
    return _preserve_displaced_entry(publication, displaced)


def _sync_exchange(publication: _Publication) -> CapturedFile:
    os.fsync(publication.target_parent)
    _verify_parents(publication.request, publication.parents)
    return _capture(publication.target_parent, publication.stage_name)


def _changed_during_exchange(publication: _Publication) -> EntrypointMaintenanceResult:
    return _publication_indeterminate(
        publication,
        "concurrent_runtime_replacement",
        "runtime changed at publication; competing bytes retained",
        publication.stage_name,
    )


def _check_published_bytes(publication: _Publication) -> None:
    published = _capture(publication.target_parent, publication.request.target.name)
    if not _same_published(published, publication.source, publication.current):
        raise ValueError("published target or backup changed after publication")
    backup = _capture(publication.backup_parent, publication.backup_name)
    if not _same_snapshot(backup, publication.current):
        raise ValueError("published target or backup changed after publication")


def _preserve_displaced_entry(publication: _Publication, displaced: CapturedFile) -> EntrypointMaintenanceResult:
    linked = False
    try:
        _link_displaced_entry(publication)
        linked = True
        failure = _finish_displaced_entry(publication, displaced)
    except (OSError, ValueError):
        return _recovery_preservation_failed(publication, linked)
    if failure is not None:
        return failure
    return EntrypointMaintenanceResult(
        status="repaired", backup_name=publication.backup_name, recovery_name=publication.recovery_name
    )


def _recovery_preservation_failed(publication: _Publication, linked: bool) -> EntrypointMaintenanceResult:
    recovery_name = publication.recovery_name if linked else publication.stage_name
    return _publication_indeterminate(
        publication,
        "publication_verification_failed",
        "publication occurred but displaced bytes could not be preserved externally",
        recovery_name,
    )


def _link_displaced_entry(publication: _Publication) -> None:
    os.link(
        publication.stage_name,
        publication.recovery_name,
        src_dir_fd=publication.target_parent,
        dst_dir_fd=publication.backup_parent,
        follow_symlinks=False,
    )


def _finish_displaced_entry(publication: _Publication, displaced: CapturedFile) -> EntrypointMaintenanceResult | None:
    recovery = _capture(publication.backup_parent, publication.recovery_name)
    if displaced != recovery:
        return _publication_indeterminate(
            publication,
            "concurrent_runtime_replacement",
            "runtime changed during recovery preservation",
            publication.stage_name,
        )
    _remove_captured(publication.target_parent, publication.stage_name, displaced)
    publication.retain_stage = True
    return None


@contextmanager
def _held_entrypoint_lock(target_parent: int, target_name: str) -> Generator[None]:
    lock_parent = _validated_lock_root()
    try:
        with _locked_file(lock_parent, _lock_name(target_parent, target_name)):
            yield
    finally:
        os.close(lock_parent)


def repair_entrypoint(request: EntrypointRequest) -> EntrypointMaintenanceResult:
    """Apply one explicitly authorized repair with an independent snapshot backup.

    Callers must separately establish user authority and a quiescent target.
    A cooperative lock and observed race checks do not defeat privileged writers.
    """
    request = EntrypointRequest.model_validate(dict(request))
    _validate_backup_root(request)
    with _opened_directories(request.source.parent, request.target.parent, request.backup_root) as parents:
        source_parent, target_parent, backup_parent = parents
        _validate_private_backup_root(backup_parent)
        source = _source(request, source_parent, target_parent)
        with _held_entrypoint_lock(target_parent, request.target.name):
            return _publish(request, (source_parent, target_parent, backup_parent), source)
