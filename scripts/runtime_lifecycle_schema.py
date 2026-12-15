"""JSON Schema projections for portable runtime-lock planning contracts."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from scripts.package_safety_schema import MACHINE_PATH_SCHEMA_PATTERN, PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN


def _safe_text_constraints() -> tuple[dict[str, Any], ...]:
    return (
        {"not": {"pattern": PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN}},
        {"not": {"pattern": MACHINE_PATH_SCHEMA_PATTERN}},
    )


def _extend_text_constraints(property_schema: dict[str, Any]) -> None:
    for branch in property_schema.get("anyOf", []):
        if branch.get("type") == "string":
            branch.setdefault("allOf", []).extend(_safe_text_constraints())
            return
    property_schema.setdefault("allOf", []).extend(_safe_text_constraints())


_LOCK_ID_FIELDS = ("package_receipt_id", "registry_preparation_receipt_id")
_PACKAGE_FIELDS = ("package_name", "version")
_REQUIRED_TEXT_FIELDS = {
    "RuntimeFile": ("path",),
    "RuntimeTarget": ("target_id",),
    "RuntimeLockEntry": (*_PACKAGE_FIELDS, *_LOCK_ID_FIELDS),
    "RegistryPreparationBlocker": ("code", "message"),
    "RuntimeAdapterIdentity": ("adapter_id", "adapter_version"),
    "RuntimeEvidenceBlocker": ("code", "message"),
    "RollbackJournalEntry": ("path",),
}
_REQUIRED_REF_FIELDS = frozenset(
    {
        "RegistryPreparationBlocker",
        "RuntimeEvidenceBlocker",
        "MutationRaceEvidence",
        "RollbackJournalEntry",
    }
)
_RUNTIME_EVIDENCE_TITLES = frozenset(
    {
        "InstallationResult",
        "RollbackJournal",
        "RollbackOutcome",
        "DiscoveryObservation",
        "ActivationObservation",
        "RuntimeOutcomeReceipt",
    }
)
_EVIDENCE_ID_FIELDS = (
    "receipt_id",
    "journal_id",
    "installation_result_id",
    "method_id",
    "discovery_receipt_id",
    "mechanism_id",
    "deactivation_id",
    "activation_receipt_id",
    "invocation_id",
    "provider_result_id",
    "evaluation_receipt_id",
)
_VALIDATOR = "skills_sdk.core.schema_registry.SchemaRegistry.validate"
_BLOCKER = "#/$defs/RuntimeEvidenceBlocker"
_RUNTIME_LOCK_SCHEMA = "runtime-lock.v1.schema.json"
_INSTALL_PLAN_SCHEMA = "install-plan.v1.schema.json"


def _append_public_text_constraints(schema: Any) -> None:
    if isinstance(schema, dict):
        _protect_runtime_fields(schema.get("title", ""), schema.get("properties", {}))
        children: Iterable[Any] = schema.values()
    elif isinstance(schema, list):
        children = schema
    else:
        return
    for value in children:
        _append_public_text_constraints(value)


def _protect_runtime_fields(title: str, properties: dict[str, Any]) -> None:
    for field in _REQUIRED_TEXT_FIELDS.get(title, ()):
        _protect_required_text(properties[field])
    if title in _REQUIRED_REF_FIELDS:
        _protect_required_text(properties["evidence_refs"]["items"])
    if title == "InstallPlan":
        _protect_plan_fields(properties)
    elif title in _RUNTIME_EVIDENCE_TITLES:
        _protect_evidence_fields(properties)


def _protect_required_text(field_schema: dict[str, Any]) -> None:
    field_schema.setdefault("allOf", []).extend(_safe_text_constraints())


def _protect_plan_fields(properties: dict[str, Any]) -> None:
    _protect_optional_fields(properties, (*_PACKAGE_FIELDS, *_LOCK_ID_FIELDS, "registry_input_receipt_id"))


def _protect_optional_fields(properties: dict[str, Any], fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in properties:
            _protect_required_text(properties[field])
    if "evidence" in properties:
        _protect_required_text(properties["evidence"]["items"])


def _protect_evidence_fields(properties: dict[str, Any]) -> None:
    _protect_optional_fields(properties, (*_PACKAGE_FIELDS, "plan_id"))
    for field in _EVIDENCE_ID_FIELDS:
        if field in properties:
            _extend_text_constraints(properties[field])


def _when(field: str, condition: dict[str, Any], requirements: dict[str, Any]) -> dict[str, Any]:
    return {"if": {"properties": {field: condition}, "required": [field]}, "then": requirements}


def _state(status: str, properties: dict[str, Any], *required: str) -> dict[str, Any]:
    requirements: dict[str, Any] = {"properties": properties}
    if required:
        requirements["required"] = list(required)
    return _when("status", {"const": status}, requirements)


def _failure(*states: str) -> dict[str, Any]:
    outcome = {"properties": {"blocker": {"$ref": _BLOCKER}}, "required": ["blocker"]}
    return _when("status", {"enum": list(states)}, outcome)


def _blocked_mutation() -> dict[str, Any]:
    properties = {
        "blocker": {"$ref": _BLOCKER},
        "mutation_performed": {"const": False},
        "resulting_lock_sha256": {"type": "null"},
    }
    return _state("blocked", properties, "blocker")


def _no_change_operation() -> dict[str, Any]:
    outcome = _when("operation", {"const": "no_change"}, {"properties": {"mutation_performed": {"const": False}}})
    outcome["else"] = _state("completed", {"mutation_performed": {"const": True}})
    return outcome


def _completed_installation() -> dict[str, Any]:
    properties = {
        "blocker": {"type": "null"},
        "race": {"type": "null"},
        "resulting_lock_sha256": {"type": "string"},
    }
    return _state("completed", properties, "resulting_lock_sha256")


def _installation_states() -> list[dict[str, Any]]:
    return [
        _no_change_operation(),
        _completed_installation(),
        _failure("failed", "indeterminate"),
        _blocked_mutation(),
    ]


def _rollback_states() -> list[dict[str, Any]]:
    properties = {
        "blocker": {"type": "null"},
        "mutation_performed": {"const": True},
        "race": {"type": "null"},
        "resulting_lock_sha256": {"type": "string"},
    }
    return [
        _state("rolled_back", properties, "resulting_lock_sha256"),
        _failure("rollback_failed", "indeterminate"),
        _blocked_mutation(),
    ]


def _discovery_states() -> list[dict[str, Any]]:
    return [_state("discovered", {"blocker": {"type": "null"}}), _failure("not_discovered", "blocked", "indeterminate")]


def _activation_states() -> list[dict[str, Any]]:
    return [
        _state("active", {"blocker": {"type": "null"}}),
        _failure("inactive", "blocked", "indeterminate"),
        _when(
            "mutation_performed",
            {"const": True},
            {
                "required": ["deactivation_id"],
                "properties": {"deactivation_id": {"type": "string"}},
            },
        ),
    ]


def _outcome_states() -> list[dict[str, Any]]:
    properties = {"blocker": {"type": "null"}, "output_sha256": {"type": "string"}}
    return [_state("completed", properties, "output_sha256"), _failure("failed", "blocked", "indeterminate")]


_STATE_RULES = {
    "installation-result.v1.schema.json": _installation_states,
    "rollback-outcome.v1.schema.json": _rollback_states,
    "discovery-observation.v1.schema.json": _discovery_states,
    "activation-observation.v1.schema.json": _activation_states,
    "runtime-outcome.v1.schema.json": _outcome_states,
}


def _unique_evidence_lists(schema: dict[str, Any]) -> None:
    schema["properties"]["evidence"]["uniqueItems"] = True
    for definition in schema.get("$defs", {}).values():
        if isinstance(definition, dict):
            _unique_file_references(definition.get("properties", {}))


def _unique_file_references(properties: dict[str, Any]) -> None:
    for field in ("evidence", "evidence_refs"):
        if field in properties:
            properties[field]["uniqueItems"] = True


def _append_runtime_evidence_constraints(schema: dict[str, Any], filename: str) -> None:
    _unique_evidence_lists(schema)
    if filename == "rollback-journal.v1.schema.json":
        schema["properties"]["entries"]["uniqueItems"] = True
    if filename == "runtime-outcome.v1.schema.json":
        _require_outcome_pairs(schema)
    projector = _STATE_RULES.get(filename)
    if projector is not None:
        schema.setdefault("allOf", []).extend(projector())
    _annotate_runtime_evidence(schema)


def _require_outcome_pairs(schema: dict[str, Any]) -> None:
    schema["dependentRequired"] = {
        "provider_result_id": ["provider_result_sha256"],
        "provider_result_sha256": ["provider_result_id"],
        "evaluation_receipt_id": ["evaluation_receipt_sha256"],
        "evaluation_receipt_sha256": ["evaluation_receipt_id"],
    }


def _annotate_runtime_evidence(schema: dict[str, Any]) -> None:
    schema["$comment"] = (
        "Validate cross-object candidate, plan, journal, discovery, activation, and outcome bindings with "
        "the explicit model validation methods; standard JSON Schema validates one payload structurally."
    )
    requirements = [
        "candidate and package identity must match",
        "status fields must match blocker, mutation, and digest evidence",
        "installation operation must match lock transition digest equality",
        "rolled-back outcome requires every bound rollback journal entry to be applied",
        "evidence paths must be portable and unique",
        "upstream receipt equality requires the explicit validate_against method",
    ]
    schema["x-skills-sdk-semantic-validator"] = {"entrypoint": _VALIDATOR, "required_for": requirements}


def append_runtime_lifecycle_constraints(schema: dict[str, Any], filename: str) -> None:
    """Project runtime evidence rules and record semantic binding requirements."""
    _append_public_text_constraints(schema)
    runtime_lock_entry = schema.get("$defs", {}).get("RuntimeLockEntry")
    if runtime_lock_entry is not None:
        runtime_lock_entry["properties"]["files"]["uniqueItems"] = True
    if filename == _RUNTIME_LOCK_SCHEMA:
        _append_runtime_lock_rules(schema)
    elif filename == _INSTALL_PLAN_SCHEMA:
        _append_install_plan_rules(schema)
    else:
        _append_runtime_evidence_constraints(schema, filename)


def _annotate_lifecycle_schema(schema: dict[str, Any], requirements: list[str]) -> None:
    schema["$comment"] = "Validate cross-field lifecycle invariants with " + _VALIDATOR + "."
    schema["x-skills-sdk-semantic-validator"] = {"entrypoint": _VALIDATOR, "required_for": requirements}


def _append_runtime_lock_rules(schema: dict[str, Any]) -> None:
    schema["properties"]["entries"]["uniqueItems"] = True
    _annotate_lifecycle_schema(
        schema,
        [
            "package name must match candidate package_id",
            "candidate content digest must match the runtime file inventory",
            "runtime entries must be unique by logical target and package",
            "runtime file paths must be unique within an entry",
        ],
    )


def _append_install_plan_rules(schema: dict[str, Any]) -> None:
    schema["properties"]["evidence"]["uniqueItems"] = True
    schema["allOf"] = [_planned_installation(), _blocked_plan()]
    _annotate_lifecycle_schema(schema, _plan_checks())


def _planned_installation() -> dict[str, Any]:
    properties = {
        "candidate": {"$ref": "#/$defs/PackageCandidateIdentity"},
        "package_digest": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "operation": {"enum": ["install", "update", "no_change"]},
        "proposed_lock_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "proposed_entry": {"$ref": "#/$defs/RuntimeLockEntry"},
        "blocker": {"type": "null"},
    }
    return _state(
        "planned", properties, "candidate", "package_digest", "operation", "proposed_lock_sha256", "proposed_entry"
    )


def _blocked_plan() -> dict[str, Any]:
    properties = {
        "blocker": {"$ref": "#/$defs/RegistryPreparationBlocker"},
        "operation": {"type": "null"},
        "proposed_lock_sha256": {"type": "null"},
        "proposed_entry": {"type": "null"},
    }
    return _state("blocked", properties, "blocker")


def _plan_checks() -> list[str]:
    return [
        "registry input receipt must match package receipt",
        "rollback digest must match current lock digest",
        "planned entry must bind candidate, digest, registry, and target",
        "plan and entry must bind the same package name and version",
        "plan and entry must bind the same package and registry preparation receipts",
        "plan id must bind the complete emitted plan identity",
        "no-change operations must preserve the current lock digest",
        "install and update operations must change the current lock digest",
        "candidate content digest must match the proposed runtime file inventory",
        "runtime file paths must be unique within the proposed entry",
    ]


__all__ = ["append_runtime_lifecycle_constraints"]
