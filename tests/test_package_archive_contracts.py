from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from skills_sdk.core.digests import candidate_content_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.packaging import (
    PackageArchiveVerificationPolicy,
    PackageArchiveVerificationReceipt,
    PackageManifest,
    PackageManifestFile,
    PackageReceiptBlocker,
    PackageReceiptV2,
)
from skills_sdk.packaging import verify_package_archive
from tests.installed_observed_calibration_smoke import _fixture_list
from tests.test_package_archive_verification import _archive, _blocker_code, _manifest, _receipt, _sha, _write_entries


def test_accepts_canonical_archive_and_receipt(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    manifest = _archive(path)
    result = verify_package_archive(
        path, expected_archive_sha256=_sha(path.read_bytes()), expected_package_receipt=_receipt(manifest)
    )
    assert result.status == "pass"
    assert result.candidate == manifest.candidate
    assert result.archive_extracted is False
    assert result.mutation_performed is False
    SchemaRegistry().validate("package-archive-verification.v1", result.model_dump(mode="json"))


def test_rejects_reordered_manifest_with_matching_candidate_digest(tmp_path: Path) -> None:
    path = tmp_path / "reordered.zip"
    payloads = {"README.md": b"read me", "SKILL.md": b"# Example\n"}
    manifest_payload = _manifest(payloads).model_dump(mode="json")
    manifest_payload["files"].reverse()
    reordered_files = tuple(PackageManifestFile.model_validate(item) for item in manifest_payload["files"])
    manifest_payload["candidate"]["content_sha256"] = candidate_content_sha256(reordered_files)
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("package-manifest.json", json.dumps(manifest_payload))
        for name, data in payloads.items():
            archive.writestr(name, data)

    assert _blocker_code(path) == "archive_manifest_invalid"


def test_rejects_archive_with_forged_skill_role_and_matching_candidate_digest(tmp_path: Path) -> None:
    path = tmp_path / "forged-role.zip"
    manifest_payload = _manifest({"SKILL.md": b"# Example\n"}).model_dump(mode="json")
    manifest_payload["files"][0]["path"] = "payload.txt"
    files = tuple(PackageManifestFile.model_construct(**item) for item in manifest_payload["files"])
    manifest_payload["candidate"]["content_sha256"] = candidate_content_sha256(files)
    _write_entries(
        path,
        [
            ("package-manifest.json", json.dumps(manifest_payload).encode()),
            ("payload.txt", b"# Example\n"),
        ],
    )

    assert _blocker_code(path) == "archive_manifest_invalid"


@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        ("missing", "archive_payload_missing"),
        ("undeclared", "archive_payload_undeclared"),
        ("size", "archive_payload_size_mismatch"),
        ("digest", "archive_payload_digest_mismatch"),
        ("candidate", "archive_candidate_digest_mismatch"),
    ],
)
def test_rejects_payload_and_candidate_mismatches(tmp_path: Path, mutation: str, code: str) -> None:
    path = tmp_path / "package.zip"
    payloads = {"SKILL.md": b"# Example\n"}
    manifest = _manifest(payloads)
    if mutation == "missing":
        _archive(path, payloads={"README.md": b"other"}, manifest=manifest)
    elif mutation == "undeclared":
        _archive(path, payloads={**payloads, "extra.txt": b"extra"}, manifest=manifest)
    else:
        _archive(path, payloads=payloads, manifest=_mismatched_manifest(manifest, mutation))
    assert _blocker_code(path) == code


def _mismatched_manifest(manifest: PackageManifest, mutation: str) -> PackageManifest:
    """Build one mismatched size, member digest, or candidate digest proof."""
    record = manifest.files[0]
    if mutation == "size":
        item = record.model_copy(update={"size_bytes": 999})
        return manifest.model_copy(update={"files": (item,)})
    if mutation == "digest":
        item = record.model_copy(update={"sha256": "f" * 64})
        candidate = manifest.candidate.model_copy(update={"content_sha256": candidate_content_sha256((item,))})
        return manifest.model_copy(update={"files": (item,), "candidate": candidate})
    candidate = manifest.candidate.model_copy(update={"content_sha256": "f" * 64})
    return manifest.model_copy(update={"candidate": candidate})


def test_rejects_archive_digest_and_receipt_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    manifest = _archive(path)
    assert _blocker_code(path, expected_archive_sha256="f" * 64) == "archive_digest_mismatch"
    receipt = _receipt(manifest).model_copy(update={"receipt_id": "other"})
    assert verify_package_archive(path, expected_package_receipt=receipt).status == "pass"
    other = _manifest({"README.md": b"other", "SKILL.md": b"# Other\n"})
    assert _blocker_code(path, expected_package_receipt=_receipt(other)) == "archive_receipt_mismatch"
    for invalid in _invalid_receipts(receipt, other):
        assert _blocker_code(path, expected_package_receipt=invalid) == "archive_receipt_invalid"


def _invalid_receipts(receipt: PackageReceiptV2, other: PackageManifest) -> Iterator[PackageReceiptV2]:
    """Pair valid receipt evidence with incompatible retained fields."""
    for change in (
        {"candidate": other.candidate},
        {"manifest": other},
        {"package_digest": "f" * 64},
        {"mutation_performed": True},
        {"included_files": ()},
        {"blocker": PackageReceiptBlocker(code="invalid", message="invalid")},
    ):
        yield receipt.model_copy(update=change)
    yield PackageReceiptV2.model_construct(None, **{**receipt.__dict__, "mutation_performed": True})


def test_unserializable_forged_receipt_returns_typed_blocker(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    receipt = _receipt(_archive(path))
    forged = receipt.model_copy(update={"receipt_id": object()})
    assert _blocker_code(path, expected_package_receipt=forged) == "archive_receipt_invalid"


def test_rejects_duplicate_manifest_object_members(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    manifest = _manifest({"SKILL.md": b"# Example\n"})
    payload = json.dumps(manifest.model_dump(mode="json"))
    duplicated = payload.replace('{"schema_version":', '{"schema_version":"package-manifest/v1","schema_version":', 1)
    _write_entries(path, [("package-manifest.json", duplicated.encode()), ("SKILL.md", b"# Example\n")])
    assert _blocker_code(path) == "archive_manifest_invalid"


def test_rejects_duplicate_nested_manifest_members(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    manifest = _manifest({"SKILL.md": b"# Example\n"})
    payload = json.dumps(manifest.model_dump(mode="json"))
    duplicated = payload.replace('{"schema_version": "package-candidate/v1",', '{"package_id":"other",', 1)
    _write_entries(path, [("package-manifest.json", duplicated.encode()), ("SKILL.md", b"# Example\n")])
    assert _blocker_code(path) == "archive_manifest_invalid"


def test_archive_contracts_are_exported_from_model_facade() -> None:
    from skills_sdk.models import PackageArchiveVerificationPolicy as FacadePolicy
    from skills_sdk.models import PackageArchiveVerificationReceipt as FacadeReceipt

    assert FacadePolicy is PackageArchiveVerificationPolicy
    assert FacadeReceipt is PackageArchiveVerificationReceipt


def test_rejects_contract_invalid_manifest(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    _write_entries(path, [("package-manifest.json", b'{"schema_version":"wrong"}')])
    assert _blocker_code(path) == "archive_manifest_invalid"


def test_receipt_model_and_registry_reject_forged_pass(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    _archive(path)
    result = verify_package_archive(path)
    assert result.status == "pass"
    payload = result.model_dump(mode="json")
    payload["package_digest"] = "f" * 64
    with pytest.raises(ValidationError, match="package digest"):
        type(result).model_validate(payload)
    with pytest.raises(ContractError, match="rejected the payload"):
        SchemaRegistry().validate("package-archive-verification.v1", payload)


def test_draft_schema_enforces_receipt_states_and_unique_paths(tmp_path: Path) -> None:
    validator = _draft_validator()
    path = tmp_path / "package.zip"
    _archive(path)
    passed = verify_package_archive(path).model_dump(mode="json")
    blocked = verify_package_archive(tmp_path / "missing.zip").model_dump(mode="json")
    validator.validate(passed)
    validator.validate(blocked)
    for invalid in ({"status": "pass"}, {"status": "blocked"}):
        assert list(validator.iter_errors(invalid))
    _check_draft_pass_receipt(validator, passed, blocked)
    _check_draft_blocked_receipt(validator, blocked, passed)


def _draft_validator() -> Draft202012Validator:
    """Read the archive verification receipt schema directly."""
    schema_path = Path(__file__).parents[1] / "src/skills_sdk/schemas/package-archive-verification.v1.schema.json"
    return Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8")))


def _check_draft_pass_receipt(
    validator: Draft202012Validator, passed: dict[str, object], blocked: dict[str, object]
) -> None:
    """Require intact and unique package proof with no blocker in a passing receipt."""
    duplicated = {**passed, "verified_files": [_fixture_list(passed["verified_files"])[0]] * 2}
    assert list(validator.iter_errors(duplicated))
    for field in ("archive_sha256", "candidate", "package_digest", "manifest"):
        assert list(validator.iter_errors({**passed, field: None}))
    assert list(validator.iter_errors({**passed, "verified_files": []}))
    assert list(validator.iter_errors({**passed, "blocker": blocked["blocker"]}))


def _check_draft_blocked_receipt(
    validator: Draft202012Validator, blocked: dict[str, object], passed: dict[str, object]
) -> None:
    """Require a blocker without claims of package proof in a blocked receipt."""
    assert list(validator.iter_errors({**blocked, "blocker": None}))
    for field in ("archive_sha256", "candidate", "package_digest", "manifest"):
        assert list(validator.iter_errors({**blocked, field: passed[field]}))
    assert list(validator.iter_errors({**blocked, "verified_files": passed["verified_files"]}))


def test_receipt_model_and_registry_reject_blocked_pass_proof(tmp_path: Path) -> None:
    path = tmp_path / "package.zip"
    _archive(path)
    payload = verify_package_archive(path).model_dump(mode="json")
    payload.update(
        status="blocked",
        blocker={"code": "archive_invalid_zip", "message": "blocked", "evidence_refs": []},
    )
    _assert_rejects_blocked_proof(payload)
    digest_payload = verify_package_archive(tmp_path / "missing.zip").model_dump(mode="json")
    digest_payload["archive_sha256"] = "a" * 64
    _assert_rejects_blocked_proof(digest_payload)
    assert list(_draft_validator().iter_errors(digest_payload))


def _assert_rejects_blocked_proof(payload: dict[str, object]) -> None:
    """Prove the model and registry reject blocked receipts with retained pass proof."""
    with pytest.raises(ValidationError, match="cannot claim package proof"):
        PackageArchiveVerificationReceipt.model_validate(payload)
    with pytest.raises(ContractError, match="rejected the payload"):
        SchemaRegistry().validate("package-archive-verification.v1", payload)
