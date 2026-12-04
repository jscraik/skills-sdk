"""Project portable rules for package intake, archive evidence, and local checks."""

from __future__ import annotations

from typing import Any

_INTAKE_DEFINITIONS = {
    "skill-package-intake.v1.schema.json": "NormalizedPackage",
    "skill-package-intake.v2.schema.json": "NormalizedPackageV2",
    "local-check.v3.schema.json": "NormalizedPackageV2",
    "plugin-quality.v2.schema.json": "NormalizedPackageV2",
    "skill-package-intake.v3.schema.json": "NormalizedPackageV3",
    "local-check.v4.schema.json": "NormalizedPackageV3",
    "plugin-quality.v3.schema.json": "NormalizedPackageV3",
}
_DISCRIMINATED_PACKAGES = frozenset({"normalized-package.v2.schema.json", "normalized-package.v3.schema.json"})
_PERSISTED_INPUTS = frozenset(
    {
        "archive-source-snapshot.v1.schema.json",
        "archive-source-provenance.v1.schema.json",
        "archive-package-source.v1.schema.json",
        "normalized-package.v3.schema.json",
        "skill-package-intake-context.v3.schema.json",
        "skill-package-intake.v3.schema.json",
        "local-check-request.v4.schema.json",
        "local-check.v4.schema.json",
        "plugin-quality-request.v3.schema.json",
        "plugin-quality.v3.schema.json",
        "saved-release-snapshot.v1.schema.json",
        "saved-release-provenance.v1.schema.json",
        "saved-release-package-source.v1.schema.json",
        "normalized-package.v2.schema.json",
        "skill-package-intake-context.v2.schema.json",
        "skill-package-intake.v2.schema.json",
        "local-check-request.v3.schema.json",
        "local-check.v3.schema.json",
        "plugin-quality-request.v2.schema.json",
        "plugin-quality.v2.schema.json",
    }
)


def append_intake_family_constraints(schema: dict[str, Any], filename: str) -> None:
    """Project intake metadata for the supported schema versions."""
    if filename in _INTAKE_DEFINITIONS:
        append_intake_constraints(schema, normalized_name=_INTAKE_DEFINITIONS[filename])
    elif filename in _DISCRIMINATED_PACKAGES:
        schema["allOf"] = _normalized_type_constraints(require_discriminator=True)
    if filename in _PERSISTED_INPUTS:
        _add_persisted_input_semantics(schema)


def _add_persisted_input_semantics(schema: dict[str, Any]) -> None:
    schema["x-skills-sdk-semantic-validation"] = {
        "entrypoint": "skills_sdk.core.schema_registry.SchemaRegistry.validate",
        "required_for": [
            "saved descriptor fingerprint, root, mode, revision and selected-child bindings",
            "ordered quality receipts and unchanged source captures",
            "admission decisions preserve supplied checks without authenticating provenance",
        ],
    }


def append_intake_constraints(schema: dict[str, Any], normalized_name: str = "NormalizedPackage") -> None:
    """Keep legacy package schemas frozen while describing intake proof limits."""
    definitions = schema["$defs"]
    definitions["IntakeDecision"]["allOf"] = [_admission_checks()]
    definitions[normalized_name]["allOf"] = _normalized_type_constraints(
        require_discriminator=normalized_name in {"NormalizedPackageV2", "NormalizedPackageV3"}
    )
    _add_intake_semantics(schema)


def _add_intake_semantics(schema: dict[str, Any]) -> None:
    schema["x-skills-sdk-semantic-validation"] = {
        "entrypoint": "skills_sdk.core.schema_registry.SchemaRegistry.validate",
        "required_for": [
            "candidate, source, context, decision and normalized package identities must agree",
            "candidate content digest must match the sorted validation files",
            "decision and blocker must match their persisted validation and admission evidence",
        ],
    }


def _admission_checks() -> dict[str, Any]:
    checks = {key: {"const": True} for key in ("identity", "provenance", "rights", "owner_unchanged")}
    return {
        "if": {"properties": {"decision": {"const": "admit"}}, "required": ["decision"]},
        "then": {"properties": {"checks": {"properties": checks}, "blocker_codes": {"maxItems": 0}}},
        "else": {"properties": {"blocker_codes": {"minItems": 1}}, "required": ["blocker_codes"]},
    }


def _normalized_type_constraints(*, require_discriminator: bool = False) -> list[dict[str, Any]]:
    """Express the local package and identity type agreement for either shape."""
    return [_normalized_type_rule(package_type, require_discriminator) for package_type in ("skill", "plugin")]


def _normalized_type_rule(package_type: str, require_discriminator: bool) -> dict[str, Any]:
    identity: dict[str, Any] = {"properties": {"package_type": {"const": package_type}}}
    if require_discriminator:
        identity["required"] = ["package_type"]
    return {
        "if": {"properties": {"package_type": {"const": package_type}}, "required": ["package_type"]},
        "then": {"properties": {"identity": identity}},
    }


def append_package_archive_constraints(schema: dict[str, Any]) -> None:
    """Add archive-verification state constraints to the generated receipt schema."""
    schema["properties"]["verified_files"]["uniqueItems"] = True
    schema["allOf"] = [_archive_pass_rule(), _archive_blocked_rule()]
    schema["$comment"] = (
        "Validate digest, candidate, manifest, and verified-file equality with "
        "skills_sdk.core.schema_registry.SchemaRegistry.validate."
    )


def _archive_pass_rule() -> dict[str, Any]:
    properties = {
        "archive_sha256": {"type": "string"},
        "candidate": {"$ref": "#/$defs/PackageCandidateIdentity"},
        "package_digest": {"type": "string"},
        "manifest": {"$ref": "#/$defs/PackageManifest"},
        "verified_files": {"minItems": 1},
        "blocker": {"type": "null"},
    }
    required = ["archive_sha256", "candidate", "package_digest", "manifest", "verified_files"]
    return _archive_status_rule("pass", required, properties)


def _archive_blocked_rule() -> dict[str, Any]:
    properties = {
        "archive_sha256": {"type": "null"},
        "candidate": {"type": "null"},
        "package_digest": {"type": "null"},
        "manifest": {"type": "null"},
        "verified_files": {"maxItems": 0},
        "blocker": {"$ref": "#/$defs/PackageReceiptBlocker"},
    }
    return _archive_status_rule("blocked", ["blocker"], properties)


def _archive_status_rule(status: str, required: list[str], properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "if": {"properties": {"status": {"const": status}}, "required": ["status"]},
        "then": {"required": required, "properties": properties},
    }


_LOCAL_STAGES = (
    ("intake", "SkillPackageIntakeReceipt"),
    ("validate", "SkillPackageValidation"),
    ("scenario-quality", "ScenarioQualityReceiptV2"),
    ("scorer-quality", "ScorerQualityReceipt"),
    ("scorer-calibration", "ScorerCalibrationReceipt"),
)
_LOCAL_REQUIRED = (
    "schema_version",
    "workflow",
    "status",
    "candidate",
    "blocked_stage",
    "stages",
    "blocker",
    "promotion_authorized",
    "mutation_performed",
    "network_used",
    "execution_performed",
)


def append_local_check_constraints(schema: dict[str, Any]) -> None:
    """Add local workflow stages, status, and first-blocker shape requirements."""
    schema["required"] = list(_LOCAL_REQUIRED)
    schema["allOf"] = [*_local_check_state_rules(), *_local_check_blocked_stages()]
    _annotate_local_check_semantics(schema)


def _local_check_state_rules() -> list[dict[str, Any]]:
    return [
        {"properties": {"stages": _local_check_prefix()}},
        _local_state_rule("status", "local_checks_passed", _local_check_pass_properties()),
        _local_check_context_rule(),
        _local_state_rule("blocked_stage", "candidate_changed", _local_blocked_properties({"minItems": 2})),
        _local_state_rule("status", "blocked", {"blocked_stage": {"type": "string"}}),
    ]


def _local_state_rule(field: str, value: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "if": {"properties": {field: {"const": value}}, "required": [field]},
        "then": {"properties": properties},
    }


def _local_check_prefix() -> dict[str, Any]:
    return {
        "items": False,
        "maxItems": len(_LOCAL_STAGES),
        "prefixItems": [_local_stage(name, receipt) for name, receipt in _LOCAL_STAGES],
    }


def _local_check_pass_properties() -> dict[str, Any]:
    stage_count = len(_LOCAL_STAGES)
    return {
        "candidate": {"$ref": "#/$defs/PackageCandidateIdentity"},
        "blocked_stage": {"type": "null"},
        "blocker": {"type": "null"},
        "stages": {
            "minItems": stage_count,
            "maxItems": stage_count,
            "prefixItems": _successful_local_stages(_LOCAL_STAGES),
        },
    }


def _successful_local_stages(stages: tuple[tuple[str, str], ...]) -> list[dict[str, Any]]:
    return [
        _local_stage(name, receipt, status="normalized" if name == "intake" else "pass") for name, receipt in stages
    ]


def _local_check_context_rule() -> dict[str, Any]:
    properties = _local_blocked_properties({"maxItems": 0})
    properties["candidate"] = {"type": "null"}
    properties["blocker"] = {
        "allOf": [
            {"$ref": "#/$defs/PackageReceiptBlocker"},
            {"properties": {"code": {"const": "unsupported_context_read"}}},
        ]
    }
    rule = _local_state_rule("blocked_stage", "context", properties)
    rule["else"] = {"properties": {"stages": {"minItems": 1}, "blocker": {"type": "null"}}}
    return rule


def _local_blocked_properties(stages: dict[str, Any]) -> dict[str, Any]:
    return {"status": {"const": "blocked"}, "stages": stages}


def _local_check_blocked_stages() -> list[dict[str, Any]]:
    return [_local_blocked_stage(index, name, receipt) for index, (name, receipt) in enumerate(_LOCAL_STAGES, 1)]


def _local_blocked_stage(index: int, name: str, receipt: str) -> dict[str, Any]:
    prior = _successful_local_stages(_LOCAL_STAGES[: index - 1])
    current = _local_stage(name, receipt, status="blocked" if index > 1 else None)
    stages = {"minItems": index, "maxItems": index, "prefixItems": [*prior, current]}
    return _local_state_rule("blocked_stage", name, _local_blocked_properties(stages))


def _local_stage(name: str, receipt_type: str, *, status: str | None = None) -> dict[str, Any]:
    receipt: dict[str, Any] = {"$ref": f"#/$defs/{receipt_type}"}
    if status is not None:
        receipt = {"allOf": [receipt, {"properties": {"status": {"const": status}}, "required": ["status"]}]}
    return {
        "allOf": [
            {"$ref": "#/$defs/LocalCheckStage"},
            {"properties": {"name": {"const": name}, "receipt": receipt}, "required": ["name", "receipt"]},
        ]
    }


def _annotate_local_check_semantics(schema: dict[str, Any]) -> None:
    schema["$comment"] = (
        "Use SchemaRegistry.validate for candidate equality, intake admission, first-blocker semantics, "
        "and nested receipt invariants; JSON Schema cannot compare arbitrary stage fields."
    )
    schema["x-skills-sdk-semantic-validator"] = {
        "entrypoint": "skills_sdk.core.schema_registry.SchemaRegistry.validate",
        "required_for": [
            "stage candidates must match the intake candidate",
            "intake admission and first-blocker ordering must hold",
            "nested receipt models must satisfy their semantic invariants",
        ],
    }


def append_inventory_constraints(schema: dict[str, Any], filename: str) -> None:
    """Require a typed blocker for a v2 inventory decision needing review."""
    target = schema if filename == "package-inventory.v2.schema.json" else schema["$defs"]["PackageInventoryRecordV2"]
    target.setdefault("allOf", []).append(_inventory_review_rule())


def _inventory_review_rule() -> dict[str, Any]:
    return {
        "if": {"properties": {"value_decision": {"const": "needs_review"}}, "required": ["value_decision"]},
        "then": {
            "properties": {
                "blocker_codes": {"contains": {"const": "value_review_required"}},
                "intended_disposition": {"const": "needs_owner_decision"},
            },
            "required": ["blocker_codes", "intended_disposition"],
        },
    }


def append_package_receipt_constraints(schema: dict[str, Any]) -> None:
    """Require the built or blocked evidence fields for either package receipt version."""
    schema["allOf"] = [_built_package_rule(), _blocked_package_rule()]


def _built_package_rule() -> dict[str, Any]:
    properties = {
        "candidate": {"not": {"type": "null"}},
        "blocker": {"type": "null"},
        "package_digest": {"not": {"type": "null"}},
        "manifest": {"not": {"type": "null"}},
        "included_files": {"minItems": 1},
    }
    return {
        "if": {"properties": {"status": {"const": "built"}}},
        "then": {"required": ["candidate", "package_digest", "manifest", "included_files"], "properties": properties},
    }


def _blocked_package_rule() -> dict[str, Any]:
    properties = {"blocker": {"$ref": "#/$defs/PackageReceiptBlocker"}, "package_digest": {"type": "null"}}
    return {
        "if": {"properties": {"status": {"const": "blocked"}}},
        "then": {"required": ["blocker"], "properties": properties},
    }


__all__ = [
    "append_intake_constraints",
    "append_intake_family_constraints",
    "append_inventory_constraints",
    "append_local_check_constraints",
    "append_package_archive_constraints",
    "append_package_receipt_constraints",
]
