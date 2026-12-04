"""Deterministic private-registry preparation over immutable receipts."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.models.packaging import (
    PackageHardeningReceipt,
    PackageReceiptBlocker,
    PackageReceiptV2,
)
from skills_sdk.models.registry import (
    REGISTRY_PACKAGE_NAME_MAX_LENGTH,
    REGISTRY_VERSION_PATTERN,
    RegistryPreparationBlocker,
    RegistryPreparationReceipt,
    RegistryPreparationRequest,
    RegistryPreparationWarning,
    registry_evidence_is_redaction_safe,
)


def _receipt_id(payload: object) -> str:
    return f"registry-preparation-{canonical_json_sha256(payload)[:24]}"


def _blocked_receipt(
    package_receipt: PackageReceiptV2,
    hardening_receipt: PackageHardeningReceipt,
    request: RegistryPreparationRequest,
    blocker: RegistryPreparationBlocker,
    blockers: tuple[RegistryPreparationBlocker, ...] | None = None,
    warnings: tuple[RegistryPreparationWarning, ...] = (),
) -> RegistryPreparationReceipt:
    retained = blockers or (blocker,)
    fields = _common_fields(package_receipt, request)
    fields.update(status="blocked", blocker=blocker, blockers=retained, warnings=warnings)
    identity = _common_identity(package_receipt, hardening_receipt, request, warnings)
    identity.update(blocker=_json(blocker), blockers=[_json(item) for item in retained])
    return RegistryPreparationReceipt(receipt_id=_receipt_id(identity), **fields)


def _common_fields(package: PackageReceiptV2, request: RegistryPreparationRequest) -> dict[str, Any]:
    return {
        "candidate": package.candidate,
        "registry": request.registry,
        "package_name": request.package_name,
        "version": request.version,
        "input_receipt_id": package.receipt_id,
        "evidence": request.evidence,
    }


def _common_identity(
    package: PackageReceiptV2,
    hardening: PackageHardeningReceipt,
    request: RegistryPreparationRequest,
    warnings: tuple[RegistryPreparationWarning, ...],
) -> dict[str, Any]:
    return {
        "candidate": _json(package.candidate) if package.candidate is not None else None,
        "request": _json(request),
        "input_receipt_id": package.receipt_id,
        "hardening_receipt_sha256": canonical_json_sha256(_json(hardening)),
        "warnings": [_json(warning) for warning in warnings],
    }


def _split_evidence(values: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    refs: dict[str, None] = {}
    digests: dict[str, None] = {}
    for value in values:
        if _evidence_is_public_path(value):
            refs[value] = None
        else:
            digests[canonical_json_sha256(value)] = None
    return tuple(refs), tuple(digests)


def _evidence_is_public_path(value: str) -> bool:
    if not registry_evidence_is_redaction_safe(value):
        return False
    try:
        require_portable_relative_path(value)
    except ContractError:
        return False
    return True


def _json(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _registry_blocker(blocker: PackageReceiptBlocker) -> RegistryPreparationBlocker:
    return _public_blocker(blocker.code, blocker.message, blocker.evidence_refs, _json(blocker))


def _hardening_blockers(hardening_receipt: PackageHardeningReceipt) -> tuple[RegistryPreparationBlocker, ...]:
    return tuple(
        _public_blocker(item.id, item.message, item.evidence, _json(item)) for item in hardening_receipt.blockers
    )


def _public_blocker(code: str, message: str, evidence: tuple[str, ...], source: object) -> RegistryPreparationBlocker:
    evidence_refs, source_evidence_sha256 = _split_evidence(evidence)
    public_text_safe = registry_evidence_is_redaction_safe(code) and registry_evidence_is_redaction_safe(message)
    if not public_text_safe:
        code = "source_blocker_redacted"
        message = "Source blocker metadata was redacted; use its digest for identity."
    return RegistryPreparationBlocker(
        code=code,
        message=message,
        evidence_refs=evidence_refs,
        source_evidence_sha256=source_evidence_sha256,
        source_blocker_sha256=canonical_json_sha256(source),
    )


def _registry_warnings(hardening_receipt: PackageHardeningReceipt) -> tuple[RegistryPreparationWarning, ...]:
    projected: list[RegistryPreparationWarning] = []
    for warning in hardening_receipt.warnings:
        evidence_refs, source_evidence_sha256 = _split_evidence(warning.evidence)
        projected.append(
            RegistryPreparationWarning(
                warning_sha256=canonical_json_sha256(warning.model_dump(mode="json")),
                evidence_refs=evidence_refs,
                source_evidence_sha256=source_evidence_sha256,
            )
        )
    return tuple(projected)


def _input_blockers(
    package: PackageReceiptV2, hardening: PackageHardeningReceipt, request: RegistryPreparationRequest
) -> tuple[RegistryPreparationBlocker, ...]:
    if package.status == "blocked":
        return (_package_blocker(package),)
    identity = _hardening_identity_blocker(package, hardening)
    if identity is not None:
        return (identity,)
    assert package.manifest is not None
    if request.version != package.manifest.version:
        return _version_blockers(hardening)
    if hardening.status == "blocked":
        return _hardening_blockers(hardening)
    return _registry_identity_blockers(package, request)


def _package_blocker(package: PackageReceiptV2) -> RegistryPreparationBlocker:
    if package.blocker is not None:
        return _registry_blocker(package.blocker)
    return _blocker("package_receipt_blocked", "Private-registry preparation requires a built package receipt.")


def _blocker(code: str, message: str) -> RegistryPreparationBlocker:
    return RegistryPreparationBlocker(code=code, message=message)


def _hardening_identity_blocker(
    package: PackageReceiptV2, hardening: PackageHardeningReceipt
) -> RegistryPreparationBlocker | None:
    if hardening.candidate != package.candidate or hardening.package_digest != package.package_digest:
        return _blocker(
            "hardening_identity_mismatch",
            "Package and hardening receipts must bind the same candidate and package digest.",
        )
    return None


def _version_blockers(hardening: PackageHardeningReceipt) -> tuple[RegistryPreparationBlocker, ...]:
    version = _blocker(
        "package_version_mismatch", "Registry version must match the immutable package manifest version."
    )
    retained = _hardening_blockers(hardening) if hardening.status == "blocked" else ()
    return (version, *retained)


def _registry_identity_blockers(
    package: PackageReceiptV2, request: RegistryPreparationRequest
) -> tuple[RegistryPreparationBlocker, ...]:
    assert package.candidate is not None
    if request.package_name != package.candidate.package_id:
        return (
            _blocker("package_name_mismatch", "Registry package name must match the immutable candidate package_id."),
        )
    if len(request.package_name) > REGISTRY_PACKAGE_NAME_MAX_LENGTH:
        return (
            _blocker("registry_package_name_unsupported", "Registry package name exceeds the supported length limit."),
        )
    if re.fullmatch(REGISTRY_VERSION_PATTERN, request.version) is None:
        return (_blocker("registry_version_unsupported", "Registry version must use canonical Semantic Versioning."),)
    return ()


def _prepared_receipt(
    package_receipt: PackageReceiptV2,
    hardening_receipt: PackageHardeningReceipt,
    request: RegistryPreparationRequest,
) -> RegistryPreparationReceipt:
    assert package_receipt.candidate is not None
    assert package_receipt.manifest is not None
    assert package_receipt.package_digest is not None
    warnings = _registry_warnings(hardening_receipt)
    identity = _common_identity(package_receipt, hardening_receipt, request, warnings)
    identity.update(
        package_digest=package_receipt.package_digest,
        manifest_digest=canonical_json_sha256(_json(package_receipt.manifest)),
    )
    return _build_prepared_receipt(package_receipt, request, warnings, identity)


def _build_prepared_receipt(
    package: PackageReceiptV2,
    request: RegistryPreparationRequest,
    warnings: tuple[RegistryPreparationWarning, ...],
    identity: dict[str, Any],
) -> RegistryPreparationReceipt:
    return RegistryPreparationReceipt(
        receipt_id=_receipt_id(identity),
        package_digest=identity["package_digest"],
        manifest_digest=identity["manifest_digest"],
        hardening_receipt_sha256=identity["hardening_receipt_sha256"],
        status="prepared",
        warnings=warnings,
        **_common_fields(package, request),
    )


def prepare_private_registry_candidate(
    package_receipt: PackageReceiptV2,
    hardening_receipt: PackageHardeningReceipt,
    request: RegistryPreparationRequest,
) -> RegistryPreparationReceipt:
    """Prepare a secret-free local registry receipt without network or filesystem mutation."""

    package_receipt = PackageReceiptV2.model_validate(package_receipt.model_dump(mode="json"))
    hardening_receipt = PackageHardeningReceipt.model_validate(hardening_receipt.model_dump(mode="json"))
    request = RegistryPreparationRequest.model_validate(request.model_dump(mode="json"))
    blockers = _input_blockers(package_receipt, hardening_receipt, request)
    if blockers:
        return _block_preparation(package_receipt, hardening_receipt, request, blockers)
    return _prepared_receipt(package_receipt, hardening_receipt, request)


def _block_preparation(
    package: PackageReceiptV2,
    hardening: PackageHardeningReceipt,
    request: RegistryPreparationRequest,
    blockers: tuple[RegistryPreparationBlocker, ...],
) -> RegistryPreparationReceipt:
    warnings = _registry_warnings(hardening) if package.status != "blocked" else ()
    if blockers[0].code == "hardening_identity_mismatch":
        warnings = ()
    return _blocked_receipt(package, hardening, request, blockers[0], blockers, warnings)


__all__ = ["prepare_private_registry_candidate"]
