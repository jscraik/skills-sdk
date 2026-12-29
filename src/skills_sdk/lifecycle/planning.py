"""Deterministic runtime-lock planning over immutable package evidence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.lifecycle import (
    InstallPlan,
    RuntimeFile,
    RuntimeLock,
    RuntimeLockEntry,
    RuntimeTarget,
    lifecycle_text_is_public_safe,
)
from skills_sdk.models.package import PackageCandidateIdentity, _require_exact_identifiers
from skills_sdk.models.packaging import PackageReceiptV2
from skills_sdk.models.registry import RegistryPreparationBlocker, RegistryPreparationReceipt


@dataclass(frozen=True)
class _PlanningInputs:
    package: PackageReceiptV2
    registry: RegistryPreparationReceipt
    lock: RuntimeLock
    target: RuntimeTarget
    evidence: tuple[str, ...]

    @classmethod
    def _from_receipts(
        cls,
        package: PackageReceiptV2,
        registry: RegistryPreparationReceipt,
        lock: RuntimeLock,
        target: RuntimeTarget,
        evidence: tuple[str, ...],
    ) -> _PlanningInputs:
        return cls(
            PackageReceiptV2._from_typed(package),
            RegistryPreparationReceipt.model_validate(registry.model_dump(mode="json")),
            RuntimeLock.model_validate(lock.model_dump(mode="json")),
            RuntimeTarget.model_validate(target.model_dump(mode="json")),
            evidence,
        )


def _lock_digest(lock: RuntimeLock) -> str:
    return canonical_json_sha256(lock.model_dump(mode="json"))


def _build_plan(fields: dict[str, Any]) -> InstallPlan:
    identity = {name: _identity_value(value) for name, value in fields.items()}
    return InstallPlan(plan_id=f"install-plan-{canonical_json_sha256(identity)[:24]}", **fields)


def _identity_value(value: object) -> object:
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else value


def _blocker(code: str, message: str) -> RegistryPreparationBlocker:
    return RegistryPreparationBlocker(code=code, message=message)


def _common_plan_fields(inputs: _PlanningInputs) -> dict[str, Any]:
    digest = _lock_digest(inputs.lock)
    return {
        "candidate": inputs.package.candidate,
        "package_receipt_id": inputs.package.receipt_id,
        "registry": inputs.registry.registry,
        "registry_preparation_receipt_id": inputs.registry.receipt_id,
        "registry_input_receipt_id": inputs.registry.input_receipt_id,
        "current_lock_sha256": digest,
        "rollback_lock_sha256": digest,
        "target": inputs.target,
        "evidence": inputs.evidence,
    }


def _blocked_plan(inputs: _PlanningInputs, blocker: RegistryPreparationBlocker) -> InstallPlan:
    package, registry = inputs.package, inputs.registry
    fields = _common_plan_fields(inputs)
    fields.update(
        package_name=package.candidate.package_id if package.candidate is not None else registry.package_name,
        version=package.manifest.version if package.manifest is not None else registry.version,
        package_digest=package.package_digest if package.status == "built" else None,
        status="blocked",
        blocker=blocker,
    )
    return _build_plan(fields)


def _identity_blocker(
    package: PackageReceiptV2, registry: RegistryPreparationReceipt
) -> RegistryPreparationBlocker | None:
    if registry.input_receipt_id != package.receipt_id:
        return _blocker(
            "installation_input_receipt_mismatch",
            "Registry preparation must identify the exact package receipt used for planning.",
        )
    if registry.status == "blocked":
        assert registry.blocker is not None
        return _portable_registry_blocker(registry.blocker)
    return _built_candidate_blocker(package, registry)


def _portable_registry_blocker(blocker: RegistryPreparationBlocker) -> RegistryPreparationBlocker:
    fields = (blocker.code, blocker.message, *blocker.evidence_refs)
    if not all(lifecycle_text_is_public_safe(field) for field in fields):
        return _blocker(
            "installation_registry_blocker_not_portable",
            "Registry preparation blocker cannot be projected into a portable install plan.",
        )
    return blocker


def _built_candidate_blocker(
    package: PackageReceiptV2, registry: RegistryPreparationReceipt
) -> RegistryPreparationBlocker | None:
    if not _built_identity_matches(package, registry):
        return _blocker(
            "installation_identity_mismatch",
            "Package and registry preparation must bind the same built candidate and digest.",
        )
    if package.manifest is None or package.manifest.version != registry.version:
        return _blocker(
            "installation_version_mismatch",
            "Package manifest and registry preparation must bind the same version.",
        )
    return None


def _built_identity_matches(package: PackageReceiptV2, registry: RegistryPreparationReceipt) -> bool:
    return (
        package.status == "built"
        and package.candidate == registry.candidate
        and package.package_digest == registry.package_digest
    )


def _require_plan_references(package: PackageReceiptV2, registry: RegistryPreparationReceipt) -> None:
    if not isinstance(package, PackageReceiptV2) or not isinstance(registry, RegistryPreparationReceipt):
        raise ValueError("planning requires typed package and registry receipts")
    _require_exact_identifiers(vars(package), ("receipt_id",))
    _require_exact_identifiers(vars(registry), ("receipt_id", "input_receipt_id"))


def plan_runtime_install(
    package_receipt: PackageReceiptV2,
    registry_receipt: RegistryPreparationReceipt,
    current_lock: RuntimeLock,
    target: RuntimeTarget,
    *,
    evidence: tuple[str, ...],
) -> InstallPlan:
    """Return an intended lock transition without inspecting or mutating a runtime."""
    _require_plan_references(package_receipt, registry_receipt)
    inputs = _PlanningInputs._from_receipts(package_receipt, registry_receipt, current_lock, target, evidence)
    blocker = _identity_blocker(inputs.package, inputs.registry)
    if blocker is not None:
        return _blocked_plan(inputs, blocker)
    return _planned_transition(inputs)


def _planned_transition(inputs: _PlanningInputs) -> InstallPlan:
    entry = _planned_entry(inputs)
    operation, proposed_lock = _transition(inputs.lock, entry)
    fields = _common_plan_fields(inputs)
    fields.update(
        package_name=inputs.registry.package_name,
        version=inputs.registry.version,
        package_digest=inputs.package.package_digest,
        status="planned",
        operation=operation,
        proposed_lock_sha256=_lock_digest(proposed_lock),
        proposed_entry=entry,
    )
    return _build_plan(fields)


def _planned_entry(inputs: _PlanningInputs) -> RuntimeLockEntry:
    package, registry = inputs.package, inputs.registry
    candidate, digest, files = _built_entry_content(package)
    return RuntimeLockEntry(
        package_name=registry.package_name,
        version=registry.version,
        candidate=candidate,
        package_digest=digest,
        registry=registry.registry,
        package_receipt_id=package.receipt_id,
        registry_preparation_receipt_id=registry.receipt_id,
        target=inputs.target,
        files=files,
    )


def _built_entry_content(package: PackageReceiptV2) -> tuple[PackageCandidateIdentity, str, tuple[RuntimeFile, ...]]:
    assert package.candidate is not None
    assert package.manifest is not None
    assert package.package_digest is not None
    files = tuple(RuntimeFile(path=item.path, sha256=item.sha256) for item in package.manifest.files)
    return package.candidate, package.package_digest, files


def _transition(
    lock: RuntimeLock, entry: RuntimeLockEntry
) -> tuple[Literal["install", "update", "no_change"], RuntimeLock]:
    key = _entry_key(entry)
    matching = tuple(item for item in lock.entries if _entry_key(item) == key)
    if not matching:
        return "install", RuntimeLock(entries=(*lock.entries, entry))
    proposed = _replace_entry(lock, key, entry)
    return ("no_change" if matching == (entry,) else "update"), proposed


def _replace_entry(lock: RuntimeLock, key: tuple[str, str, str], entry: RuntimeLockEntry) -> RuntimeLock:
    return RuntimeLock(entries=tuple(entry if _entry_key(item) == key else item for item in lock.entries))


def _entry_key(entry: RuntimeLockEntry) -> tuple[str, str, str]:
    return (entry.target.scope, entry.target.target_id, entry.package_name)


__all__ = ["plan_runtime_install"]
