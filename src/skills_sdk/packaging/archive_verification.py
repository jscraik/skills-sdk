"""Read-only verification for canonical portable package archives."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import struct
import zlib
from collections.abc import KeysView
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_distinct_portable_restore_paths, require_portable_restore_path
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.inventory import Sha256
from skills_sdk.models.packaging import (
    PackageArchiveVerificationPolicy,
    PackageArchiveVerificationReceipt,
    PackageManifest,
    PackageManifestFile,
    PackageReceiptBlocker,
    PackageReceiptV2,
)
from skills_sdk.packaging.archive_input import (
    _open_archive_descriptor,
    _preflight_central_directory,
    _read_bounded_bytes,
    _remove_verified_comment,
    _UnsupportedSafeArchiveRead,
)

_MANIFEST_PATH = "package-manifest.json"


def _blocked(code: str, message: str, evidence: tuple[str, ...] = ()) -> PackageArchiveVerificationReceipt:
    return PackageArchiveVerificationReceipt(
        status="blocked",
        blocker=PackageReceiptBlocker(code=code, message=message, evidence_refs=evidence),
    )


def _entry_path(info: ZipInfo) -> str | None:
    name = info.filename
    if "\x00" in info.orig_filename or info.orig_filename != name or info.is_dir():
        return None
    try:
        require_portable_restore_path(name)
    except ValueError:
        return None
    return name


def _is_symlink(info: ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _sha256_stream(stream: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object member: {key}")
        result[key] = value
    return result


def _read_manifest(archive: ZipFile, info: ZipInfo) -> PackageManifest | None:
    try:
        with archive.open(info) as stream:
            data = _read_bounded_bytes(stream, info.file_size)
        if len(data) != info.file_size:
            return None
        payload = json.loads(data, object_pairs_hook=_reject_duplicate_keys)
        SchemaRegistry().validate("package-manifest.v1", payload)
        return PackageManifest.model_validate(payload)
    except (ContractError, KeyError, UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError):
        return None


def _local_compression_matches(snapshot: bytes, info: ZipInfo) -> bool:
    offset = info.header_offset
    return (
        offset >= 0
        and offset + 30 <= len(snapshot)
        and snapshot[offset : offset + 4] == b"PK\x03\x04"
        and struct.unpack_from("<H", snapshot, offset + 8)[0] == info.compress_type
    )


def _validate_entries(
    infos: list[ZipInfo], policy: PackageArchiveVerificationPolicy, snapshot: bytes
) -> tuple[dict[str, ZipInfo] | None, PackageArchiveVerificationReceipt | None]:
    if not _entry_budget_allows(infos, policy):
        return None, _budget_blocker()
    entries: dict[str, ZipInfo] = {}
    for info in infos:
        path = _entry_path(info)
        if path is None:
            return None, _blocked("archive_path_invalid", "archive entry path is not portable")
        if error := _entry_failure(path, info, entries, snapshot):
            return None, error
        entries[path] = info
    return _distinct_entries(entries)


def _entry_budget_allows(infos: list[ZipInfo], policy: PackageArchiveVerificationPolicy) -> bool:
    return len(infos) <= policy.max_entry_count and (
        sum(item.file_size for item in infos) <= policy.max_total_uncompressed_bytes
    )


def _entry_failure(
    path: str, info: ZipInfo, entries: dict[str, ZipInfo], snapshot: bytes
) -> PackageArchiveVerificationReceipt | None:
    if path in entries:
        return _duplicate_entry(path)
    if info.flag_bits & 0x1:
        return _blocked("archive_unreadable", "encrypted archive entries are not supported", (path,))
    if info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
        return _blocked("archive_invalid_zip", "archive compression method is not supported", (path,))
    return _entry_metadata_failure(path, info, snapshot)


def _duplicate_entry(path: str) -> PackageArchiveVerificationReceipt:
    code = "archive_manifest_duplicate" if path == _MANIFEST_PATH else "archive_entry_duplicate"
    return _blocked(code, "archive entry path is duplicated", (path,))


def _entry_metadata_failure(path: str, info: ZipInfo, snapshot: bytes) -> PackageArchiveVerificationReceipt | None:
    if not _local_compression_matches(snapshot, info):
        return _blocked("archive_invalid_zip", "archive compression headers disagree", (path,))
    if _is_symlink(info):
        return _blocked("archive_symlink_forbidden", "archive symlink entries are forbidden", (path,))
    return None


def _distinct_entries(
    entries: dict[str, ZipInfo],
) -> tuple[dict[str, ZipInfo] | None, PackageArchiveVerificationReceipt | None]:
    try:
        require_distinct_portable_restore_paths(tuple(entries), include_parents=True)
    except ContractError as error:
        evidence = tuple(item for item in error.details if isinstance(item, str))
        return None, _blocked("archive_path_collision", "archive entry paths collide on portable restore", evidence)
    return entries, None


def _verify_payload(
    archive: ZipFile, entries: dict[str, ZipInfo], manifest: PackageManifest
) -> PackageArchiveVerificationReceipt | None:
    payload = set(entries) - {_MANIFEST_PATH}
    records = {item.path: item for item in manifest.files}
    if failure := _payload_set_failure(payload, records.keys()):
        return failure
    for path in sorted(records):
        if failure := _verify_member(archive, entries[path], records[path]):
            return failure
    return None


def _payload_set_failure(payload: set[str], declared: KeysView[str]) -> PackageArchiveVerificationReceipt | None:
    if missing := sorted(declared - payload):
        return _blocked("archive_payload_missing", "archive is missing a declared payload", (missing[0],))
    if undeclared := sorted(payload - declared):
        return _blocked("archive_payload_undeclared", "archive contains an undeclared payload", (undeclared[0],))
    return None


def _verify_member(
    archive: ZipFile, info: ZipInfo, record: PackageManifestFile
) -> PackageArchiveVerificationReceipt | None:
    path = record.path
    if info.file_size != record.size_bytes:
        return _payload_size_blocker(path)
    with archive.open(info) as stream:
        digest, observed_size = _sha256_stream(stream)
        if observed_size != info.file_size or observed_size != record.size_bytes:
            return _payload_size_blocker(path)
        if digest != record.sha256:
            return _blocked("archive_payload_digest_mismatch", "payload digest does not match the manifest", (path,))
    return None


def _payload_size_blocker(path: str) -> PackageArchiveVerificationReceipt:
    return _blocked("archive_payload_size_mismatch", "payload size does not match the manifest", (path,))


def _verify_bindings(
    manifest: PackageManifest, expected_receipt: PackageReceiptV2 | None
) -> tuple[str | None, PackageArchiveVerificationReceipt | None]:
    if candidate_content_sha256(manifest.files) != manifest.candidate.content_sha256:
        return None, _blocked("archive_candidate_digest_mismatch", "manifest files do not match the candidate digest")
    package_digest = canonical_json_sha256(manifest.model_dump(mode="json"))
    if expected_receipt is not None:
        failure = _verify_expected_receipt(manifest, expected_receipt, package_digest)
        if failure is not None:
            return None, failure
    return package_digest, None


def _verify_expected_receipt(
    manifest: PackageManifest, expected: PackageReceiptV2, package_digest: str
) -> PackageArchiveVerificationReceipt | None:
    try:
        verified = PackageReceiptV2.model_validate(expected.model_dump(mode="json"))
    except (ValidationError, PydanticSerializationError):
        return _blocked("archive_receipt_invalid", "expected receipt violates its contract")
    if not _receipt_matches(manifest, verified):
        return _blocked("archive_receipt_mismatch", "expected receipt does not bind this package archive")
    if verified.package_digest != package_digest:
        return _blocked("archive_package_digest_mismatch", "package digest does not match the expected receipt")
    return None


def _receipt_matches(manifest: PackageManifest, receipt: PackageReceiptV2) -> bool:
    return receipt.status == "built" and receipt.candidate == manifest.candidate and receipt.manifest == manifest


def _read_snapshot(
    archive_path: Path, policy: PackageArchiveVerificationPolicy
) -> bytes | PackageArchiveVerificationReceipt:
    try:
        descriptor = _open_archive_descriptor(archive_path)
    except _UnsupportedSafeArchiveRead:
        return _blocked("archive_safe_read_unavailable", "host cannot enforce safe descriptor-relative archive reads")
    except FileNotFoundError:
        return _blocked("archive_missing", "package archive does not exist")
    except IsADirectoryError:
        return _blocked("archive_not_regular_file", "package archive is not a regular file")
    except (OSError, ValueError):
        return _blocked("archive_unreadable", "package archive cannot be read")
    return _capture_descriptor(descriptor, policy.max_archive_bytes)


def _capture_descriptor(descriptor: int, limit: int) -> bytes | PackageArchiveVerificationReceipt:
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            return _blocked("archive_not_regular_file", "package archive is not a regular file")
        if metadata.st_size > limit:
            return _budget_blocker()
        with os.fdopen(descriptor, "rb", closefd=False) as archive_stream:
            return _read_bounded_bytes(archive_stream, limit)
    except OSError:
        return _blocked("archive_unreadable", "package archive cannot be read")
    finally:
        os.close(descriptor)


def _budget_blocker() -> PackageArchiveVerificationReceipt:
    return _blocked("archive_invalid_zip", "archive exceeds configured verification bounds")


def verify_package_archive(
    archive_path: Path,
    *,
    expected_archive_sha256: Sha256 | None = None,
    expected_package_receipt: PackageReceiptV2 | None = None,
    policy: PackageArchiveVerificationPolicy | None = None,
) -> PackageArchiveVerificationReceipt:
    """Verify a canonical package ZIP without extracting or mutating it."""
    active_policy = policy or PackageArchiveVerificationPolicy()
    snapshot = _read_snapshot(archive_path, active_policy)
    if isinstance(snapshot, PackageArchiveVerificationReceipt):
        return snapshot
    return _verify_snapshot(snapshot, active_policy, expected_archive_sha256, expected_package_receipt)


def _verify_snapshot(
    snapshot: bytes,
    policy: PackageArchiveVerificationPolicy,
    expected_digest: str | None,
    expected_receipt: PackageReceiptV2 | None,
) -> PackageArchiveVerificationReceipt:
    if len(snapshot) > policy.max_archive_bytes:
        return _budget_blocker()
    eocd_offset = _preflight_central_directory(snapshot, policy)
    if eocd_offset is None:
        return _blocked("archive_invalid_zip", "archive central directory violates verification bounds")
    archive_digest = hashlib.sha256(snapshot).hexdigest()
    if expected_digest is not None and archive_digest != expected_digest:
        return _blocked("archive_digest_mismatch", "archive digest does not match the expected digest")
    return _verify_open_archive(snapshot, eocd_offset, archive_digest, policy, expected_receipt)


type _VerifiedArchive = tuple[PackageManifest, str] | PackageArchiveVerificationReceipt


def _verify_open_archive(
    snapshot: bytes,
    eocd_offset: int,
    archive_digest: str,
    policy: PackageArchiveVerificationPolicy,
    expected_receipt: PackageReceiptV2 | None,
) -> PackageArchiveVerificationReceipt:
    with BytesIO(snapshot) as archive_stream:
        _remove_verified_comment(archive_stream, eocd_offset)
        result = _verify_zip_stream(archive_stream, snapshot, policy, expected_receipt)
    if isinstance(result, PackageArchiveVerificationReceipt):
        return result
    manifest, package_digest = result
    return _verified_receipt(manifest, package_digest, archive_digest)


def _verify_zip_stream(
    archive_stream: BytesIO,
    snapshot: bytes,
    policy: PackageArchiveVerificationPolicy,
    expected_receipt: PackageReceiptV2 | None,
) -> _VerifiedArchive:
    try:
        with ZipFile(archive_stream) as archive:
            return _verify_archive_contents(archive, snapshot, policy, expected_receipt)
    except RuntimeError:
        return _blocked("archive_unreadable", "package archive contains an unreadable entry")
    except (BadZipFile, OSError, EOFError, UnicodeDecodeError, zlib.error):
        return _blocked("archive_invalid_zip", "package archive is not a readable ZIP")


def _verify_archive_contents(
    archive: ZipFile,
    snapshot: bytes,
    policy: PackageArchiveVerificationPolicy,
    expected_receipt: PackageReceiptV2 | None,
) -> _VerifiedArchive:
    entries, failure = _validate_entries(archive.infolist(), policy, snapshot)
    if failure is not None:
        return failure
    assert entries is not None
    return _verify_manifest(archive, entries, expected_receipt)


def _verify_manifest(
    archive: ZipFile, entries: dict[str, ZipInfo], expected_receipt: PackageReceiptV2 | None
) -> _VerifiedArchive:
    manifest_info = entries.get(_MANIFEST_PATH)
    if manifest_info is None:
        return _blocked("archive_manifest_missing", "canonical package manifest is missing")
    manifest = _read_manifest(archive, manifest_info)
    if manifest is None:
        return _blocked("archive_manifest_invalid", "canonical package manifest is invalid", (_MANIFEST_PATH,))
    if failure := _verify_payload(archive, entries, manifest):
        return failure
    return _verify_archive_binding(manifest, expected_receipt)


def _verify_archive_binding(manifest: PackageManifest, expected_receipt: PackageReceiptV2 | None) -> _VerifiedArchive:
    package_digest, failure = _verify_bindings(manifest, expected_receipt)
    if failure is not None:
        return failure
    assert package_digest is not None
    return manifest, package_digest


def _verified_receipt(
    manifest: PackageManifest, package_digest: str, archive_digest: str
) -> PackageArchiveVerificationReceipt:
    return PackageArchiveVerificationReceipt(
        status="pass",
        archive_sha256=archive_digest,
        candidate=manifest.candidate,
        package_digest=package_digest,
        manifest=manifest,
        verified_files=tuple(item.path for item in manifest.files),
    )


__all__ = ["verify_package_archive"]
