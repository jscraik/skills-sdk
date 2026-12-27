"""Compare one synthetic package across the SDK's supported identity boundaries."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_package_archive_verification import _archive, _manifest, _receipt, _write_package_archive
from test_plugin_archive_emission import _restore_fixture_archive
from test_plugin_build import _harden, _snapshot
from test_plugin_child_binding import _fixture
from test_plugin_pre_execution_safety import NOW, _assessment_for_capture
from test_plugin_quality import _POLICY, REVISION, _bind_request, _capture, _PluginFixture, presentation_request
from test_recovery_archive_quality import _archive_snapshot, _bind_archive_child
from test_saved_release_quality import _bind_saved_child, _refresh_binding, _saved_snapshot

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.plugin_safety import assess_plugin_pre_execution_safety, screen_plugin_security
from skills_sdk.intake import intake_skill_package
from skills_sdk.models.intake import SkillPackageIntakeContext, SkillPackageIntakeContextV2, SkillPackageIntakeContextV3
from skills_sdk.models.package import PackageSourceKind
from skills_sdk.models.packaging import PackageFileRole, PackageManifestFile, PackageReceipt, PackageReceiptV2
from skills_sdk.models.plugin_safety import PluginPreExecutionSafetyEvidence
from skills_sdk.models.risk import SecurityScreeningResult
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.packaging import build_plugin_package, build_skill_package, emit_plugin_archive, verify_package_archive
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package
from skills_sdk.validation.plugin_package import validate_plugin_package

type _Context = SkillPackageIntakeContext | SkillPackageIntakeContextV2 | SkillPackageIntakeContextV3


def _contexts(fixture: _PluginFixture, digest: str | None = None) -> tuple[_Context, ...]:
    child = deepcopy(fixture.request["children"][0])
    request = child["request"]
    repository = SkillPackageIntakeContext.model_validate(request["intake"])
    snapshot = _saved_snapshot(fixture.request)
    if digest is not None:
        snapshot["archive_sha256"] = digest
        _refresh_binding(snapshot)
    _bind_saved_child(child, snapshot)
    saved = SkillPackageIntakeContextV2.model_validate(request["intake"])
    _bind_archive_child(request, _archive_snapshot(snapshot))
    archive = SkillPackageIntakeContextV3.model_validate(request["intake"])
    return repository, saved, archive


def _archive_round_trip(fixture: _PluginFixture) -> tuple[Path, str]:
    root = fixture.root
    (root / "README.md").write_text("# Synthetic plugin\n")
    (root / "assets" / "résumé.md").write_text("Résumé", encoding="utf-8")
    (root / "assets" / "指南-🙂.md").write_text("指南", encoding="utf-8")
    _bind_request(fixture.request, _capture(root))
    original = _snapshot(root)
    build = build_plugin_package(root, source_revision=REVISION)
    assert build.status == "built"
    archive = emit_plugin_archive(root, _harden(root, build))
    restored = _restore_fixture_archive(archive, root.parent / "restored" / root.name, original)
    assert _snapshot(restored) == original == _snapshot(root)
    assert build_plugin_package(restored, source_revision=REVISION) == build
    return restored, hashlib.sha256(archive).hexdigest()


def test_one_child_binds_the_folder_zip_and_both_stored_sources(tmp_path: Path) -> None:
    fixture = _PluginFixture.create(tmp_path)
    restored, digest = _archive_round_trip(fixture)
    binding = validate_plugin_package(fixture.root, source_revision=REVISION).skills[0]
    root = fixture.root / binding.path
    validation = validate_skill_package(root, source_revision=REVISION)
    assert binding.validation == validation
    _check_zip(root, tmp_path / "child.zip", validation)
    kinds = (PackageSourceKind.GIT, PackageSourceKind.EXTERNAL, PackageSourceKind.ARCHIVE)
    for context, kind in zip(_contexts(fixture, digest), kinds, strict=True):
        receipt = intake_skill_package(root if kind is PackageSourceKind.GIT else restored / binding.path, context)
        assert receipt.status == "normalized" and receipt.source is not None
        assert receipt.source.source_kind is kind
        assert receipt.candidate == validation.candidate and receipt.validation == validation
        SchemaRegistry().validate(receipt.schema_version.replace("/", "."), receipt.model_dump(mode="json"))


def _check_zip(root: Path, path: Path, validation: SkillPackageValidation) -> None:
    built = build_skill_package(root, source_revision=REVISION)
    assert built.status == "built" and built.manifest is not None
    assert built.manifest.files == validation.files
    payloads = {item.path: (root / item.path).read_bytes() for item in reversed(validation.files)}
    _write_package_archive(path, payloads, built.manifest)
    before = path.read_bytes()
    checked = verify_package_archive(path, expected_package_receipt=built)
    assert checked.status == "pass" and checked.manifest == built.manifest
    assert checked.candidate == built.candidate == validation.candidate
    assert checked.package_digest == built.package_digest and path.read_bytes() == before
    other = build_skill_package(root, source_revision="2" * 40)
    mismatch = verify_package_archive(path, expected_package_receipt=other)
    assert mismatch.blocker is not None
    assert mismatch.blocker.code == "archive_receipt_mismatch"


def _write_skill(child: Path, name: str, description: str, extra: str = "") -> None:
    text = f"---\nname: {json.dumps(name)}\ndescription: {json.dumps(description)}\n{extra}\n---\n# Fixture\n"
    (child / "SKILL.md").write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("suffix", "description", "extra", "code"),
    [
        (" ", "valid", "", "name_too_long"),
        ("", "é" * 1024 + " ", "", "description_too_long"),
        ("", "valid", "metadata: {author: false}", "invalid_frontmatter_value"),
        ("", "valid", "metadata: {42: value}", "invalid_frontmatter"),
        ("", "valid", "allowed-tools: [read]", "invalid_frontmatter_value"),
    ],
    ids=["padded-name", "padded-description", "metadata-value", "metadata-key", "allowed-tools"],
)
def test_frontmatter_uses_the_declared_values_in_every_capture(
    tmp_path: Path, suffix: str, description: str, extra: str, code: str
) -> None:
    root, child = _fixture(tmp_path, "a" * 64)
    _write_skill(child, child.name + suffix, description, extra)
    _assert_capture(root, child, code)
    _write_skill(child, child.name, "é" * 1024, "metadata: {author: 'false'}")
    _assert_capture(root, child, None)


def _assert_capture(root: Path, child: Path, code: str | None) -> None:
    direct = validate_skill_package(child, source_revision=REVISION)
    plugin = validate_plugin_package(root, source_revision=REVISION)
    built = build_skill_package(child, source_revision=REVISION)
    assert direct == plugin.skills[0].validation
    assert built.candidate == direct.candidate
    if code:
        assert direct.status == plugin.status == "blocked" and built.status == "blocked"
        assert built.blocker is not None and built.blocker.code == code
        assert direct.identity is None
    else:
        assert direct.status == plugin.status == "pass" and built.status == "built"


@pytest.mark.parametrize("defect", ["reordered", "missing", "role", "parents", "digest"])
def test_imported_pass_requires_canonical_files_and_binding(tmp_path: Path, defect: str) -> None:
    _, child = _fixture(tmp_path)
    _write_skill(child, child.name, "Valid")
    (child / "README.md").write_text("A second file.")
    proof = validate_skill_package(child, source_revision=REVISION)
    assert proof.status == "pass" and proof.candidate is not None
    files = _changed_files(proof.files, defect)
    digest = "f" * 64 if defect == "digest" else candidate_content_sha256(files)
    claimed = proof.candidate.model_copy(update={"content_sha256": digest})
    forged = proof.model_copy(update={"files": files, "candidate": claimed})
    _reject_changed_proof(forged)
    SchemaRegistry().validate("skill-package-validation.v1", proof.model_dump(mode="json"))


@pytest.mark.parametrize("field", ["name", "package_id"])
def test_validation_checks_skill_identity_before_normalization(tmp_path: Path, field: str) -> None:
    _, root = _fixture(tmp_path)
    _write_skill(root, root.name, "Valid")
    proof = validate_skill_package(root, source_revision=REVISION)
    assert proof.status == "pass" and proof.identity is not None
    changed = proof.identity.model_copy(update={field: root.name + " "})
    _reject_changed_proof(proof.model_copy(update={"identity": changed}))


def _changed_files(files: tuple[PackageManifestFile, ...], defect: str) -> tuple[PackageManifestFile, ...]:
    readme, entry = files
    if defect == "reordered":
        return entry, readme
    if defect == "missing":
        return (readme,)
    if defect == "role":
        return readme, entry.model_copy(update={"path": "payload.txt"})
    if defect == "parents":
        return *files, _asset("assets/Guide/a"), _asset("assets/guide/b")
    return files


def _asset(path: str) -> PackageManifestFile:
    return PackageManifestFile(path=path, size_bytes=1, sha256="a" * 64, role=PackageFileRole.ASSET)


def _reject_changed_proof(proof: SkillPackageValidation) -> None:
    payload = proof.model_dump(mode="json")
    with pytest.raises(ValidationError):
        SkillPackageValidation.model_validate(payload)
    with pytest.raises(ValidationError):
        SkillPackageValidation.model_validate(proof)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-validation.v1", payload)


@pytest.mark.parametrize("defect", ["entrypoint", "provenance"])
def test_unbound_zip_cannot_report_success_without_an_expected_receipt(tmp_path: Path, defect: str) -> None:
    path = tmp_path / "package.zip"
    payloads = {"README.md": b"guide"} if defect == "entrypoint" else {"SKILL.md": b"example"}
    manifest = _manifest(payloads)
    if defect == "provenance":
        changed = manifest.provenance.model_copy(update={"source": ("absent.md",)})
        manifest = manifest.model_copy(update={"provenance": changed})
    _write_package_archive(path, payloads, manifest)
    blocked = verify_package_archive(path)
    assert blocked.status == "blocked" and blocked.blocker is not None
    assert blocked.blocker.code == "archive_manifest_invalid"
    assert blocked.candidate is None
    _archive(path)
    assert verify_package_archive(path).status == "pass"


@pytest.mark.parametrize("field", ["package_id", "source_revision", "content_sha256"])
def test_padded_identity_is_rejected_instead_of_repaired_on_import(tmp_path: Path, field: str) -> None:
    _, saved, archive = _contexts(_PluginFixture.create(tmp_path))
    for context in (saved, archive):
        assert isinstance(context, SkillPackageIntakeContextV2 | SkillPackageIntakeContextV3)
        child = context.source.candidate
        forged = child.model_copy(update={field: " " + getattr(child, field)})
        provenance = context.source.model_copy(update={"candidate": forged})
        with pytest.raises(ValidationError):
            type(context.source).model_validate(provenance)
    payloads = {"SKILL.md": b"example"}
    raw = _manifest(payloads).model_dump(mode="json")
    raw["candidate"][field] += "\n"
    _write_package_archive(tmp_path / "child.zip", payloads, raw)
    assert verify_package_archive(tmp_path / "child.zip").status == "blocked"


@pytest.mark.parametrize("receipt_type", ["package", "archive"])
def test_typed_receipt_cannot_relabel_a_file_and_refresh_its_digest(tmp_path: Path, receipt_type: str) -> None:
    path = tmp_path / "example.zip"
    manifest = _archive(path)
    receipt = _receipt(manifest) if receipt_type == "package" else verify_package_archive(path)
    changed = manifest.files[0].model_copy(update={"role": PackageFileRole.ASSET})
    forgery = manifest.model_copy(update={"files": (changed,)})
    digest = canonical_json_sha256(forgery.model_dump(mode="json"))
    forged = receipt.model_copy(update={"manifest": forgery, "package_digest": digest})
    with pytest.raises(ValidationError, match="role must match"):
        type(receipt).model_validate(forged)
    with pytest.raises(ValidationError, match="role must match"):
        type(receipt).model_validate(forged.model_dump(mode="json"))


def _child_sources(tmp_path: Path) -> tuple[Path, tuple[_Context, ...]]:
    fixture = _PluginFixture.create(tmp_path)
    return fixture.root / fixture.request["children"][0]["path"], _contexts(fixture)


@pytest.mark.parametrize(
    "field",
    [
        "candidate.package_id",
        "decision.candidate.content_sha256",
        "source.package_id",
        "normalized_package.identity.name",
        "normalized_package.source.package_id",
    ],
)
def test_intake_checks_each_copy_of_the_candidate(tmp_path: Path, field: str) -> None:
    root, contexts = _child_sources(tmp_path)
    for context in contexts:
        receipt = intake_skill_package(root, context)
        assert receipt.status == "normalized" and receipt.candidate is not None
        payload = receipt.model_dump(mode="json")
        target = payload
        *parts, key = field.split(".")
        for part in parts:
            target = target[part]
        target[key] += " "
        with pytest.raises(ValidationError):
            type(receipt).model_validate(payload)
        with pytest.raises(ContractError):
            SchemaRegistry().validate(receipt.schema_version.replace("/", "."), payload)


def test_intake_rejects_a_padded_revision_before_binding(tmp_path: Path) -> None:
    root, (repository, _, _) = _child_sources(tmp_path)
    receipt = intake_skill_package(root, repository)
    assert receipt.source is not None and receipt.candidate is not None
    revision = receipt.candidate.source_revision + "\n"
    candidate = receipt.candidate.model_copy(update={"source_revision": revision})
    with pytest.raises(ValidationError):
        type(receipt).model_validate(receipt.model_copy(update={"candidate": candidate}))
    with pytest.raises(ValidationError):
        type(repository).model_validate(repository.model_copy(update={"source_revision": revision}))
    payload = receipt.model_dump(mode="json")
    payload["source"]["provenance"]["revision"] = revision
    with pytest.raises(ValidationError):
        type(receipt).model_validate(payload)


def test_source_type_survives_a_valid_edit_and_recovery(tmp_path: Path) -> None:
    root, (repository, saved, archive) = _child_sources(tmp_path)
    entry = root / "SKILL.md"
    before = entry.read_bytes()
    expected = validate_skill_package(entry.parent, source_revision=REVISION).candidate
    entry.write_bytes(before + b"\nUpdated guidance.\n")
    revised = intake_skill_package(entry.parent, repository)
    assert revised.status == "normalized" and revised.candidate != expected
    for source, label in ((saved, "Saved-release"), (archive, "Archive-source")):
        result = intake_skill_package(entry.parent, source)
        assert result.status == "blocked" and result.candidate == revised.candidate
        assert result.validation.findings[0].message == f"{label} provenance does not bind the freshly captured child."
    entry.write_bytes(before)
    assert all(intake_skill_package(entry.parent, item).status == "normalized" for item in (saved, archive))


def _quality_to_safety(fixture: _PluginFixture) -> PluginPreExecutionSafetyEvidence:
    quality = fixture.check()
    capture = quality.final_capture
    assert quality.status == "local_checks_passed" and capture is not None
    assert capture.policy == _POLICY
    screening = screen_plugin_security(fixture.root, capture, policy=_POLICY)
    assert isinstance(screening, SecurityScreeningResult) and screening.status == "needs_review"
    evidence = _assessment_for_capture(capture, screening)
    assert assess_plugin_pre_execution_safety(fixture.root, evidence, policy=_POLICY, checked_at=NOW) is None
    return evidence


def test_plugin_edit_invalidates_only_the_changed_identity(tmp_path: Path) -> None:
    fixture = _PluginFixture.create(tmp_path)
    before = _quality_to_safety(fixture)
    path = fixture.root / "plugin.json"
    manifest = {**json.loads(path.read_text()), "description": "A revised fixture description."}
    path.write_text(json.dumps(manifest))
    stale = assess_plugin_pre_execution_safety(fixture.root, before, policy=_POLICY, checked_at=NOW)
    assert stale is not None and stale.code == "plugin_security_source_changed"
    blocker = fixture.check().blocker
    assert blocker is not None and blocker.code == "plugin_quality_root_mismatch"
    _bind_request(fixture.request, _capture(fixture.root))
    fixture.presentation = presentation_request(fixture.root)
    after = _quality_to_safety(fixture)
    assert before.validation.candidate != after.validation.candidate
    assert before.validation.skills == after.validation.skills


def _pin_source(fixture: _PluginFixture, kind: str) -> None:
    _bind_request(fixture.request, _capture(fixture.root))
    fixture.presentation = presentation_request(fixture.root)
    if kind == "folder":
        return
    snapshot = _saved_snapshot(fixture.request)
    child = fixture.request["children"][0]
    _bind_saved_child(child, snapshot)
    fixture.request.update(schema_version="plugin-quality-request/v2", source_snapshot=snapshot)
    if kind == "archive":
        archive = _archive_snapshot(snapshot)
        _bind_archive_child(child["request"], archive)
        fixture.request.update(schema_version="plugin-quality-request/v3", source_snapshot=archive)


@pytest.mark.parametrize("kind", ["folder", "saved", "archive"])
def test_unrestorable_shared_file_stops_before_child_work(tmp_path: Path, kind: str) -> None:
    fixture = _PluginFixture.create(tmp_path)
    alias = fixture.root / "plugin.json."
    alias.write_text("shadow")
    _pin_source(fixture, kind)
    result = fixture.check()
    assert result.status == "blocked" and result.children == ()
    assert result.blocker is not None and result.blocker.code == "plugin_quality_root_mismatch"
    alias.unlink()
    _pin_source(fixture, kind)
    assert fixture.check().status == "local_checks_passed"


def test_policy_block_retains_identity_but_cannot_reassign_another_candidate(tmp_path: Path) -> None:
    _, root = _fixture(tmp_path)
    _write_skill(root, root.name, "Valid")
    policy = SkillValidationPolicy(required_files=("missing.md",))
    result = validate_skill_package(root, source_revision=REVISION, policy=policy)
    assert result.status == "blocked" and result.identity is not None
    assert result.candidate is not None
    assert result.candidate == validate_skill_package(root, source_revision=REVISION).candidate
    changed = result.candidate.model_copy(update={"package_id": "other"})
    _reject_changed_proof(result.model_copy(update={"candidate": changed}))


def test_copied_blocker_cannot_become_a_pass_by_using_its_wire_severity(tmp_path: Path) -> None:
    _, root = _fixture(tmp_path)
    _write_skill(root, root.name, "Valid")
    policy = SkillValidationPolicy(required_files=("missing.md",))
    blocked = validate_skill_package(root, source_revision=REVISION, policy=policy)
    finding = blocked.findings[0].model_copy(update={"severity": "blocker"})
    forged = blocked.model_copy(update={"status": "pass", "findings": (finding,)})
    with pytest.raises(ValidationError, match="blocker"):
        SkillPackageValidation.model_validate(forged)
    with pytest.raises(ValidationError, match="blocker"):
        SkillPackageValidation.model_validate({**blocked.model_dump(mode="json"), "status": "pass"})


@pytest.mark.parametrize("padding", [" ", "\n"])
@pytest.mark.parametrize("part", ["candidate", "file"])
def test_zip_rejects_padded_digest_with_or_without_a_receipt(tmp_path: Path, part: str, padding: str) -> None:
    payloads = {"SKILL.md": b"valid"}
    manifest = _manifest(payloads)
    raw = manifest.model_dump(mode="json")
    if part == "candidate":
        raw["candidate"]["source_revision"] += padding
    else:
        raw["files"][0]["sha256"] += padding
    path = tmp_path / "padded.zip"
    _write_package_archive(path, payloads, raw)
    for expected in (None, _receipt(manifest)):
        result = verify_package_archive(path, expected_package_receipt=expected)
        assert result.blocker is not None and result.blocker.code == "archive_manifest_invalid"


@pytest.mark.parametrize("padding", [" ", "\n"])
@pytest.mark.parametrize("field", ["candidate", "manifest", "file", "package_digest"])
def test_expected_receipt_rejects_padded_bindings(tmp_path: Path, field: str, padding: str) -> None:
    path = tmp_path / "clean.zip"
    receipt = _receipt(_archive(path))
    padded = _pad_receipt(receipt, field, padding)
    with pytest.raises(ValidationError):
        PackageReceiptV2.model_validate(padded)
    raw = padded.model_dump(mode="json")
    with pytest.raises(ValidationError):
        PackageReceiptV2.model_validate(raw)
    result = verify_package_archive(path, expected_package_receipt=padded)
    assert result.blocker is not None and result.blocker.code == "archive_receipt_invalid"
    legacy = PackageReceipt.model_validate({**raw, "schema_version": "package-receipt/v1"})
    assert legacy.candidate == receipt.candidate and legacy.manifest == receipt.manifest


@pytest.mark.parametrize(
    ("size", "valid", "legacy_valid"), [("1", False, True), (True, False, True), (1.5, False, False), (1.0, True, True)]
)
def test_bound_receipt_and_zip_check_the_original_file_size(
    tmp_path: Path, size: object, valid: bool, legacy_valid: bool
) -> None:
    path = tmp_path / "one.zip"
    payloads = {"SKILL.md": b"x"}
    receipt = _receipt(_archive(path, payloads=payloads))
    assert verify_package_archive(path, expected_package_receipt=receipt).status == "pass"
    _check_typed_size(path, receipt, size, valid)
    raw = receipt.model_dump(mode="json")
    raw["manifest"]["files"][0]["size_bytes"] = size
    _write_package_archive(path, payloads, raw["manifest"])
    _check_size_on_wire(path, receipt, raw, valid)
    _check_legacy_size(receipt, raw, legacy_valid)


def _check_typed_size(path: Path, receipt: PackageReceiptV2, size: object, valid: bool) -> None:
    manifest = receipt.manifest
    assert manifest is not None
    entry = manifest.files[0].model_copy(update={"size_bytes": size})
    copied = receipt.model_copy(update={"manifest": manifest.model_copy(update={"files": (entry,)})})
    result = verify_package_archive(path, expected_package_receipt=copied)
    if valid:
        assert PackageReceiptV2.model_validate(copied) == receipt
        assert result.status == "pass" and result.package_digest == receipt.package_digest
        return
    with pytest.raises(ValidationError):
        PackageReceiptV2.model_validate(copied)
    assert result.blocker is not None and result.blocker.code == "archive_receipt_invalid"


def _check_size_on_wire(path: Path, receipt: PackageReceiptV2, raw: dict[str, object], valid: bool) -> None:
    checked = verify_package_archive(path)
    if valid:
        SchemaRegistry().validate("package-receipt.v2", raw)
        parsed = PackageReceiptV2.model_validate(raw)
        assert parsed == receipt and parsed.manifest is not None
        assert type(parsed.manifest.files[0].size_bytes) is int
        assert checked.status == "pass" and checked.package_digest == receipt.package_digest
        return
    with pytest.raises(ValidationError):
        PackageReceiptV2.model_validate(raw)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("package-receipt.v2", raw)
    assert checked.blocker is not None and checked.blocker.code == "archive_manifest_invalid"


def _check_legacy_size(receipt: PackageReceiptV2, raw: dict[str, object], valid: bool) -> None:
    legacy = {**raw, "schema_version": "package-receipt/v1"}
    if valid:
        assert PackageReceipt.model_validate(legacy).manifest == receipt.manifest
    else:
        with pytest.raises(ValidationError):
            PackageReceipt.model_validate(legacy)


def _pad_receipt(receipt: PackageReceiptV2, field: str, padding: str) -> PackageReceiptV2:
    candidate, manifest = receipt.candidate, receipt.manifest
    assert candidate is not None and manifest is not None and receipt.package_digest is not None
    padded = candidate.model_copy(update={"source_revision": candidate.source_revision + padding})
    entry = manifest.files[0]
    altered = entry.model_copy(update={"sha256": entry.sha256 + padding})
    mutations: dict[str, dict[str, object]] = {
        "candidate": {"candidate": padded},
        "manifest": {"manifest": manifest.model_copy(update={"candidate": padded})},
        "file": {"manifest": manifest.model_copy(update={"files": (altered,)})},
        "package_digest": {"package_digest": receipt.package_digest + padding},
    }
    return receipt.model_copy(update=mutations[field])
