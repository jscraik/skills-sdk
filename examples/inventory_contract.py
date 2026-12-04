"""Runnable examples of candidate identity and SDK package receipts.

Running this module prints the synthetic identity. The other examples operate
on explicitly supplied inputs. The normalization example creates its candidate
inside a disposable temporary directory.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.distribution import prepare_private_registry_candidate
from skills_sdk.intake import normalize_standalone_skill_package
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.inventory import PackageInventoryRecord
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageHardeningReceipt, PackageReceiptV2
from skills_sdk.models.plugin_normalization import PluginNormalizationMetadata, PluginNormalizationReceipt
from skills_sdk.models.registry import RegistryIdentity, RegistryPreparationReceipt, RegistryPreparationRequest
from skills_sdk.models.risk import SkillPackageValidation
from skills_sdk.packaging import build_skill_package, harden_skill_package
from skills_sdk.validation import validate_skill_package

_EXAMPLE_REVISION = "0" * 40
_NORMALIZATION_FIXTURE = "tests/fixtures/synthetic-skill"
_SYNTHETIC_OWNER = {
    "owner": "sdk-tests",
    "maintainer": "sdk-tests",
    "ownership_state": "canonical",
    "rights": {
        "basis": "authored",
        "license": "Apache-2.0",
        "evidence_ref": f"{_NORMALIZATION_FIXTURE}/SKILL.md",
    },
}
_SYNTHETIC_CHECKS = {
    "identity": True,
    "provenance": True,
    "rights": True,
    "owner_unchanged": True,
}


def example_candidate() -> PackageCandidateIdentity:
    """Create an example candidate and check its bare wire identity."""
    candidate = PackageCandidateIdentity(
        package_id="example-skill",
        source_revision=_EXAMPLE_REVISION,
        content_sha256="0" * 64,
    )
    payload = candidate.model_dump(mode="json", exclude={"schema_version"})
    SchemaRegistry().validate("package-identity.v1", payload)
    return candidate


def read_inventory_record(path: Path) -> PackageInventoryRecord:
    """Check a v1 inventory record through both wire and model validation.

    Wire validation checks the fields. The typed model also checks source and
    admission invariants that live outside the inventory schema.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    SchemaRegistry().validate("package-inventory.v1", payload)
    return PackageInventoryRecord.model_validate(payload)


@dataclass(frozen=True, slots=True)
class LocalPackageEvidence:
    """Retain only the stages reached by the local example."""

    validation: SkillPackageValidation
    build: PackageReceiptV2 | None = None
    hardening: PackageHardeningReceipt | None = None


def inspect_local_package(package_root: Path, source_revision: str) -> LocalPackageEvidence:
    """Validate, build, and harden an existing local skill without writing it."""
    validation = validate_skill_package(package_root, source_revision=source_revision)
    if validation.status != "pass":
        return LocalPackageEvidence(validation)
    receipt = build_skill_package(package_root, source_revision=source_revision)
    if receipt.status != "built":
        return LocalPackageEvidence(validation, receipt)
    hardening = harden_skill_package(receipt)
    return LocalPackageEvidence(validation, receipt, hardening)


def prepare_registry_example(
    receipt: PackageReceiptV2, hardening: PackageHardeningReceipt
) -> RegistryPreparationReceipt:
    """Prepare a local private-registry receipt for a built and hardened package."""
    request = _registry_request(receipt)
    prepared = prepare_private_registry_candidate(receipt, hardening, request)
    assert prepared.mutation_performed is False
    assert prepared.publication_performed is False
    return prepared


def _registry_request(receipt: PackageReceiptV2) -> RegistryPreparationRequest:
    candidate, manifest = receipt.candidate, receipt.manifest
    if candidate is None or manifest is None:
        raise ValueError("the registry example requires a successful build")
    return RegistryPreparationRequest(
        registry=RegistryIdentity(registry_id="private-registry", namespace="example-team"),
        package_name=candidate.package_id,
        version=manifest.version,
        evidence=("evidence/private-registry-preparation.json",),
    )


def demonstrate_normalization() -> PluginNormalizationReceipt:
    """Create a synthetic plugin from the checkout fixture, then remove the temporary copy."""
    context = _synthetic_intake_context()
    with TemporaryDirectory(prefix="sdk-normalization-example-") as folder:
        destination = Path(folder).resolve() / "example-plugin"
        return normalize_standalone_skill_package(
            Path(context.source_path), destination, context, _normalization_metadata()
        )


def _synthetic_intake_context() -> SkillPackageIntakeContext:
    return SkillPackageIntakeContext.model_validate(
        {
            "source_repository": "jscraik/skills-sdk",
            "source_revision": _EXAMPLE_REVISION,
            "source_path": _NORMALIZATION_FIXTURE,
            "source_kind": "git",
            "owner": _SYNTHETIC_OWNER,
            "checks": _SYNTHETIC_CHECKS,
        }
    )


def _normalization_metadata() -> PluginNormalizationMetadata:
    return PluginNormalizationMetadata(
        name="example-plugin",
        version="1.0.0",
        description="A synthetic single-skill plugin.",
    )


def main() -> None:
    """Print the portable candidate identity as JSON."""
    print(example_candidate().model_dump_json(indent=2))


if __name__ == "__main__":
    main()
