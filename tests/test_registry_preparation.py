from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

import pytest
from pydantic import ValidationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.distribution import prepare_private_registry_candidate
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import (
    PackageHardeningCheck,
    PackageHardeningReceipt,
    PackageReceiptBlocker,
    PackageReceiptV2,
)
from skills_sdk.models.registry import RegistryIdentity, RegistryPreparationReceipt, RegistryPreparationRequest
from skills_sdk.packaging import harden_skill_package

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "package-receipts"
_REDACTED_BLOCKER_MESSAGE = "Source blocker metadata was redacted; use its digest for identity."
_UNSAFE_PUBLIC_TEXTS = (
    "source]/etc/company/config.json",
    "client_secret2 opaque-value",
    "accessToken2 opaque-value",
    "password=opaque-value",
    "dbPassword=opaque-value",
    "client_key_prod=opaque-value",
    "AWS_ACCESS_KEY_ID_PROD=opaque-value",
    'source="/opt/company/config.json"',
    "source=/etc/company/config.json",
    "-----BEGIN " + "PRIVATE KEY----- synthetic",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.signaturevalue",
    "source at file:///opt/tool/config",
    "source at /" + "home/alice/private.json",
    "source at C:\\Users\\alice\\private.json",
    "declared token\x1c=opaque-value",
)


def test_safe_identifier_and_relative_evidence_survive_screening() -> None:
    from skills_sdk.models.registry import registry_evidence_is_redaction_safe

    assert registry_evidence_is_redaction_safe("client-keyboard")
    assert (
        _request(package_name="client-keyboard", evidence=("evidence/build-/report.json",)).package_name
        == "client-keyboard"
    )
    assert registry_evidence_is_redaction_safe("evidence/build-/report.json")
    assert registry_evidence_is_redaction_safe("evidence/safe.json")
    assert not registry_evidence_is_redaction_safe("/" + "home/alice/private.json")
    assert registry_evidence_is_redaction_safe("a" * 65536)


def _nested_strings(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, dict):
        return _strings_from_items(value.values())
    if isinstance(value, list):
        return _strings_from_items(value)
    return ()


def _strings_from_items(items: Iterable[object]) -> tuple[str, ...]:
    return tuple(text for item in items for text in _nested_strings(item))


def _request(
    *,
    package_name: str = "synthetic-skill",
    version: str = "0.1.0",
    evidence: tuple[str, ...] = ("evidence/private-registry-preparation.json",),
    namespace: str = "example-team",
) -> RegistryPreparationRequest:
    return RegistryPreparationRequest(
        registry=RegistryIdentity(registry_id="private-registry", namespace=namespace),
        package_name=package_name,
        version=version,
        evidence=evidence,
    )


def _with_hardening_blocker(
    baseline: PackageHardeningReceipt, blocker: PackageHardeningCheck
) -> PackageHardeningReceipt:
    return baseline.model_copy(
        update={
            "status": "blocked",
            "hardening_checks": (*baseline.hardening_checks, blocker),
            "blockers": (blocker,),
        }
    )


def _package_receipt() -> PackageReceiptV2:
    payload = json.loads((FIXTURE_ROOT / "accepted-v2.json").read_text(encoding="utf-8"))
    return PackageReceiptV2.model_validate(payload)


def _policy_blocker(
    evidence: tuple[str, ...], message: str = "policy blocked", *, check_id: str = "policy_blocked"
) -> PackageHardeningCheck:
    return PackageHardeningCheck(id=check_id, status="blocker", message=message, evidence=evidence)


def _blocked_package(code: str, message: str) -> PackageReceiptV2:
    payload = json.loads((FIXTURE_ROOT / "blocked-v2.json").read_text(encoding="utf-8"))
    blocker = PackageReceiptBlocker(code=code, message=message, evidence_refs=("evidence/safe.json",))
    return PackageReceiptV2.model_validate(payload).model_copy(update={"blocker": blocker})


def _prepare(
    package: PackageReceiptV2,
    *,
    package_name: str = "synthetic-skill",
    version: str = "0.1.0",
    evidence: tuple[str, ...] = ("evidence/private-registry-preparation.json",),
    namespace: str = "example-team",
    hardening: PackageHardeningReceipt | None = None,
) -> RegistryPreparationReceipt:
    source = harden_skill_package(package) if hardening is None else hardening
    request = _request(package_name=package_name, version=version, evidence=evidence, namespace=namespace)
    return prepare_private_registry_candidate(package, source, request)


def test_preparation_is_deterministic_bound_and_non_publishing() -> None:
    package_receipt = _package_receipt()
    first = _prepare(package_receipt)
    second = _prepare(package_receipt)
    assert first == second
    assert first.status == "prepared"
    assert first.candidate == package_receipt.candidate
    assert first.package_digest == package_receipt.package_digest
    assert first.manifest_digest == package_receipt.package_digest
    assert first.hardening_receipt_sha256 is not None
    assert first.mutation_performed is False
    assert first.publication_performed is False


def test_preparation_identity_binds_evidence_and_registry() -> None:
    package_receipt = _package_receipt()
    first = _prepare(package_receipt)
    changed_evidence = _prepare(package_receipt, evidence=("evidence/other.json",))
    changed_registry = _prepare(package_receipt, namespace="other-team")
    assert first.receipt_id != changed_evidence.receipt_id
    assert first.receipt_id != changed_registry.receipt_id


def test_preparation_rejects_duplicate_evidence_paths() -> None:
    with pytest.raises(ValidationError, match="evidence paths must be unique"):
        _prepare(
            _package_receipt(),
            evidence=("evidence/result.json", "evidence/result.json"),
        )


def test_duplicate_projected_hardening_evidence_is_deduplicated() -> None:
    package_receipt = _package_receipt()
    baseline = harden_skill_package(package_receipt)
    blocker = _policy_blocker(("evidence/repeated.json", "evidence/repeated.json"))
    hardening = _with_hardening_blocker(baseline, blocker)
    result = _prepare(package_receipt, hardening=hardening)

    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.blocker.evidence_refs == ("evidence/repeated.json",)


@pytest.mark.parametrize(("field", "value"), [("package_name", "sk-live-secret"), ("version", "sk-live-secret")])
def test_preparation_revalidates_credential_shaped_public_package_fields(field: str, value: str) -> None:
    request = RegistryPreparationRequest.model_construct(
        registry=RegistryIdentity(registry_id="private-registry", namespace="example-team"),
        package_name="synthetic-skill",
        version="0.1.0",
        evidence=("evidence/private-registry-preparation.json",),
    )
    object.__setattr__(request, field, value)

    with pytest.raises(ValidationError, match="credential-shaped"):
        prepare_private_registry_candidate(
            _package_receipt(),
            harden_skill_package(_package_receipt()),
            request,
        )


def test_blocked_package_receipt_stays_blocked_without_digest_claims() -> None:
    payload = json.loads((FIXTURE_ROOT / "blocked-v2.json").read_text(encoding="utf-8"))
    package_receipt = PackageReceiptV2.model_validate(payload)
    result = _prepare(package_receipt)
    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.package_digest is None
    assert result.manifest_digest is None
    assert result.hardening_receipt_sha256 is None
    assert package_receipt.blocker is not None
    assert result.blocker.code == package_receipt.blocker.code
    assert result.blocker.message == package_receipt.blocker.message


@pytest.mark.parametrize("unsafe_text", _UNSAFE_PUBLIC_TEXTS)
def test_unsafe_package_blocker_metadata_is_redacted(unsafe_text: str) -> None:
    package_receipt = _blocked_package("source_blocked", unsafe_text)
    result = _prepare(package_receipt)

    assert package_receipt.blocker is not None
    assert result.blocker is not None
    assert result.blocker.code == "source_blocker_redacted"
    assert result.blocker.evidence_refs == ("evidence/safe.json",)
    assert result.blocker.source_blocker_sha256 == canonical_json_sha256(
        package_receipt.blocker.model_dump(mode="json")
    )
    assert result.blocker.message == _REDACTED_BLOCKER_MESSAGE
    assert all(unsafe_text not in text for text in _nested_strings(result.model_dump(mode="json")))


def test_credential_shaped_package_blocker_code_is_redacted() -> None:
    package_receipt = _blocked_package("ghp_secret_marker", "source blocked")
    result = _prepare(package_receipt)

    assert package_receipt.blocker is not None
    assert result.blocker is not None
    assert result.blocker.code == "source_blocker_redacted"
    assert result.blocker.message == _REDACTED_BLOCKER_MESSAGE
    assert result.blocker.source_blocker_sha256 == canonical_json_sha256(
        package_receipt.blocker.model_dump(mode="json")
    )
    assert all("ghp_secret_marker" not in text for text in _nested_strings(result.model_dump(mode="json")))


def _mismatched_hardening(hardening: PackageHardeningReceipt) -> PackageHardeningReceipt:
    other = PackageCandidateIdentity(package_id="synthetic-skill", source_revision="2" * 40, content_sha256="d" * 64)
    unrelated_warning = PackageHardeningCheck(
        id="unrelated_warning", status="warning", message="warning from a different candidate"
    )
    return hardening.model_copy(
        update={
            "candidate": other,
            "hardening_checks": (*hardening.hardening_checks, unrelated_warning),
            "warnings": (unrelated_warning,),
        }
    )


def test_hardening_identity_mismatch_is_typed_and_identity_bound() -> None:
    package_receipt = _package_receipt()
    hardening = harden_skill_package(package_receipt)
    assert hardening.candidate is not None
    mismatched = _mismatched_hardening(hardening)
    result = _prepare(package_receipt, hardening=mismatched)
    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.blocker.code == "hardening_identity_mismatch"
    assert result.hardening_receipt_sha256 is None
    assert result.warnings == ()


def test_blocked_identity_binds_complete_hardening_receipt() -> None:
    package_receipt = _package_receipt()
    hardening = harden_skill_package(package_receipt)
    assert hardening.candidate is not None
    first_candidate = hardening.candidate.model_copy(update={"source_revision": "2" * 40})
    second_candidate = hardening.candidate.model_copy(update={"source_revision": "3" * 40})
    first = _prepare(package_receipt, hardening=hardening.model_copy(update={"candidate": first_candidate}))
    second = _prepare(package_receipt, hardening=hardening.model_copy(update={"candidate": second_candidate}))
    assert first.receipt_id != second.receipt_id


def test_manifest_version_mismatch_is_typed_blocker() -> None:
    result = _prepare(_package_receipt(), version="9.9.9")
    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.blocker.code == "package_version_mismatch"


def test_manifest_version_mismatch_retains_hardening_blockers() -> None:
    package_receipt = _package_receipt()
    baseline = harden_skill_package(package_receipt)
    hardening_blocker = _policy_blocker(("evidence/policy.json",))
    hardening = _with_hardening_blocker(baseline, hardening_blocker)

    result = _prepare(package_receipt, hardening=hardening, version="9.9.9")

    assert result.blocker is not None
    assert result.blocker.code == "package_version_mismatch"
    assert tuple(blocker.code for blocker in result.blockers) == ("package_version_mismatch", "policy_blocked")


def test_package_name_mismatch_is_typed_blocker() -> None:
    result = _prepare(_package_receipt(), package_name="different-skill")
    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.blocker.code == "package_name_mismatch"
    assert result.package_digest is None
    assert result.manifest_digest is None
    assert result.hardening_receipt_sha256 is None
    assert result.publication_performed is False


def test_valid_long_package_id_returns_typed_registry_blocker() -> None:
    payload = json.loads((FIXTURE_ROOT / "accepted-v2.json").read_text(encoding="utf-8"))
    long_package_id = "p" * 65
    payload["candidate"]["package_id"] = long_package_id
    payload["manifest"]["candidate"]["package_id"] = long_package_id
    payload["package_digest"] = canonical_json_sha256(payload["manifest"])
    package_receipt = PackageReceiptV2.model_validate(payload)

    result = _prepare(package_receipt, package_name=long_package_id)
    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.blocker.code == "registry_package_name_unsupported"
    assert result.package_digest is None
    assert result.publication_performed is False


def test_valid_non_semver_package_version_returns_typed_registry_blocker() -> None:
    payload = json.loads((FIXTURE_ROOT / "accepted-v2.json").read_text(encoding="utf-8"))
    payload["manifest"]["version"] = "release"
    payload["package_digest"] = canonical_json_sha256(payload["manifest"])
    package_receipt = PackageReceiptV2.model_validate(payload)

    result = _prepare(package_receipt, version="release")
    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.blocker.code == "registry_version_unsupported"
    assert result.package_digest is None
    assert result.publication_performed is False


def _blocked_checks() -> tuple[PackageHardeningCheck, ...]:
    first = PackageHardeningCheck(
        id="hardening_blocked",
        status="blocker",
        message="hardening blocked",
        evidence=("evidence/hardening-first.json",),
    )
    second = PackageHardeningCheck(
        id="provenance_blocked",
        status="blocker",
        message="provenance blocked",
        evidence=("sensor:policy",),
    )
    return first, second


def _blocked_with_warning(baseline: PackageHardeningReceipt) -> tuple[PackageHardeningCheck, PackageHardeningReceipt]:
    blockers = _blocked_checks()
    warning = _budget_warning("warning contains sk-live-secret", ("ghp_synthetic-secret",))
    return warning, baseline.model_copy(
        update={
            "status": "blocked",
            "hardening_checks": (*baseline.hardening_checks, *blockers, warning),
            "blockers": blockers,
            "warnings": (warning,),
        }
    )


def test_all_hardening_blockers_and_evidence_are_preserved_deterministically() -> None:
    package_receipt = _package_receipt()
    baseline = harden_skill_package(package_receipt)
    warning, hardening = _blocked_with_warning(baseline)
    first = _prepare(package_receipt, hardening=hardening)
    second = _prepare(package_receipt, hardening=hardening)
    assert first == second
    assert first.status == "blocked"
    assert first.blocker == first.blockers[0]
    _assert_projected_blockers(first)
    _assert_projected_warning(first, warning)
    assert first.publication_performed is False


def _assert_projected_blockers(first: RegistryPreparationReceipt) -> None:
    assert [(item.code, item.evidence_refs) for item in first.blockers] == [
        ("hardening_blocked", ("evidence/hardening-first.json",)),
        ("provenance_blocked", ()),
    ]
    assert tuple(item.message for item in first.blockers) == ("hardening blocked", "provenance blocked")
    assert [item.source_evidence_sha256 for item in first.blockers] == [
        (),
        (canonical_json_sha256("sensor:policy"),),
    ]


def _assert_projected_warning(first: RegistryPreparationReceipt, warning: PackageHardeningCheck) -> None:
    assert first.warnings[0].warning_sha256 == canonical_json_sha256(warning.model_dump(mode="json"))
    assert first.warnings[0].evidence_refs == ()
    assert first.warnings[0].source_evidence_sha256 == (canonical_json_sha256("ghp_synthetic-secret"),)
    assert "sk-live-secret" not in first.model_dump_json()
    assert "ghp_synthetic-secret" not in first.model_dump_json()


@pytest.mark.parametrize("unsafe_evidence", _UNSAFE_PUBLIC_TEXTS)
def test_unsafe_hardening_evidence_is_digest_bound_not_exposed(unsafe_evidence: str) -> None:
    package_receipt = _package_receipt()
    baseline = harden_skill_package(package_receipt)
    blocker = _policy_blocker((unsafe_evidence,))
    hardening = _with_hardening_blocker(baseline, blocker)
    result = _prepare(package_receipt, hardening=hardening)

    assert result.status == "blocked"
    assert result.blocker is not None
    assert result.blocker.evidence_refs == ()
    assert result.blocker.source_evidence_sha256 == (canonical_json_sha256(unsafe_evidence),)
    assert all(unsafe_evidence not in text for text in _nested_strings(result.model_dump(mode="json")))


@pytest.mark.parametrize("unsafe_text", _UNSAFE_PUBLIC_TEXTS)
def test_unsafe_hardening_blocker_metadata_is_redacted_and_digest_bound(unsafe_text: str) -> None:
    package_receipt = _package_receipt()
    baseline = harden_skill_package(package_receipt)
    blocker = _policy_blocker(("evidence/safe.json",), message=unsafe_text)
    hardening = _with_hardening_blocker(baseline, blocker)
    result = _prepare(package_receipt, hardening=hardening)

    assert result.blocker is not None
    assert result.blocker.code == "source_blocker_redacted"
    assert result.blocker.message == _REDACTED_BLOCKER_MESSAGE
    assert result.blocker.source_blocker_sha256 == canonical_json_sha256(blocker.model_dump(mode="json"))
    assert result.blocker.evidence_refs == ("evidence/safe.json",)
    assert all(unsafe_text not in text for text in _nested_strings(result.model_dump(mode="json")))


def test_credential_shaped_hardening_blocker_code_is_redacted() -> None:
    package_receipt = _package_receipt()
    baseline = harden_skill_package(package_receipt)
    blocker = _policy_blocker(("evidence/safe.json",), "source blocked", check_id="ghp_secret_marker")
    hardening = _with_hardening_blocker(baseline, blocker)
    result = _prepare(package_receipt, hardening=hardening)

    assert result.blocker is not None
    assert result.blocker.code == "source_blocker_redacted"
    assert result.blocker.message == _REDACTED_BLOCKER_MESSAGE
    assert result.blocker.source_blocker_sha256 == canonical_json_sha256(blocker.model_dump(mode="json"))
    assert all("ghp_secret_marker" not in text for text in _nested_strings(result.model_dump(mode="json")))


def _with_hardening_warning(
    baseline: PackageHardeningReceipt, warning: PackageHardeningCheck
) -> PackageHardeningReceipt:
    return baseline.model_copy(
        update={
            "hardening_checks": (*baseline.hardening_checks, warning),
            "warnings": (warning,),
        }
    )


def _budget_warning(message: str, evidence: tuple[str, ...]) -> PackageHardeningCheck:
    return PackageHardeningCheck(id="budget_warning", status="warning", message=message, evidence=evidence)


def test_prepared_warning_is_digest_bound_and_secret_free() -> None:
    package_receipt = _package_receipt()
    baseline = harden_skill_package(package_receipt)
    warning = _budget_warning("warning$sk-live-secret", ("evidence/safe.json", "token=ghp_synthetic-secret"))
    hardening = _with_hardening_warning(baseline, warning)
    result = _prepare(package_receipt, hardening=hardening)

    assert result.status == "prepared"
    assert result.warnings[0].warning_sha256 == canonical_json_sha256(warning.model_dump(mode="json"))
    assert result.warnings[0].evidence_refs == ("evidence/safe.json",)
    assert result.warnings[0].source_evidence_sha256 == (canonical_json_sha256("token=ghp_synthetic-secret"),)
    assert "warning$sk-live-secret" not in result.model_dump_json()
    assert "token=ghp_synthetic-secret" not in result.model_dump_json()


def test_preparation_module_has_no_host_or_network_dependencies() -> None:
    source = (Path(__file__).parents[1] / "src/skills_sdk/distribution/private_registry.py").read_text(encoding="utf-8")
    for forbidden in ("requests", "httpx", "socket", "subprocess", "os.environ", "write_text", "open("):
        assert forbidden not in source
