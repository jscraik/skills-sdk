#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import package_safety_schema
from scripts.evaluation_receipt_schema import (
    append_evaluation_constraints,
    append_evaluation_receipt_constraints,
    append_evaluation_result_constraints,
)
from scripts.intake_schema import (
    append_intake_family_constraints,
    append_inventory_constraints,
    append_package_receipt_constraints,
)
from scripts.local_check_schema import append_local_check_constraints
from scripts.package_archive_schema import append_package_archive_constraints
from scripts.pre_execution_safety_schema import append_pre_execution_safety_constraints
from scripts.provider_execution_schema import append_provider_execution_constraints
from scripts.registry_public_text_schema import append_registry_identity_constraints
from scripts.runtime_lifecycle_schema import append_runtime_lifecycle_constraints
from scripts.scenario_quality_schema import append_scenario_quality_constraints
from scripts.schema_model_groups import (
    EVALUATION_SCHEMA_MODELS,
    INTAKE_SCHEMA_MODELS,
    PACKAGING_SCHEMA_MODELS,
    PROVIDER_CALL_SCHEMA_MODELS,
    PROVIDER_EXECUTION_SCHEMA_MODELS,
    RUNTIME_LIFECYCLE_SCHEMA_MODELS,
)
from scripts.scorer_receipt_schema import append_scorer_receipt_constraints
from scripts.screening_schema import (
    PORTABLE_PATH_PATTERN,
    append_portable_path_constraints,
    append_risk_constraints,
    append_security_constraints,
    append_skill_validation_constraints,
)
from scripts.selected_case_schema import append_selected_case_constraints
from skills_sdk.models.assessment import SkillPackageAssessment
from skills_sdk.models.inventory import (
    PackageInventory,
    PackageInventoryRecord,
    PackageInventoryRecordV2,
    PackageInventoryV2,
)
from skills_sdk.models.package import (
    IntakeDecision,
    NormalizedPackage,
    PackageCandidateIdentity,
    PackageOwner,
    PackageSource,
    PluginIdentity,
    SkillIdentity,
)
from skills_sdk.models.provider import ProviderIdentity, ProviderIdentityV2
from skills_sdk.models.registry import (
    RegistryIdentity,
    RegistryPreparationReceipt,
    RegistryPreparationRequest,
)
from skills_sdk.models.risk import RiskClassification, SecurityScreeningResult
from skills_sdk.models.safety import PackageSafetyEvidenceReceipt
from skills_sdk.models.validation import SkillPackageValidation

_FROZEN_EVALUATION_V1_SCHEMAS = frozenset(
    {"scenario-observation.v1.schema.json", "scenario-case-result.v1.schema.json", "evaluation-receipt.v1.schema.json"}
)
_LEGACY_PORTABLE_PATH_PATTERN = (
    r"^(?=.*\S)(?!.*[\r\n])(?!/)(?!.*\\)(?!.*(?:^|/)\.\.?(?:/|$))(?![^/]*:)"
    r"(?!.*//)(?!.*(?:^|/)\./)(?!.*\/$)[\s\S]+$"
)
_PROVIDER_IDENTITY_FIELDS = ("provider_id", "model_id", "version_or_digest", "adapter_id", "adapter_version_or_digest")
_V1_CREDENTIAL_COMPONENT_SCHEMA_PATTERN = (
    r"(^|[._:+-])(?:[aA][kK][iI][aA]|[bB][eE][aA][rR][eE][rR]|[gG][hH][pP]_|"
    r"[gG][iI][tT][hH][uU][bB]_[pP][aA][tT]_|[sS][kK]-|[xX][oO][xX][bB]-|[xX][oO][xX][pP]-)"
)
_V2_CREDENTIAL_COMPONENT_SCHEMA_PATTERN = (
    r"(^|[._:+/-])(?:[aA][iI][zZ][aA]|[aA][kK][iI][aA]|[bB][eE][aA][rR][eE][rR]|[gG][hH][pP]_|"
    r"[gG][iI][tT][hH][uU][bB]_[pP][aA][tT]_|[hH][fF]_|[sS][kK]-|[xX][oO][xX][bB]-|[xX][oO][xX][pP]-)"
)


def _append_provider_identity_constraints(schema: Any) -> None:
    """Project the public-safe text contract into standalone and nested identities."""
    if isinstance(schema, dict):
        _protect_provider_identity(schema)
    for value in _children(schema):
        _append_provider_identity_constraints(value)


def _children(schema: object) -> Iterable[object]:
    if isinstance(schema, dict):
        return schema.values()
    if isinstance(schema, list):
        return schema
    return ()


def _protect_provider_identity(schema: dict[str, Any]) -> None:
    title = schema.get("title")
    if title == "ProviderIdentity":
        _set_identity_pattern(schema.get("properties", {}), _V1_CREDENTIAL_COMPONENT_SCHEMA_PATTERN)
    elif title == "ProviderIdentityV2":
        properties = schema.get("properties", {})
        _set_identity_pattern(properties, _V2_CREDENTIAL_COMPONENT_SCHEMA_PATTERN)
        properties["model_id"].setdefault("allOf", []).append({"not": {"pattern": r"^[A-Za-z][A-Za-z0-9+.-]*:"}})


def _set_identity_pattern(properties: dict[str, Any], pattern: str) -> None:
    for field in _PROVIDER_IDENTITY_FIELDS:
        properties[field]["not"] = {"pattern": pattern}


_Projection = Callable[[dict[str, Any]], None]
_NamedProjection = Callable[[dict[str, Any], str], None]
_PROJECTIONS: dict[str, _Projection] = {
    "package-receipt.v1.schema.json": append_package_receipt_constraints,
    "package-receipt.v2.schema.json": append_package_receipt_constraints,
    "skill-package-validation.v1.schema.json": append_skill_validation_constraints,
    "risk-classification.v1.schema.json": append_risk_constraints,
    "security-screening.v1.schema.json": partial(
        append_security_constraints, portable_path_pattern=PORTABLE_PATH_PATTERN
    ),
    "pre-execution-safety-evidence.v1.schema.json": append_pre_execution_safety_constraints,
    "scenario-quality.v1.schema.json": append_scenario_quality_constraints,
    "scenario-quality.v2.schema.json": partial(append_scenario_quality_constraints, active_v2=True),
    "local-check.v1.schema.json": append_local_check_constraints,
    "package-archive-verification.v1.schema.json": append_package_archive_constraints,
    "registry-preparation.v1.schema.json": package_safety_schema.append_registry_preparation_constraints,
}
_NAMED_PROJECTIONS: tuple[tuple[_NamedProjection, tuple[str, ...]], ...] = (
    (append_evaluation_constraints, ("scenario-set.v1", "scenario-set.v2", "scorer-profile.v1")),
    (
        append_evaluation_result_constraints,
        (
            "scenario-observation.v1",
            "scenario-observation.v2",
            "scenario-case-result.v1",
            "scenario-case-result.v2",
        ),
    ),
    (append_evaluation_receipt_constraints, ("evaluation-receipt.v1", "evaluation-receipt.v2")),
    (append_scorer_receipt_constraints, ("scorer-quality.v1", "scorer-calibration.v1")),
    (append_inventory_constraints, ("package-inventory.v2", "package-inventory-set.v2")),
    (append_provider_execution_constraints, ("provider-execution-request.v1", "provider-execution-result.v1")),
    (
        append_runtime_lifecycle_constraints,
        (
            "runtime-lock.v1",
            "install-plan.v1",
            "installation-result.v1",
            "rollback-journal.v1",
            "rollback-outcome.v1",
            "discovery-observation.v1",
            "activation-observation.v1",
            "runtime-outcome.v1",
        ),
    ),
)


def _append_filename_policy(schema: dict[str, Any], filename: str) -> None:
    projection = _PROJECTIONS.get(filename)
    if projection is not None:
        projection(schema)
        return
    _append_named_projection(schema, filename)


def _append_named_projection(schema: dict[str, Any], filename: str) -> None:
    basename, suffix, extension = filename.partition(".schema.json")
    if not suffix or extension:
        return
    for apply, names in _NAMED_PROJECTIONS:
        if basename in names:
            apply(schema, filename)
            return


def _render_schema(model: type[package_safety_schema.SchemaModel], filename: str) -> str:
    """Render one model as a normalized, policy-augmented JSON Schema."""
    schema = model.model_json_schema()
    _append_shared_policy(schema, filename)
    _append_filename_policy(schema, filename)
    append_intake_family_constraints(schema, filename)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"https://schemas.skills-sdk.dev/{filename}"
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def _append_shared_policy(schema: dict[str, Any], filename: str) -> None:
    path_pattern = _LEGACY_PORTABLE_PATH_PATTERN if filename in _FROZEN_EVALUATION_V1_SCHEMAS else PORTABLE_PATH_PATTERN
    append_portable_path_constraints(schema, path_pattern)
    _append_provider_identity_constraints(schema)
    append_selected_case_constraints(schema, filename)
    append_registry_identity_constraints(schema, filename)
    package_safety_schema.append_package_safety_schema_constraints(schema, filename)


_SCHEMA_MODELS: tuple[tuple[type[package_safety_schema.SchemaModel], str], ...] = (
    (PackageInventoryRecord, "package-inventory.v1.schema.json"),
    (PackageInventory, "package-inventory-set.v1.schema.json"),
    (PackageInventoryRecordV2, "package-inventory.v2.schema.json"),
    (PackageInventoryV2, "package-inventory-set.v2.schema.json"),
    (PackageCandidateIdentity, "package-candidate.v1.schema.json"),
    (SkillIdentity, "skill-identity.v1.schema.json"),
    (PluginIdentity, "plugin-identity.v1.schema.json"),
    (PackageSource, "package-source.v1.schema.json"),
    (PackageOwner, "package-owner.v1.schema.json"),
    (IntakeDecision, "intake-decision.v1.schema.json"),
    (NormalizedPackage, "normalized-package.v1.schema.json"),
    *PACKAGING_SCHEMA_MODELS,
    (ProviderIdentity, "provider-identity.v1.schema.json"),
    (ProviderIdentityV2, "provider-identity.v2.schema.json"),
    (RegistryIdentity, "registry-identity.v1.schema.json"),
    (RegistryPreparationReceipt, "registry-preparation.v1.schema.json"),
    (RegistryPreparationRequest, "registry-preparation-request.v1.schema.json"),
    (PackageSafetyEvidenceReceipt, "package-safety-evidence.v1.schema.json"),
    (RiskClassification, "risk-classification.v1.schema.json"),
    (SecurityScreeningResult, "security-screening.v1.schema.json"),
    *EVALUATION_SCHEMA_MODELS,
    *INTAKE_SCHEMA_MODELS,
    *PROVIDER_EXECUTION_SCHEMA_MODELS,
    *PROVIDER_CALL_SCHEMA_MODELS,
    *RUNTIME_LIFECYCLE_SCHEMA_MODELS,
    (SkillPackageAssessment, "skill-package-assessment.v1.schema.json"),
    (SkillPackageValidation, "skill-package-validation.v1.schema.json"),
)


def main() -> int:
    """Generate packaged schemas or report drift in check mode."""
    parser = argparse.ArgumentParser(description="Generate or check packaged JSON Schemas.")
    parser.add_argument("--check", action="store_true", help="fail when a committed schema differs from the models")
    args = parser.parse_args()
    schema_root = Path(__file__).resolve().parents[1] / "src/skills_sdk/schemas"
    drift = _process_schemas(schema_root, check=args.check)
    if drift:
        raise SystemExit(f"schema drift detected: {', '.join(drift)}")
    return 0


def _process_schemas(root: Path, *, check: bool) -> list[str]:
    drift = []
    for model, filename in _SCHEMA_MODELS:
        rendered = _render_schema(model, filename)
        if not _process_schema(root / filename, rendered, check=check):
            drift.append(filename)
    return drift


def _process_schema(target: Path, rendered: str, *, check: bool) -> bool:
    if check:
        return target.is_file() and target.read_text(encoding="utf-8") == rendered
    target.write_text(rendered, encoding="utf-8")
    return True


if __name__ == "__main__":
    raise SystemExit(main())
