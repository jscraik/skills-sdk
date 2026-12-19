"""Exercise installed standalone normalization and its receipt contracts."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from installed_observed_calibration_smoke import _fixture_mapping, _fixture_present
from installed_plugin_normalization_limits import (
    verify_capture_limit,
    verify_normalization_alias,
    verify_normalization_file_capacity,
    verify_normalization_loop,
)
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.intake import normalize_standalone_skill_package, plugin_normalization
from skills_sdk.models import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI, PluginCapturedFile
from skills_sdk.models.plugin_normalization import PluginNormalizationMetadata, PluginNormalizationReceipt
from skills_sdk.validation import validate_plugin_package

type CapturedPlugin = tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]

SCHEMA = "plugin-normalization.v1"
SKILL = b"---\nname: fixture-skill\ndescription: Inspect synthetic examples.\n---\n\n# Fixture\n"

FIXTURE_CONTEXT = {
    "source_repository": "jscraik/skills-sdk",
    "source_revision": "1" * 40,
    "source_path": "fixture-skill",
    "source_kind": "local",
    "owner": {
        "owner": "sdk-tests",
        "maintainer": "sdk-tests",
        "ownership_state": "canonical",
        "rights": {"basis": "authored", "license": "Apache-2.0", "evidence_ref": "source/SKILL.md"},
    },
    "checks": {"identity": True, "provenance": True, "rights": True, "owner_unchanged": True},
}
NORMALIZATION_FLAGS = (
    "--plugin-name",
    "fixture-cli-plugin",
    "--plugin-version",
    "1.0.0",
    "--plugin-description",
    "Synthetic CLI plugin.",
    "--json",
    "--robot",
)


def _assert_schema_rejects(schema: str, payload: dict[str, object], message: str) -> None:
    """Assert the installed schema rejects the supplied normalization contract payload."""
    try:
        SchemaRegistry().validate(schema, payload)
    except ContractError:
        return
    raise AssertionError(message)


def _assert_model_rejects(
    model: type[PluginNormalizationMetadata] | type[PluginNormalizationReceipt],
    payload: dict[str, object],
    message: str,
) -> None:
    """Assert the installed model rejects the supplied normalization contract payload."""
    try:
        model.model_validate(payload)
    except ValidationError:
        return
    raise AssertionError(message)


def _reject_normalization_dependencies(payload: dict[str, object]) -> None:
    """Reject added dependencies through the installed schema and recover with the original receipt."""
    forged = json.loads(json.dumps(payload))
    forged["normalized_package"]["dependencies"] = ["unverified-dependency"]
    _assert_schema_rejects(SCHEMA, forged, "installed normalization schema accepted unverified dependencies")
    SchemaRegistry().validate(SCHEMA, payload)


def _reject_blocked_normalization_validation(payload: dict[str, object], foreign: dict[str, object]) -> None:
    """Accept matching blocked evidence and reject foreign proof through installed contracts."""
    blocked = json.loads(json.dumps(payload))
    blocked.update(status="blocked", normalized_package=None, blocker={"code": "fixture_blocked", "message": "Stop."})
    PluginNormalizationReceipt.model_validate(blocked)
    registry = SchemaRegistry()
    registry.validate(SCHEMA, blocked)
    forged = {**blocked, "plugin_validation": foreign}
    _assert_model_rejects(PluginNormalizationReceipt, forged, "blocked model accepted unrelated passing proof")
    _assert_schema_rejects(SCHEMA, forged, "blocked registry accepted unrelated passing proof")
    registry.validate(SCHEMA, blocked)


def _metadata(name: str) -> PluginNormalizationMetadata:
    """Return default metadata for a synthetic normalized plugin."""
    return PluginNormalizationMetadata(name=name, version="1.0.0", description="Synthetic plugin.")


def _verify_normalization_foreign_child(root: Path, source: Path, context: SkillPackageIntakeContext) -> None:
    """Retain an actual changed-child blocker and recover with the unchanged source."""
    validate = plugin_normalization.validate_plugin_package

    def validate_changed_child(
        candidate: Path, *, source_revision: str, policy: PluginValidationPolicy | None = None
    ) -> PluginPackageValidation:
        """Produce genuine installed validation for a deliberately changed child."""
        child = candidate / "skills" / source.name / "SKILL.md"
        child.write_bytes(child.read_bytes() + b"\nDifferent captured child.\n")
        return validate(candidate, source_revision=source_revision, policy=policy)

    receipt = _normalize_with_validation(root / "foreign-child-plugin", source, context, validate_changed_child)
    _assert_foreign_child_receipt(receipt)
    _check_foreign_child_recovery(root, source, context)


def _check_foreign_child_recovery(root: Path, source: Path, context: SkillPackageIntakeContext) -> None:
    """Check that the unchanged child still normalizes into a fresh candidate."""
    receipt = normalize_standalone_skill_package(
        source, root / "fixed-child-plugin", context, _metadata("fixture-plugin")
    )
    assert receipt.status == "prepared"


def _assert_foreign_child_receipt(receipt: PluginNormalizationReceipt) -> None:
    """Check the blocker keeps the candidate and discards unrelated passing validation."""
    assert receipt.status == "blocked" and receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "standalone_candidate_binding_mismatch"
    assert receipt.plugin_validation is None and receipt.normalized_package is None


def _normalize_with_validation(
    destination: Path,
    source: Path,
    context: SkillPackageIntakeContext,
    validation: Callable[..., PluginPackageValidation],
) -> PluginNormalizationReceipt:
    """Run genuine installed normalization with a supplied validation interception."""
    with patch.object(plugin_normalization, "validate_plugin_package", validation):
        return normalize_standalone_skill_package(source, destination, context, _metadata("fixture-plugin"))


def _verify_normalization_destination_drift(root: Path, source: Path, context: SkillPackageIntakeContext) -> None:
    """Reject post-validation drift and permit a fresh candidate with identical source bytes."""
    original = (source / "SKILL.md").read_bytes()
    _assert_destination_drift(_check_manifest_drift(root, source, context))
    _assert_destination_drift(_check_destination_replacement(root, source, context))
    recovered = normalize_standalone_skill_package(
        source, root / "recovered-plugin", context, _metadata("fixture-plugin")
    )
    assert recovered.status == "prepared"
    assert (source / "SKILL.md").read_bytes() == original


def _check_manifest_drift(root: Path, source: Path, context: SkillPackageIntakeContext) -> PluginNormalizationReceipt:
    """Return the receipt for a normalized manifest changed after validation."""
    validate = plugin_normalization.validate_plugin_package

    def validate_then_change(
        candidate: Path, *, source_revision: str, policy: PluginValidationPolicy | None = None
    ) -> PluginPackageValidation:
        """Change the manifest after obtaining genuine installed validation."""
        result = validate(candidate, source_revision=source_revision, policy=policy)
        manifest = candidate / "plugin.json"
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        return result

    return _normalize_with_validation(root / "drifted-plugin", source, context, validate_then_change)


def _destination_replacement(root: Path, destination: Path) -> Callable[[int], CapturedPlugin]:
    """Create a capture interceptor which replaces the destination with an identical copy."""
    capture = plugin_normalization._capture_plugin_descriptor

    def capture_then_replace(descriptor: int) -> CapturedPlugin:
        """Replace the captured destination while retaining identical copied bytes."""
        result = capture(descriptor)
        retained = root / "retained-original-plugin"
        destination.rename(retained)
        shutil.copytree(retained, destination)
        return result

    return capture_then_replace


def _check_destination_replacement(
    root: Path, source: Path, context: SkillPackageIntakeContext
) -> PluginNormalizationReceipt:
    """Return the receipt when the captured destination directory is replaced."""
    destination = root / "replaced-plugin"
    with patch.object(plugin_normalization, "_capture_plugin_descriptor", _destination_replacement(root, destination)):
        return normalize_standalone_skill_package(source, destination, context, _metadata("fixture-plugin"))


def _assert_destination_drift(receipt: PluginNormalizationReceipt) -> None:
    """Check a changed destination never returns a prepared package."""
    assert receipt.status == "blocked" and receipt.candidate_created
    assert receipt.blocker is not None and receipt.blocker.code == "normalized_candidate_changed"
    assert receipt.normalized_package is None


def _verify_normalization_metadata_budget(root: Path, source: Path, context: SkillPackageIntakeContext) -> None:
    """Check exact-byte metadata acceptance and oversized rejection via installed entrypoints."""
    values = {"name": "fixture-budget-plugin", "version": "1.0.0", "description": ""}
    overhead = len((json.dumps({"$schema": PLUGIN_SCHEMA_URI, **values}, indent=2) + "\n").encode())
    values["description"] = "d" * (1_048_576 - overhead)
    metadata = PluginNormalizationMetadata.model_validate(values)
    SchemaRegistry().validate("plugin-normalization-metadata.v1", values)
    invalid = {**values, "description": values["description"] + "d"}
    _check_oversized_metadata(root, source, context, metadata, invalid)
    accepted = normalize_standalone_skill_package(source, root / "exact-budget-plugin", context, metadata)
    assert accepted.status == "prepared"
    assert (root / "exact-budget-plugin" / "plugin.json").stat().st_size == 1_048_576
    SchemaRegistry().validate(SCHEMA, accepted.model_dump(mode="json"))


def _check_oversized_metadata(
    root: Path,
    source: Path,
    context: SkillPackageIntakeContext,
    metadata: PluginNormalizationMetadata,
    invalid: dict[str, str],
) -> None:
    """Reject a canonical manifest one byte over the limit before a destination exists."""
    _assert_model_rejects(PluginNormalizationMetadata, dict(invalid), "metadata model admitted an oversized manifest")
    schema = "plugin-normalization-metadata.v1"
    _assert_schema_rejects(schema, dict(invalid), "installed metadata registry admitted an oversized manifest")
    destination = root / "invalid-budget-plugin"
    rejected = normalize_standalone_skill_package(source, destination, context, metadata.model_copy(update=invalid))
    assert rejected.status == "blocked" and _fixture_present(rejected.blocker).code == "plugin_metadata_invalid"
    assert not rejected.candidate_created and not destination.exists()


def _verify_normalization_output_closure(root: Path, source: Path, context: SkillPackageIntakeContext) -> None:
    """Reject genuine but non-normalization plugin output and recover through the installed API."""
    metadata = _metadata("fixture-closure-plugin")
    destination = root / "closure-plugin"
    prepared = normalize_standalone_skill_package(source, destination, context, metadata)
    assert prepared.status == "prepared"
    payload = _extra_output_payload(context, destination, prepared)
    _assert_model_rejects(PluginNormalizationReceipt, payload, "normalization model accepted extra root files")
    _assert_schema_rejects(SCHEMA, payload, "installed normalization registry accepted extra root files")
    recovered = normalize_standalone_skill_package(source, root / "closure-recovered-plugin", context, metadata)
    assert recovered.status == "prepared"
    SchemaRegistry().validate(SCHEMA, recovered.model_dump(mode="json"))


def _extra_output_payload(
    context: SkillPackageIntakeContext, destination: Path, prepared: PluginNormalizationReceipt
) -> dict[str, object]:
    """Bind a genuine validation receipt for an extra root file into the prepared payload."""
    (destination / "extra.md").write_text("Not normalization output.\n", encoding="utf-8")
    assert prepared.plugin_validation is not None
    validation = validate_plugin_package(
        destination, source_revision=context.source_revision, policy=prepared.plugin_validation.policy
    )
    assert validation.status == "pass" and validation.candidate is not None
    payload = prepared.model_dump(mode="json")
    payload["plugin_validation"] = validation.model_dump(mode="json")
    payload["normalized_package"]["source"]["provenance"]["content_sha256"] = validation.candidate.content_sha256
    return payload


def verify_standalone_normalization(root: Path) -> None:
    """Prove installed public entrypoints create a separate, bound plugin candidate."""
    source = _create_source(root)
    context = SkillPackageIntakeContext.model_validate(FIXTURE_CONTEXT)
    foreign_validation = _exercise_api_receipts(root, source, context)
    command = _normalization_command(root, source, context)
    cli_receipt = _check_cli_receipt(command, root, source, foreign_validation)
    _verify_normalization_metadata_budget(root, source, context)
    _verify_normalization_output_closure(root, source, context)
    candidate = _fixture_mapping(_fixture_mapping(cli_receipt["source_intake"])["candidate"])
    verify_capture_limit(command, source, root, candidate)
    verify_normalization_loop(command, root)
    verify_normalization_file_capacity(command, root, source)
    verify_normalization_alias(command, root, source)
    assert (source / "SKILL.md").read_bytes() == SKILL


def _create_source(root: Path) -> Path:
    """Create the standalone fixture without a plugin wrapper."""
    source = root / "fixture-skill"
    source.mkdir()
    (source / "SKILL.md").write_bytes(SKILL)
    return source


def _exercise_api_receipts(root: Path, source: Path, context: SkillPackageIntakeContext) -> dict[str, object]:
    """Check a real API receipt, safety under candidate mutation, and foreign evidence rejection."""
    receipt = normalize_standalone_skill_package(source, root / "api-plugin", context, _metadata("fixture-plugin"))
    assert receipt.status == "prepared" and receipt.plugin_validation is not None
    assert receipt.plugin_validation.status == "pass" and receipt.release_ready is False
    assert receipt.plugin_validation.skills[0].validation.candidate == receipt.source_intake.candidate
    assert (source / "SKILL.md").read_bytes() == SKILL
    payload = receipt.model_dump(mode="json")
    SchemaRegistry().validate(SCHEMA, payload)
    _reject_normalization_dependencies(payload)
    _verify_normalization_destination_drift(root, source, context)
    _verify_normalization_foreign_child(root, source, context)
    foreign_validation = _foreign_revision_validation(root, source, context)
    _reject_blocked_normalization_validation(payload, foreign_validation)
    return foreign_validation


def _foreign_revision_validation(root: Path, source: Path, context: SkillPackageIntakeContext) -> dict[str, object]:
    """Obtain genuine passing validation for an unrelated source revision."""
    other = normalize_standalone_skill_package(
        source,
        root / "other-revision-plugin",
        context.model_copy(update={"source_revision": "2" * 40}),
        _metadata("fixture-other-plugin"),
    )
    assert other.status == "prepared" and other.plugin_validation is not None
    return other.plugin_validation.model_dump(mode="json")


def _normalization_command(root: Path, source: Path, context: SkillPackageIntakeContext) -> list[str]:
    """Write the controlled context and build the installed normalization command."""
    context_path = root / "normalization-context.json"
    context_path.write_text(context.model_dump_json(), encoding="utf-8")
    executable = str(Path(sys.executable).with_name("skills-sdk"))
    base = [executable, "normalize-plugin", str(source), str(root / "cli-plugin"), "--context", str(context_path)]
    return [*base, *NORMALIZATION_FLAGS]


def _check_cli_receipt(
    command: list[str], root: Path, source: Path, foreign_validation: dict[str, object]
) -> dict[str, object]:
    """Check the console receipt and reject forged dependency and foreign validation claims."""
    completed = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr + completed.stdout
    receipt = json.loads(completed.stdout)
    assert receipt["status"] == "prepared" and receipt["release_ready"] is False
    assert receipt["plugin_validation"]["skills"][0]["validation"]["candidate"] == receipt["source_intake"]["candidate"]
    assert (source / "SKILL.md").read_bytes() == SKILL
    _reject_normalization_dependencies(receipt)
    _reject_blocked_normalization_validation(receipt, foreign_validation)
    return receipt
