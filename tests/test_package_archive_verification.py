from __future__ import annotations

import hashlib
import json
import os
import struct
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import (
    PackageArchiveVerificationPolicy,
    PackageFileRole,
    PackageManifest,
    PackageManifestFile,
    PackageManifestProvenance,
    PackageReceiptV2,
)
from skills_sdk.packaging import archive_verification, verify_package_archive


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _role(path: str) -> PackageFileRole:
    if path == "SKILL.md":
        return PackageFileRole.SKILL_MD
    if path == "README.md":
        return PackageFileRole.README
    return PackageFileRole.ASSET


def _manifest(payloads: dict[str, bytes]) -> PackageManifest:
    files = tuple(
        PackageManifestFile(path=path, sha256=_sha(data), size_bytes=len(data), role=_role(path))
        for path, data in sorted(payloads.items())
    )
    candidate = PackageCandidateIdentity(
        package_id="example-skill", source_revision="1" * 40, content_sha256=candidate_content_sha256(files)
    )
    return PackageManifest(
        schema_version="package-manifest/v1",
        candidate=candidate,
        version="1.0.0",
        files=files,
        provenance=_manifest_provenance(payloads),
    )


def _manifest_provenance(payloads: dict[str, bytes]) -> PackageManifestProvenance:
    """Select the entrypoint where available and bind fixture builder provenance."""
    source = "SKILL.md" if "SKILL.md" in payloads else min(payloads)
    return PackageManifestProvenance(source=(source,), builder="test-builder")


def _archive(
    path: Path, *, payloads: dict[str, bytes] | None = None, manifest: object | None = None
) -> PackageManifest:
    active_payloads = payloads or {"SKILL.md": b"# Example\n"}
    active_manifest = _manifest(active_payloads) if manifest is None else manifest
    _write_package_archive(path, active_payloads, active_manifest)
    assert isinstance(active_manifest, PackageManifest)
    return active_manifest


def _write_package_archive(path: Path, payloads: dict[str, bytes], manifest: object) -> None:
    """Serialize the manifest followed by the fixture payloads in a local archive."""
    manifest_payload = manifest.model_dump(mode="json") if isinstance(manifest, PackageManifest) else manifest
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("package-manifest.json", json.dumps(manifest_payload))
        for name, data in payloads.items():
            archive.writestr(name, data)


def _receipt(manifest: PackageManifest) -> PackageReceiptV2:
    return PackageReceiptV2(
        schema_version="package-receipt/v2",
        receipt_id="example-receipt",
        candidate=manifest.candidate,
        lane="validation",
        status="built",
        started_at=datetime.fromisoformat("2026-01-01T00:00:00Z"),
        finished_at=datetime.fromisoformat("2026-01-01T00:00:01Z"),
        evidence=tuple(item.path for item in manifest.files),
        package_digest=canonical_json_sha256(manifest.model_dump(mode="json")),
        manifest=manifest,
        included_files=tuple(item.path for item in manifest.files),
    )


def _write_entries(path: Path, entries: list[tuple[str, bytes]]) -> None:
    with ZipFile(path, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)


def _write_symlink(path: Path) -> None:
    info = ZipInfo("link")
    info.create_system = 3
    info.external_attr = 0o120777 << 16
    with ZipFile(path, "w") as archive:
        archive.writestr(info, "target")


def _write_duplicate_manifest(path: Path) -> None:
    with ZipFile(path, "w") as archive:
        archive.writestr("package-manifest.json", "{}")
        archive.writestr("package-manifest.json", "{}")


def _blocker_code(
    path: Path,
    *,
    policy: PackageArchiveVerificationPolicy | None = None,
    expected_archive_sha256: str | None = None,
    expected_package_receipt: PackageReceiptV2 | None = None,
) -> str:
    result = verify_package_archive(
        path,
        policy=policy,
        expected_archive_sha256=expected_archive_sha256,
        expected_package_receipt=expected_package_receipt,
    )
    assert result.blocker is not None
    return result.blocker.code


def _mark_first_entry_encrypted(path: Path) -> None:
    data = bytearray(path.read_bytes())
    local = data.index(b"PK\x03\x04")
    central = data.index(b"PK\x01\x02")
    data[local + 6 : local + 8] = (1).to_bytes(2, "little")
    data[central + 8 : central + 10] = (1).to_bytes(2, "little")
    path.write_bytes(data)


def _inject_nul_into_payload_name(path: Path) -> None:
    data = path.read_bytes().replace(b"xAAAA", b"x\x00AAA")
    path.write_bytes(data)


def _set_member_uncompressed_size(path: Path, member_name: str, size: int) -> None:
    data = bytearray(path.read_bytes())
    encoded_name = member_name.encode()
    for signature, name_offset, size_offset in ((b"PK\x03\x04", 30, 22), (b"PK\x01\x02", 46, 24)):
        offset = 0
        while (offset := data.find(signature, offset)) >= 0:
            length_offset = offset + (26 if signature == b"PK\x03\x04" else 28)
            name_length = struct.unpack_from("<H", data, length_offset)[0]
            if bytes(data[offset + name_offset : offset + name_offset + name_length]) == encoded_name:
                struct.pack_into("<I", data, offset + size_offset, size)
            offset += len(signature)
    path.write_bytes(data)


def _set_eocd_entry_count(path: Path, count: int) -> None:
    data = bytearray(path.read_bytes())
    offset = data.rfind(b"PK\x05\x06")
    assert offset >= 0
    struct.pack_into("<HH", data, offset + 8, count, count)
    path.write_bytes(data)


@pytest.mark.parametrize(
    ("name", "writer", "code"),
    [
        ("invalid", lambda path: path.write_bytes(b"not zip"), "archive_invalid_zip"),
        ("missing_manifest", lambda path: ZipFile(path, "w").close(), "archive_manifest_missing"),
        (
            "bad_manifest",
            lambda path: _write_entries(path, [("package-manifest.json", b"{")]),
            "archive_manifest_invalid",
        ),
        ("absolute", lambda path: _write_entries(path, [("/bad", b"x")]), "archive_path_invalid"),
        ("drive", lambda path: _write_entries(path, [("C:/bad", b"x")]), "archive_path_invalid"),
        ("traversal", lambda path: _write_entries(path, [("../bad", b"x")]), "archive_path_invalid"),
        ("reserved", lambda path: _write_entries(path, [("assets/NUL.txt", b"x")]), "archive_path_invalid"),
        ("trailing_dot", lambda path: _write_entries(path, [("assets/file.", b"x")]), "archive_path_invalid"),
        (
            "duplicate",
            lambda path: _write_entries(path, [("same", b"x"), ("same", b"x")]),
            "archive_entry_duplicate",
        ),
        ("duplicate_manifest", _write_duplicate_manifest, "archive_manifest_duplicate"),
        ("symlink", _write_symlink, "archive_symlink_forbidden"),
    ],
)
def test_rejects_unsafe_archive_shapes(tmp_path: Path, name: str, writer: Callable[[Path], object], code: str) -> None:
    path = tmp_path / f"{name}.zip"
    if name in {"duplicate", "duplicate_manifest"}:
        with pytest.warns(UserWarning, match="Duplicate name:") as warnings:
            writer(path)
        assert len(warnings) == 1
    else:
        writer(path)
    assert _blocker_code(path) == code


@pytest.mark.parametrize(
    "names",
    [
        ("SKILL.md", "skill.md"),
        ("assets/café.txt", "assets/cafe\u0301.txt"),
        ("assets/a.txt", "Assets/b.txt"),
        ("package-manifest.json", "PACKAGE-MANIFEST.JSON"),
    ],
)
def test_rejects_portable_restore_collisions_before_manifest_proof(tmp_path: Path, names: tuple[str, str]) -> None:
    path = tmp_path / "collision.zip"
    _write_entries(path, [(name, b"payload") for name in names])

    assert _blocker_code(path) == "archive_path_collision"


def test_missing_and_not_regular_file(tmp_path: Path) -> None:
    assert _blocker_code(tmp_path / "missing.zip") == "archive_missing"
    assert _blocker_code(tmp_path) == "archive_not_regular_file"


def test_rejects_symlinked_archive_source(tmp_path: Path) -> None:
    target = tmp_path / "private.zip"
    _archive(target)
    selected = tmp_path / "selected.zip"
    selected.symlink_to(target)

    assert _blocker_code(selected) == "archive_unreadable"


def test_rejects_archive_beneath_symlinked_parent(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir()
    _archive(private / "package.zip")
    selected = tmp_path / "selected"
    selected.symlink_to(private, target_is_directory=True)

    assert _blocker_code(selected / "package.zip") == "archive_unreadable"


def test_safe_archive_read_unavailable_returns_typed_blocker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "package.zip"
    _archive(path)
    monkeypatch.setattr(archive_verification.os, "supports_dir_fd", os.supports_dir_fd - {os.open})

    assert _blocker_code(path) == "archive_safe_read_unavailable"


def test_relative_archive_path_remains_supported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "package.zip"
    _archive(path)
    monkeypatch.chdir(tmp_path)

    assert verify_package_archive(Path("package.zip")).status == "pass"


def test_rejects_archive_over_raw_byte_limit(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    _archive(path)
    size = path.stat().st_size
    accepted = verify_package_archive(path, policy=PackageArchiveVerificationPolicy(max_archive_bytes=size))
    assert accepted.status == "pass"
    blocker = _blocker_code(path, policy=PackageArchiveVerificationPolicy(max_archive_bytes=size - 1))
    assert blocker == "archive_invalid_zip"


def test_rejects_entry_count_before_zipfile_construction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "package.zip"
    _write_entries(path, [("one", b""), ("two", b"")])
    _set_eocd_entry_count(path, 1)

    def unexpected_zipfile(*args: object, **kwargs: object) -> None:
        raise AssertionError("ZipFile must not parse an out-of-policy central directory")

    monkeypatch.setattr(archive_verification, "ZipFile", unexpected_zipfile)
    policy = PackageArchiveVerificationPolicy(max_entry_count=1)
    assert _blocker_code(path, policy=policy) == "archive_invalid_zip"


def test_rejects_short_decompressed_payload(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    payload = b"A"
    manifest = _manifest({"payload": payload})
    record = manifest.files[0].model_copy(update={"size_bytes": 9})
    forged = manifest.model_copy(
        update={
            "files": (record,),
            "candidate": manifest.candidate.model_copy(update={"content_sha256": candidate_content_sha256((record,))}),
        }
    )
    _archive(path, payloads={"payload": payload}, manifest=forged)
    _set_member_uncompressed_size(path, "payload", 9)
    assert _blocker_code(path) == "archive_payload_size_mismatch"


def test_rejects_fifo_without_blocking(tmp_path: Path) -> None:
    path = tmp_path / "package.fifo"
    os.mkfifo(path)
    assert _blocker_code(path) == "archive_not_regular_file"


@pytest.mark.parametrize("stage", ["fstat", "fdopen", "read"])
def test_snapshot_io_failure_is_typed_and_closes_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    path = tmp_path / "package.zip"
    _archive(path)
    descriptors: list[int] = []
    with monkeypatch.context() as patch:
        _track_open_descriptors(patch, descriptors)
        _inject_snapshot_failure(patch, stage)
        assert _blocker_code(path) == "archive_unreadable"
    assert descriptors
    for descriptor in descriptors:
        with pytest.raises(OSError):
            os.fstat(descriptor)


def _track_open_descriptors(patch: pytest.MonkeyPatch, descriptors: list[int]) -> None:
    """Collect root and archive descriptors opened by the production reader."""
    tracked_open = _tracking_open(os.open, descriptors)
    patch.setattr(archive_verification.os, "open", tracked_open)
    patch.setattr(archive_verification.os, "supports_dir_fd", {*os.supports_dir_fd, tracked_open})


def _tracking_open[**P](open_file: Callable[P, int], descriptors: list[int]) -> Callable[P, int]:
    def tracked(*args: P.args, **kwargs: P.kwargs) -> int:
        descriptor = open_file(*args, **kwargs)
        descriptors.append(descriptor)
        return descriptor

    return tracked


def _inject_snapshot_failure(patch: pytest.MonkeyPatch, stage: str) -> None:
    """Fail only the selected operation of the local snapshot reader."""
    failure = MagicMock(side_effect=OSError("injected snapshot failure"))
    if stage == "read":
        stream = MagicMock()
        stream.__enter__.return_value = stream
        stream.read = failure
        patch.setattr(archive_verification.os, "fdopen", MagicMock(return_value=stream))
    else:
        patch.setattr(archive_verification.os, stage, failure)


def test_rejects_encrypted_entry_with_typed_blocker(tmp_path: Path) -> None:
    path = tmp_path / "encrypted.zip"
    _archive(path)
    _mark_first_entry_encrypted(path)
    assert _blocker_code(path) == "archive_unreadable"


def test_rejects_raw_nul_entry_name(tmp_path: Path) -> None:
    path = tmp_path / "nul.zip"
    manifest = _manifest({"x": b"data"})
    _archive(path, payloads={"xAAAA": b"data"}, manifest=manifest)
    _inject_nul_into_payload_name(path)
    assert _blocker_code(path) == "archive_path_invalid"
