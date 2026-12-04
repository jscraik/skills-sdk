"""Open bounded archives and emit ZIPs from locally hardened plugin snapshots."""

from __future__ import annotations

import os
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, BinaryIO
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_distinct_portable_restore_paths
from skills_sdk.models.packaging import PackageArchiveVerificationPolicy

if TYPE_CHECKING:
    from skills_sdk.models.plugin import PluginCapturedFile
    from skills_sdk.models.plugin_build import PluginHardeningReceipt


_EOCD_SIGNATURE = b"PK\x05\x06"
_EOCD_SIZE = 22
_CENTRAL_SIGNATURE = b"PK\x01\x02"
_CENTRAL_HEADER_SIZE = 46
_MAX_ZIP_COMMENT_BYTES = 65_535


class _UnsupportedSafeArchiveRead(OSError):
    """The host cannot enforce descriptor-relative no-follow archive reads."""


@dataclass(frozen=True)
class _DirectoryEnd:
    disk: int
    central_disk: int
    entries_on_disk: int
    total_entries: int
    size: int
    offset: int
    comment_size: int

    def _single_disk(self) -> bool:
        return self.disk == self.central_disk == 0 and self.entries_on_disk == self.total_entries

    def _uses_classic_zip(self) -> bool:
        return self.total_entries != 0xFFFF and self.size != 0xFFFFFFFF and self.offset != 0xFFFFFFFF


def _valid_central_directory_at(snapshot: bytes, policy: PackageArchiveVerificationPolicy, offset: int) -> bool:
    if offset < 0 or offset + _EOCD_SIZE > len(snapshot):
        return False
    end = _DirectoryEnd(*struct.unpack_from("<HHHHIIH", snapshot, offset + 4))
    if not _valid_directory_end(end, len(snapshot), offset, policy.max_entry_count):
        return False
    directory_start = offset - end.size
    return _scan_directory(snapshot, directory_start, offset, end.total_entries, policy.max_entry_count)


def _valid_directory_end(end: _DirectoryEnd, size: int, offset: int, entry_limit: int) -> bool:
    directory_start = offset - end.size
    return (
        offset + _EOCD_SIZE + end.comment_size == size
        and end._single_disk()
        and end._uses_classic_zip()
        and _directory_within_bounds(end, directory_start, entry_limit)
    )


def _directory_within_bounds(end: _DirectoryEnd, directory_start: int, entry_limit: int) -> bool:
    return end.total_entries <= entry_limit and directory_start >= 0 and end.offset <= directory_start


def _scan_directory(snapshot: bytes, cursor: int, end: int, expected: int, max_entries: int) -> bool:
    observed = 0
    while cursor < end:
        next_header = _next_directory_header(snapshot, cursor, end)
        if next_header is None:
            return False
        cursor = next_header
        observed += 1
        if cursor > end or observed > max_entries:
            return False
    return _directory_count_matches(cursor, end, observed, expected)


def _directory_count_matches(cursor: int, end: int, observed: int, expected: int) -> bool:
    return cursor == end and observed == expected


def _next_directory_header(snapshot: bytes, cursor: int, end: int) -> int | None:
    if cursor + _CENTRAL_HEADER_SIZE > end or snapshot[cursor : cursor + 4] != _CENTRAL_SIGNATURE:
        return None
    sizes = struct.unpack_from("<HHH", snapshot, cursor + 28)
    return cursor + _CENTRAL_HEADER_SIZE + sum(sizes)


def _directory_candidates(snapshot: bytes, policy: PackageArchiveVerificationPolicy) -> Iterator[tuple[int, bool]]:
    search_start = max(0, len(snapshot) - _EOCD_SIZE - _MAX_ZIP_COMMENT_BYTES)
    offset = snapshot.rfind(_EOCD_SIGNATURE, search_start)
    while offset >= search_start:
        if _valid_central_directory_at(snapshot, policy, offset):
            yield offset, bool(struct.unpack_from("<H", snapshot, offset + 10)[0])
        offset = snapshot.rfind(_EOCD_SIGNATURE, search_start, offset)


def _preflight_central_directory(snapshot: bytes, policy: PackageArchiveVerificationPolicy) -> int | None:
    nonempty_offset = None
    empty_offset = None
    for offset, has_entries in _directory_candidates(snapshot, policy):
        if has_entries:
            if nonempty_offset is not None:
                return None
            nonempty_offset = offset
        else:
            empty_offset = offset
    return nonempty_offset if nonempty_offset is not None else empty_offset


def _read_bounded_bytes(stream: BinaryIO, limit: int) -> bytes:
    with BytesIO() as data:
        while data.tell() <= limit:
            chunk = stream.read(min(1024 * 1024, limit - data.tell() + 1))
            if not chunk:
                break
            data.write(chunk)
        return data.getvalue()


def _open_archive_descriptor(archive_path: Path) -> int:
    """Open an archive without following any symbolic-link path component."""

    directory_flags, file_flags = _archive_open_flags()
    if archive_path.is_absolute():
        descriptor = os.open(archive_path.anchor, directory_flags)
        components = archive_path.parts[1:]
    else:
        descriptor = os.open(".", directory_flags)
        components = archive_path.parts
    if not components:
        return descriptor
    return _open_archive_leaf(descriptor, components, directory_flags, file_flags)


def _archive_open_flags() -> tuple[int, int]:
    directory = _archive_flag("O_DIRECTORY")
    nofollow = _archive_flag("O_NOFOLLOW")
    nonblock = _archive_flag("O_NONBLOCK")
    if os.open not in os.supports_dir_fd:
        raise _UnsupportedSafeArchiveRead("safe descriptor-relative archive reads are unavailable")
    return os.O_RDONLY | directory | nofollow, os.O_RDONLY | nonblock | nofollow


def _archive_flag(name: str) -> int:
    flag = getattr(os, name, None)
    if not isinstance(flag, int) or flag == 0:
        raise _UnsupportedSafeArchiveRead("safe descriptor-relative archive reads are unavailable")
    return flag


def _open_archive_leaf(descriptor: int, components: tuple[str, ...], directory_flags: int, file_flags: int) -> int:
    try:
        for component in components[:-1]:
            child = os.open(component, directory_flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return os.open(components[-1], file_flags, dir_fd=descriptor)
    finally:
        os.close(descriptor)


def _remove_verified_comment(archive_stream: BytesIO, eocd_offset: int) -> None:
    # Keep the original digest and exclude only the validated comment from the parser's EOCD search.
    archive_stream.seek(eocd_offset + _EOCD_SIZE - 2)
    archive_stream.write(b"\x00\x00")
    archive_stream.truncate()
    archive_stream.seek(0)


def _capture(root: Path) -> tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]:
    from skills_sdk.validation.plugin_capture import capture_plugin_source

    try:
        return capture_plugin_source(root)
    except (OSError, ValueError) as exc:
        raise ContractError("plugin_archive_source_invalid", "Plugin source could not be captured safely") from exc


def _zip(files: tuple[PluginCapturedFile, ...], payloads: dict[str, bytes]) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_STORED, allowZip64=False) as archive:
        for member in files:
            info = ZipInfo(member.path)
            info.create_system = 3
            info.external_attr = (0o100000 | member.permission_mode) << 16
            archive.writestr(info, payloads[member.path])
    return buffer.getvalue()


def _require_distinct_paths(paths: tuple[str, ...]) -> None:
    try:
        require_distinct_portable_restore_paths(paths)
    except ContractError as error:
        if error.code == "portable_restore_path_collision":
            raise ContractError("plugin_archive_path_collision", "Archive paths collide on portable restore") from error
        raise ContractError("plugin_archive_path_unsupported", "Archive path is not portable on restore") from error


def emit_plugin_archive(plugin_root: Path, hardening_receipt: PluginHardeningReceipt) -> bytes:
    """Return portable ZIP bytes bound to a passing receipt's files and modes."""
    if not isinstance(plugin_root, Path) or ".." in plugin_root.parts:
        raise ContractError("plugin_archive_source_invalid", "Plugin root requires a safe path")
    hardening = _require_passing_hardening(hardening_receipt)
    files, payloads, directories = _capture(plugin_root)
    _validate_plugin_files(files, directories, hardening)
    result = _zip(files, payloads)
    _confirm_capture(plugin_root, files, directories)
    return result


def _require_passing_hardening(receipt: PluginHardeningReceipt) -> PluginHardeningReceipt:
    from skills_sdk.models.plugin_build import PluginHardeningReceipt

    try:
        hardening = PluginHardeningReceipt.model_validate(receipt)
    except ValueError as exc:
        raise ContractError("plugin_archive_hardening_invalid", "Plugin hardening receipt is invalid") from exc
    if hardening.status != "pass":
        raise ContractError("plugin_archive_hardening_required", "A passing plugin hardening receipt is required")
    return hardening


def _validate_plugin_files(
    files: tuple[PluginCapturedFile, ...], directories: tuple[str, ...], hardening: PluginHardeningReceipt
) -> None:
    if files != hardening.fresh_validation.files:
        raise ContractError("plugin_archive_source_changed", "Files or modes differ from the hardened capture")
    if set(directories) != _implied_directories(files):
        raise ContractError("plugin_archive_directory_unsupported", "Empty directories are outside the file ledger")
    _require_distinct_paths((*directories, *(member.path for member in files)))


def _implied_directories(files: tuple[PluginCapturedFile, ...]) -> set[str]:
    return {parent.as_posix() for member in files for parent in PurePosixPath(member.path).parents if parent.parts}


def _confirm_capture(root: Path, files: tuple[PluginCapturedFile, ...], directories: tuple[str, ...]) -> None:
    after, _, after_directories = _capture(root)
    if after != files or after_directories != directories:
        raise ContractError("plugin_archive_source_changed", "Plugin source changed during archive emission")
