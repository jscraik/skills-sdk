from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_installation_planning import _plan
from test_pre_execution_safety_contracts import NOW, synthetic_safety_evidence
from test_provider_execution_contracts import _request
from test_registry_preparation import _prepare

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.lifecycle import RuntimeLock
from skills_sdk.models.packaging import (
    PackageFileRole,
    PackageHardeningCheck,
    PackageHardeningPolicy,
    PackageHardeningReceipt,
    PackageManifestFile,
    PackageReceiptV2,
)
from skills_sdk.models.pre_execution_safety import PreExecutionSafetyEvidence
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.packaging import build_skill_package, harden_skill_package
from skills_sdk.validation.security_screening import assess_pre_execution_safety, screen_package_security

REVISION = "1" * 40


def _clock() -> datetime:
    return datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


def _skill(root: Path, *, readme: bool = True) -> Path:
    root.mkdir()
    (root / "SKILL.md").write_text(
        f"---\nname: {root.name}\ndescription: Hardening fixture.\nmetadata:\n  version: 1.0.0\n---\n\n# Fixture\n",
        encoding="utf-8",
    )
    if readme:
        (root / "README.md").write_text("# Fixture\n", encoding="utf-8")
    return root


def _receipt_with_extra_file(package_receipt: PackageReceiptV2, extra_file: PackageManifestFile) -> PackageReceiptV2:
    """Return a validated receipt whose digest covers the added manifest file."""

    payload = package_receipt.model_dump(mode="json")
    assert payload["manifest"] is not None
    payload["manifest"]["files"].append(extra_file.model_dump(mode="json"))
    payload["manifest"]["files"].sort(key=lambda item: item["path"])
    payload["included_files"].append(extra_file.path)
    payload["included_files"].sort()
    files = tuple(PackageManifestFile.model_validate(item) for item in payload["manifest"]["files"])
    content_digest = candidate_content_sha256(files)
    payload["candidate"]["content_sha256"] = content_digest
    payload["manifest"]["candidate"]["content_sha256"] = content_digest
    payload["package_digest"] = canonical_json_sha256(payload["manifest"])
    return PackageReceiptV2.model_validate(payload)


def test_hardening_passes_and_binds_exact_build_candidate(tmp_path: Path) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)

    assert package_receipt.schema_version == "package-receipt/v2"

    receipt = harden_skill_package(package_receipt)

    assert receipt.status == "pass"
    assert receipt.candidate == package_receipt.candidate
    assert receipt.package_digest == package_receipt.package_digest
    assert receipt.effective_policy == PackageHardeningPolicy()
    assert receipt.blockers == ()
    assert receipt.mutation_performed is False
    SchemaRegistry().validate("package-hardening.v1", receipt.model_dump(mode="json"))


def test_hardening_blocks_missing_required_readme(tmp_path: Path) -> None:
    package_receipt = build_skill_package(
        _skill(tmp_path / "fixture", readme=False), source_revision=REVISION, clock=_clock
    )

    receipt = harden_skill_package(package_receipt)

    assert receipt.status == "blocked"
    assert receipt.build_status == "built"
    assert receipt.package_digest == package_receipt.package_digest
    assert {item.id for item in receipt.blockers} == {"required_package_roles"}


def test_hardening_policy_can_explicitly_make_readme_optional(tmp_path: Path) -> None:
    package_receipt = build_skill_package(
        _skill(tmp_path / "fixture", readme=False), source_revision=REVISION, clock=_clock
    )

    receipt = harden_skill_package(package_receipt, policy=PackageHardeningPolicy(require_readme=False))

    assert receipt.status == "pass"
    assert receipt.effective_policy.require_readme is False


def test_hardening_exposes_budget_warning_without_hiding_it(tmp_path: Path) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)

    receipt = harden_skill_package(package_receipt, policy=PackageHardeningPolicy(max_file_count=1))

    assert receipt.status == "pass"
    assert [item.id for item in receipt.warnings] == ["package_size_budget"]
    assert receipt.warnings[0] in receipt.hardening_checks


def test_hardening_blocks_forbidden_manifest_paths_without_mutation(tmp_path: Path) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)
    assert package_receipt.manifest is not None
    unsafe_file = _manifest_file("references/.env.production")
    unsafe_receipt = _receipt_with_extra_file(package_receipt, unsafe_file)

    receipt = harden_skill_package(unsafe_receipt)

    assert receipt.status == "blocked"
    assert receipt.package_digest == unsafe_receipt.package_digest
    assert {item.id for item in receipt.blockers} == {"forbidden_package_paths"}
    assert receipt.mutation_performed is False


@pytest.mark.parametrize(
    "unsafe_path",
    (
        "credentials.json",
        "secrets.json",
        "references/access.token",
        ".ssh/config",
        ".gnupg/pubring.kbx",
        ".mypy_cache/state.json",
        ".pytest_cache/state.json",
        ".ruff_cache/state.json",
        ".venv/pyvenv.cfg",
        "venv/pyvenv.cfg",
        ".tox/config",
        "references/skill-package-validation.json",
        "references/build-receipt.json",
    ),
)
def test_hardening_uses_canonical_validator_path_safety_policy(tmp_path: Path, unsafe_path: str) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)
    assert package_receipt.manifest is not None
    unsafe_file = _manifest_file(unsafe_path)
    unsafe_receipt = _receipt_with_extra_file(package_receipt, unsafe_file)

    receipt = harden_skill_package(unsafe_receipt)

    assert receipt.status == "blocked"
    assert {item.id for item in receipt.blockers} == {"forbidden_package_paths"}


def _manifest_file(path: str) -> PackageManifestFile:
    role = PackageFileRole.REFERENCE if path.startswith("references/") else PackageFileRole.ASSET
    return PackageManifestFile(path=path, sha256="0" * 64, size_bytes=0, role=role)


def _blocked_receipt(build: PackageReceiptV2, included_files: tuple[str, ...]) -> PackageReceiptV2:
    payload = build.model_dump(mode="json")
    payload.update(
        status="blocked",
        package_digest=None,
        blocker={"code": "synthetic_blocker", "message": "Synthetic blocked build.", "evidence_refs": ()},
        included_files=included_files,
    )
    return PackageReceiptV2.model_validate(payload)


def test_hardening_checks_literal_included_entrypoint_path(tmp_path: Path) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)
    blocked = _blocked_receipt(package_receipt, ("README.md",))

    receipt = harden_skill_package(blocked)

    required = next(item for item in receipt.hardening_checks if item.id == "required_package_roles")
    assert required.status == "blocker"
    assert required.evidence == ("README.md",)


def test_hardening_check_has_one_status_axis() -> None:
    check = PackageHardeningCheck(
        id="single_status_axis",
        status="warning",
        message="One status field carries the decision.",
    )
    payload = check.model_dump(mode="json")
    payload["severity"] = "blocker"

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PackageHardeningCheck.model_validate(payload)


def test_hardening_propagates_blocked_build_without_claiming_digest(tmp_path: Path) -> None:
    root = _skill(tmp_path / "fixture")
    (root / "SKILL.md").write_text("---\nname: other\ndescription: Invalid identity.\n---\n", encoding="utf-8")
    package_receipt = build_skill_package(root, source_revision=REVISION, clock=_clock)

    receipt = harden_skill_package(package_receipt)

    assert receipt.status == "blocked"
    assert receipt.build_status == "blocked"
    assert receipt.package_digest is None
    assert "package_receipt_built" in {item.id for item in receipt.blockers}


def test_hardening_receipt_rejects_warning_projection_drift(tmp_path: Path) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)
    payload = harden_skill_package(package_receipt).model_dump(mode="json")
    payload["warnings"] = [payload["hardening_checks"][0]]

    with pytest.raises(ValidationError, match="projections"):
        PackageHardeningReceipt.model_validate(payload)


def test_hardening_returns_typed_blocker_for_partial_blocked_manifest(tmp_path: Path) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)
    assert package_receipt.manifest is not None
    blocked = _blocked_receipt(package_receipt, ("SKILL.md",))

    receipt = harden_skill_package(blocked)

    assert receipt.status == "blocked"
    assert receipt.build_status == "blocked"
    assert receipt.package_digest is None
    assert receipt.file_count == 1
    assert "package_receipt_built" in {item.id for item in receipt.blockers}
    budget = next(item for item in receipt.hardening_checks if item.id == "package_size_budget")
    assert budget.evidence[0] == "files:1/250"


def test_hardening_revalidates_copied_receipt_before_use(tmp_path: Path) -> None:
    package_receipt = build_skill_package(_skill(tmp_path / "fixture"), source_revision=REVISION, clock=_clock)
    assert package_receipt.manifest is not None
    altered_manifest = package_receipt.manifest.model_copy(update={"version": "9.9.9"})
    stale_receipt = package_receipt.model_copy(update={"manifest": altered_manifest})

    with pytest.raises(ValidationError, match="digest must match"):
        harden_skill_package(stale_receipt)


def _one_byte_readme(root: Path) -> tuple[PackageReceiptV2, PackageReceiptV2]:
    _skill(root)
    (root / "README.md").write_bytes(b"x")
    built = build_skill_package(root, source_revision=REVISION, clock=_clock)
    assert built.manifest is not None and built.status == "built"
    readme, entry = built.manifest.files
    assert readme.path == "README.md" and readme.size_bytes == 1
    bad_size = readme.model_copy(update={"size_bytes": True})
    forged = built.manifest.model_copy(update={"files": (bad_size, entry)})
    return built, built.model_copy(update={"manifest": forged})


def test_screening_validates_the_original_file_size(tmp_path: Path) -> None:
    root = tmp_path / "synthetic-skill"
    built, forged = _one_byte_readme(root)
    result = screen_package_security(root, built)
    assert not isinstance(result, PackageSafetyBlocker) and result.status == "pass"
    blocked = screen_package_security(root, forged)
    assert isinstance(blocked, PackageSafetyBlocker) and blocked.code == "invalid_security_source"


@pytest.mark.parametrize("stage", ["hardening", "preparation", "plan"])
def test_receipt_consumers_revalidate_before_json_can_coerce_a_file_size(tmp_path: Path, stage: str) -> None:
    built, forged = _one_byte_readme(tmp_path / "synthetic-skill")
    assert built.manifest is not None
    hardening = harden_skill_package(built)
    prepared = _prepare(built, version=built.manifest.version, hardening=hardening)
    assert prepared.status == "prepared"
    assert _plan(built, prepared, RuntimeLock()).status == "planned"
    with pytest.raises(ValidationError):
        if stage == "hardening":
            harden_skill_package(forged)
        elif stage == "preparation":
            _prepare(forged, version=built.manifest.version, hardening=hardening)
        else:
            _plan(forged, prepared, RuntimeLock())


def _bound_review(root: Path, built: PackageReceiptV2) -> tuple[ProviderExecutionRequest, PreExecutionSafetyEvidence]:
    screening = screen_package_security(root, built)
    assert not isinstance(screening, PackageSafetyBlocker)
    evidence = synthetic_safety_evidence(built, screening, NOW)
    safety = evidence.safety_receipt
    request = _request()
    request.update(
        candidate=built.candidate,
        package_safety_receipt_id=safety.receipt_id,
        package_safety_receipt_sha256=canonical_json_sha256(safety.model_dump(mode="json")),
    )
    return ProviderExecutionRequest.model_validate(request), evidence


@pytest.mark.parametrize("form", ["typed", "mixed", "wire"])
def test_pre_execution_rechecks_the_original_receipt(tmp_path: Path, form: str) -> None:
    root = tmp_path / "synthetic-skill"
    built, forged = _one_byte_readme(root)
    request, evidence = _bound_review(root, built)
    assert assess_pre_execution_safety(request, evidence, checked_at=NOW, package_root=root) is None
    changed = _alter_review(evidence, forged, form)
    with pytest.raises(ValidationError):
        PreExecutionSafetyEvidence.model_validate(changed)
    blocker = assess_pre_execution_safety(request, changed, checked_at=NOW, package_root=root)
    assert blocker is not None and blocker.code == "invalid_package_safety_evidence"


def _alter_review(evidence: PreExecutionSafetyEvidence, forged: PackageReceiptV2, form: str) -> object:
    if form == "typed":
        return evidence.model_copy(update={"package_receipt": forged})
    raw = evidence.model_dump(mode="json")
    if form == "mixed":
        raw["package_receipt"] = forged
    else:
        raw["package_receipt"]["manifest"]["files"][0]["size_bytes"] = True
    return raw
