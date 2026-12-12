"""Metadata and receipt contracts for standalone plugin normalization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as SchemaValidationError
from pydantic import ValidationError
from test_plugin_normalization import FIXTURE_ROOT, _copy_source, _normalize

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import (
    PluginNormalizationMetadata,
    PluginNormalizationReceipt,
    PluginPackageValidation,
)
from skills_sdk.models.intake import SkillPackageIntakeReceipt
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI
from skills_sdk.validation import validate_plugin_package


def _structural_receipt_validator() -> Draft202012Validator:
    return Draft202012Validator(SchemaRegistry().load("plugin-normalization.v1"))


def _verified_receipt_payload(receipt: PluginNormalizationReceipt) -> dict[str, Any]:
    payload = receipt.model_dump(mode="json")
    PluginNormalizationReceipt.model_validate(payload)
    SchemaRegistry().validate("plugin-normalization.v1", payload)
    return payload


def _assert_invalid_receipt(forged: object, payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PluginNormalizationReceipt.model_validate(forged)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-normalization.v1", payload)


def _assert_invalid_flags(payload: dict[str, Any]) -> None:
    _assert_invalid_receipt(payload, payload)
    with pytest.raises(ValidationError):
        PluginNormalizationReceipt.model_validate_json(json.dumps(payload))
    with pytest.raises(SchemaValidationError):
        _structural_receipt_validator().validate(payload)


def _forge_intake_flag(
    intake: SkillPackageIntakeReceipt, payload: dict[str, Any], field: str, value: object
) -> SkillPackageIntakeReceipt:
    if field.startswith("validation."):
        payload["validation"]["mutation_performed"] = value
        validation = intake.validation.model_copy(update={"mutation_performed": value})
        return intake.model_copy(update={"validation": validation})
    payload[field] = value
    return intake.model_copy(update={field: value})


def _blocked_payload(receipt: PluginNormalizationReceipt, blocker: PackageReceiptBlocker) -> dict[str, Any]:
    payload = receipt.model_dump(mode="json")
    payload.update(status="blocked", normalized_package=None, blocker=blocker.model_dump(mode="json"))
    return payload


def _forge_receipt(
    original: PluginNormalizationReceipt, payload: dict[str, Any], representation: str, **updates: object
) -> PluginNormalizationReceipt | dict[str, Any]:
    if representation == "copy":
        return original.model_copy(update=updates)
    if representation == "construct":
        return type(original).model_construct(None, **{**original.__dict__, **updates})
    return payload


def _forge_dependency_payload(receipt: PluginNormalizationReceipt) -> dict[str, Any]:
    payload = receipt.model_dump(mode="json")
    validator = _structural_receipt_validator()
    validator.validate(payload)
    payload["normalized_package"]["dependencies"] = ["unverified-dependency"]
    with pytest.raises(SchemaValidationError):
        validator.validate(payload)
    return payload


def _normalize_distinct_sources(tmp_path: Path) -> tuple[PluginNormalizationReceipt, PluginNormalizationReceipt]:
    source = _copy_source(tmp_path)
    foreign = _copy_source(tmp_path / "other-source")
    entrypoint = foreign / "SKILL.md"
    entrypoint.write_bytes(entrypoint.read_bytes() + b"\nDifferent captured source.\n")
    return _normalize(source, tmp_path / "plugin"), _normalize(foreign, tmp_path / "other-plugin")


def _assert_foreign_validation_blocks(
    neighbor: PluginNormalizationReceipt,
    payload: dict[str, Any],
    validation: PluginPackageValidation,
    representation: str,
) -> None:
    forged_payload = {**payload, "plugin_validation": validation.model_dump(mode="json")}
    # JSON Schema checks structure; the model and registry enforce cross-candidate equality.
    _structural_receipt_validator().validate(forged_payload)
    forged = _forge_receipt(neighbor, forged_payload, representation, plugin_validation=validation)
    _assert_invalid_receipt(forged, forged_payload)


def _metadata_at_manifest_budget(character: str, field: str) -> dict[str, str]:
    values = {"name": "synthetic-plugin", "version": "v", "description": "d"}
    values[field] = ""
    overhead = len((json.dumps({"$schema": PLUGIN_SCHEMA_URI, **values}, ensure_ascii=False, indent=2) + "\n").encode())
    cost = len(json.dumps(character, ensure_ascii=False).encode()) - 2
    count, remainder = divmod(1_048_576 - overhead, cost)
    values[field] = character * count + "a" * remainder
    return values


def _assert_extra_metadata_byte_blocks(
    accepted: PluginNormalizationMetadata, values: dict[str, str], field: str, registry: SchemaRegistry
) -> None:
    invalid = {**values, field: values[field] + "a"}
    # Necessary per-field limits cannot express the aggregate UTF-8/escaping budget.
    Draft202012Validator(registry.load("plugin-normalization-metadata.v1")).validate(invalid)
    for payload in (invalid, accepted.model_copy(update={field: invalid[field]})):
        with pytest.raises(ValidationError):
            PluginNormalizationMetadata.model_validate(payload)
    with pytest.raises(ContractError):
        registry.validate("plugin-normalization-metadata.v1", invalid)


def _mutate_prepared_output(destination: Path, mutation: str) -> None:
    manifest_path = destination / "plugin.json"
    original = manifest_path.read_bytes()
    if mutation == "root-file":
        (destination / "extra.md").write_text("Not created by normalization.\n", encoding="utf-8")
        return
    if mutation == "mode":
        manifest_path.chmod(0o600)
        return
    manifest = json.loads(original)
    if mutation == "extra-field":
        manifest["homepage"] = "https://example.com"
    elif mutation == "settings":
        manifest["extensions"] = {"com.openai": {"display_name": "Other presentation"}}
    manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")


def _validate_mutated_output(destination: Path, prepared: PluginNormalizationReceipt) -> PluginPackageValidation:
    assert prepared.plugin_validation is not None
    policy = prepared.plugin_validation.policy
    validation = validate_plugin_package(destination, source_revision="1" * 40, policy=policy)
    assert validation.status == "pass" and validation.candidate is not None
    assert validation.skills[0].validation.candidate == prepared.source_intake.candidate
    return validation


def _assert_mutated_validation_blocks(
    prepared: PluginNormalizationReceipt, validation: PluginPackageValidation, representation: str
) -> None:
    payload, updates = _build_mutated_validation(prepared, validation)
    # Structural JSON Schema does not authenticate hashes or enforce output closure.
    _structural_receipt_validator().validate(payload)
    forged = _forge_receipt(prepared, payload, representation, **updates)
    _assert_invalid_receipt(forged, payload)

    # Retaining the same-source validation as blocked diagnostics remains supported.
    payload.update(status="blocked", normalized_package=None, blocker={"code": "fixture_blocked", "message": "Stop."})
    SchemaRegistry().validate("plugin-normalization.v1", payload)


def _build_mutated_validation(
    prepared: PluginNormalizationReceipt, validation: PluginPackageValidation
) -> tuple[dict[str, Any], dict[str, object]]:
    assert prepared.normalized_package is not None and validation.candidate is not None
    normalized = prepared.normalized_package.model_dump(mode="json")
    normalized["source"]["provenance"]["content_sha256"] = validation.candidate.content_sha256
    normalized_model = type(prepared.normalized_package).model_validate(normalized)
    payload = prepared.model_dump(mode="json")
    payload.update(plugin_validation=validation.model_dump(mode="json"), normalized_package=normalized)
    return payload, {"plugin_validation": validation, "normalized_package": normalized_model}


@pytest.mark.parametrize(
    "field", ["candidate_created", "source_mutated", "network_used", "execution_performed", "release_ready"]
)
@pytest.mark.parametrize("value", [0, 1, "false", "true", None])
def test_normalization_receipt_rejects_coercible_flags(tmp_path: Path, field: str, value: object) -> None:
    """Keep direct, JSON, typed, and registry consumers consistent about boolean evidence."""
    receipt = _normalize(FIXTURE_ROOT, tmp_path.resolve() / "plugin", rights=False)
    payload = _verified_receipt_payload(receipt)
    payload[field] = value

    _assert_invalid_flags(payload)
    with pytest.raises(ValidationError):
        PluginNormalizationReceipt.model_validate(receipt.model_copy(update={field: value}))


@pytest.mark.parametrize(
    "field", ["mutation_performed", "network_used", "execution_performed", "validation.mutation_performed"]
)
@pytest.mark.parametrize("value", [0, 1, "false", "true", None])
def test_normalization_receipt_rejects_coercible_nested_intake_flags(tmp_path: Path, field: str, value: object) -> None:
    """Reject malformed retained evidence without changing the frozen standalone contract."""
    receipt = _normalize(FIXTURE_ROOT, tmp_path.resolve() / "plugin", rights=False)
    payload = _verified_receipt_payload(receipt)
    intake = _forge_intake_flag(receipt.source_intake, payload["source_intake"], field, value)

    _assert_invalid_flags(payload)
    with pytest.raises(ValidationError):
        PluginNormalizationReceipt.model_validate(receipt.model_copy(update={"source_intake": intake}))
    with pytest.raises(ValidationError):
        PluginNormalizationReceipt.model_validate({**payload, "source_intake": intake})


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "bad/name", "version": "1.0.0", "description": "Fixture."},
        {"name": "bad_name", "version": "1.0.0", "description": "Fixture."},
        {"name": "bad..name", "version": "1.0.0", "description": "Fixture."},
        {"name": "name", "version": " ", "description": "Fixture."},
        {"name": "name", "version": "1.0.0", "description": " padded "},
        {"name": "n" * 65, "version": "1.0.0", "description": "Fixture."},
    ],
)
def test_normalization_metadata_rejects_noncanonical_values(payload: dict[str, str]) -> None:
    """Reject metadata outside the canonical manifest and identity constraints."""
    with pytest.raises(ValidationError):
        PluginNormalizationMetadata.model_validate(payload)


def test_normalization_metadata_uses_registered_schema() -> None:
    """Accept valid metadata through its registered public schema."""
    payload = PluginNormalizationMetadata(name="plugin", version="1.0.0", description="Fixture.").model_dump(
        mode="json"
    )

    SchemaRegistry().validate("plugin-normalization-metadata.v1", payload)


def test_normalization_metadata_schema_rejects_manifest_name_that_identity_cannot_accept() -> None:
    """Keep schema admission aligned with the service's manifest-name boundary."""
    payload = {
        "schema_version": "plugin-normalization-metadata/v1",
        "name": "bad_name",
        "version": "1.0.0",
        "description": "Fixture.",
    }

    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-normalization-metadata.v1", payload)


def test_normalization_receipt_rejects_forged_plugin_or_child_identity(tmp_path: Path) -> None:
    """Reject normalized-package identity that conflicts with retained validation."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    receipt = _normalize(source, tmp_path / "plugin")
    assert receipt.status == "prepared"
    payload = receipt.model_dump(mode="json")
    payload["normalized_package"]["identity"]["package_id"] = "different-plugin"

    with pytest.raises(ValidationError):
        type(receipt).model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-normalization.v1", payload)


def test_normalization_receipt_requires_normalized_lifecycle(tmp_path: Path) -> None:
    """Reject a prepared receipt claiming a lifecycle the operation did not produce."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    receipt = _normalize(source, tmp_path / "plugin")
    assert receipt.status == "prepared"
    payload = receipt.model_dump(mode="json")
    payload["normalized_package"]["lifecycle"] = "admitted"

    with pytest.raises(ValidationError):
        type(receipt).model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-normalization.v1", payload)


def test_normalization_receipt_requires_description_policy_and_metadata(tmp_path: Path) -> None:
    """Reject prepared proof that weakens the service's required-description policy."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    receipt = _normalize(source, tmp_path / "plugin")
    assert receipt.status == "prepared"
    payload = receipt.model_dump(mode="json")
    payload["plugin_validation"]["policy"]["require_description"] = False
    payload["plugin_validation"]["manifest"]["description"] = None

    with pytest.raises(ValidationError):
        type(receipt).model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-normalization.v1", payload)


def test_blocked_normalization_cannot_retain_validation_without_created_candidate(tmp_path: Path) -> None:
    """Require retained validation to acknowledge the destination it inspected."""
    tmp_path = tmp_path.resolve(strict=True)
    source = _copy_source(tmp_path)
    prepared = _normalize(source, tmp_path / "prepared")
    blocked = _normalize(source, tmp_path / "blocked", rights=False)
    assert prepared.status == "prepared" and blocked.blocker is not None
    payload = _blocked_payload(prepared, blocked.blocker)
    payload["candidate_created"] = False

    _assert_invalid_receipt(payload, payload)


@pytest.mark.parametrize("representation", ["raw", "copy", "construct"])
def test_normalization_receipt_rejects_forged_dependency_metadata(tmp_path: Path, representation: str) -> None:
    """The dependency-free normalization result cannot acquire unverified dependencies."""
    tmp_path = tmp_path.resolve(strict=True)
    receipt = _normalize(_copy_source(tmp_path), tmp_path / "plugin")
    assert receipt.status == "prepared"
    assert receipt.normalized_package is not None and receipt.normalized_package.dependencies == ()
    payload = _forge_dependency_payload(receipt)
    normalized = receipt.normalized_package.model_copy(update={"dependencies": ("unverified-dependency",)})
    forged = _forge_receipt(receipt, payload, representation, normalized_package=normalized)

    _assert_invalid_receipt(forged, payload)


@pytest.mark.parametrize("representation", ["raw", "copy", "construct"])
def test_blocked_normalization_rejects_passing_validation_for_another_source(
    tmp_path: Path, representation: str
) -> None:
    """Retained passing proof must bind the original source even when creation was blocked."""
    prepared, other = _normalize_distinct_sources(tmp_path.resolve(strict=True))
    assert prepared.status == other.status == "prepared" and other.plugin_validation is not None
    blocker = PackageReceiptBlocker(code="normalization_test_blocked", message="Fixture stop.")
    payload = _blocked_payload(prepared, blocker)
    neighbor = PluginNormalizationReceipt.model_validate(payload)
    SchemaRegistry().validate("plugin-normalization.v1", payload)

    _assert_foreign_validation_blocks(neighbor, payload, other.plugin_validation, representation)
    SchemaRegistry().validate("plugin-normalization.v1", payload)


@pytest.mark.parametrize("character", ["a", "é", "💡", '"', "\\", "\x00"])
@pytest.mark.parametrize("field", ["version", "description"])
def test_normalization_metadata_enforces_exact_serialized_byte_budget(character: str, field: str) -> None:
    """Accept exactly one MiB and reject the next encoded byte, including JSON escapes."""
    values = _metadata_at_manifest_budget(character, field)
    accepted = PluginNormalizationMetadata.model_validate(values)
    registry = SchemaRegistry()
    registry.validate("plugin-normalization-metadata.v1", accepted.model_dump(mode="json"))

    _assert_extra_metadata_byte_blocks(accepted, values, field, registry)
    registry.validate("plugin-normalization-metadata.v1", values)


def test_normalization_metadata_budget_combines_fields_and_rejects_invalid_unicode() -> None:
    """Reject combined oversized fields and unencodable input without coercion."""
    registry = SchemaRegistry()
    for values in (
        {"name": "synthetic-plugin", "version": "v" * 600_000, "description": "d" * 600_000},
        {"name": "synthetic-plugin", "version": "v", "description": "bad\ud800unicode"},
    ):
        with pytest.raises(ValidationError):
            PluginNormalizationMetadata.model_validate(values)
        with pytest.raises(ContractError):
            registry.validate("plugin-normalization-metadata.v1", values)
    registry.validate(
        "plugin-normalization-metadata.v1", {"name": "synthetic-plugin", "version": "v", "description": "d"}
    )


@pytest.mark.parametrize("mutation", ["root-file", "format", "mode", "extra-field", "settings"])
@pytest.mark.parametrize("representation", ["raw", "copy", "construct"])
def test_prepared_normalization_rejects_genuine_validation_outside_created_output(
    tmp_path: Path, mutation: str, representation: str
) -> None:
    """Genuine plugin validation is not proof of the exact output normalization creates."""
    tmp_path = tmp_path.resolve(strict=True)
    source, destination = _copy_source(tmp_path), tmp_path / "plugin"
    prepared = _normalize(source, destination)
    assert prepared.status == "prepared" and prepared.normalized_package is not None
    _mutate_prepared_output(destination, mutation)

    validation = _validate_mutated_output(destination, prepared)
    _assert_mutated_validation_blocks(prepared, validation, representation)
    recovered = _normalize(source, tmp_path / "corrected-plugin")
    assert recovered.status == "prepared"
    SchemaRegistry().validate("plugin-normalization.v1", recovered.model_dump(mode="json"))
