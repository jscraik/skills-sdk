"""Project portable paths, validation, risk, and screening constraints."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from skills_sdk.core.paths import PORTABLE_PATH_CONTROL_PATTERN

PORTABLE_PATH_PATTERN = (
    rf"^(?=.*\S)(?![\s\S]*(?:{PORTABLE_PATH_CONTROL_PATTERN}))(?!/)(?!.*\\)(?!.*(?:^|/)\.\.?(?:/|$))(?![^/]*:)"
    r"(?!.*//)(?!.*(?:^|/)\./)(?!.*\/$)[\s\S]+$"
)
_NORMALIZED_TEXT = r"^\S(?:[\s\S]*\S)?$"
_NON_WHITESPACE = r"^[\s\S]*\S[\s\S]*$"
_VALIDATOR = "skills_sdk.core.schema_registry.SchemaRegistry.validate"


def append_portable_path_constraints(schema: Any, pattern: str = PORTABLE_PATH_PATTERN) -> None:
    """Apply the portable path pattern to marked nodes in a generated schema."""
    if isinstance(schema, dict):
        if schema.pop("x-skills-sdk-portable-path", False):
            schema["pattern"] = pattern
        children: Iterable[Any] = schema.values()
    elif isinstance(schema, list):
        children = schema
    else:
        return
    for child in children:
        append_portable_path_constraints(child, pattern)


def _require(field: str, constraint: dict[str, Any]) -> dict[str, Any]:
    return {"required": [field], "properties": {field: constraint}}


def _status(status: str, rules: dict[str, Any]) -> dict[str, Any]:
    return {"if": _require("status", {"const": status}), "then": rules}


def _semantic_validation(schema: dict[str, Any], comment: str, checks: list[str]) -> None:
    schema["$comment"] = comment
    schema["x-skills-sdk-semantic-validator"] = {"entrypoint": _VALIDATOR, "required_for": checks}


def _set_sensor_constraints(schema: dict[str, Any]) -> None:
    sensors = schema["properties"]["sensor_ids"]
    sensors["uniqueItems"] = True
    sensors["items"]["pattern"] = _NORMALIZED_TEXT


def append_risk_constraints(schema: dict[str, Any]) -> None:
    """Project risk tiers and completion constraints for required sensors."""
    _set_sensor_constraints(schema)
    schema["properties"]["sensors"]["uniqueItems"] = True
    schema["$defs"]["RiskSensor"]["properties"]["id"]["pattern"] = _NORMALIZED_TEXT
    schema["properties"]["acceptance_trace"]["items"]["pattern"] = _NON_WHITESPACE
    schema.setdefault("allOf", []).extend(_risk_sensor_rules())
    _semantic_validation(
        schema,
        "Validate risk sensor-id coverage with "
        + _VALIDATOR
        + "; standard JSON Schema cannot compare the two arbitrary identifier arrays.",
        ["sensor_ids must match declared sensor ids", "risk sensor ids must be unique"],
    )


def _risk_sensor_rules() -> list[dict[str, Any]]:
    return [
        {
            "if": _require("risk_tier", {"enum": ["high", "privileged", "published"]}),
            "then": _require("receipt_required", {"const": True}),
        },
        _required_sensor_must_run(),
        _selected_sensor_requires_receipt(),
    ]


def _required_sensor_must_run() -> dict[str, Any]:
    optional = [
        _require("status", {"enum": ["available_not_run", "skipped_optional"]}),
        _require("blocking_behavior", {"const": "skip_optional"}),
    ]
    skipped_required = {"allOf": [_require("required", {"const": True}), {"anyOf": optional}]}
    return {"if": {"required": ["sensors"]}, "then": {"not": _contains_sensor(skipped_required)}}


def _selected_sensor_requires_receipt() -> dict[str, Any]:
    selected = [_require("status", {"const": "selected"}), _require("receipt_required", {"const": True})]
    properties = {"receipt_required": {"const": False}, **_contains_sensor({"allOf": selected})["properties"]}
    return {"not": {"properties": properties, "required": ["receipt_required", "sensors"]}}


def _contains_sensor(rules: dict[str, Any]) -> dict[str, Any]:
    return {"properties": {"sensors": {"contains": rules}}}


def append_security_constraints(schema: dict[str, Any], portable_path_pattern: str) -> None:
    """Project the gate status and the public-safe finding fields."""
    _set_sensor_constraints(schema)
    schema["properties"]["scanned_paths"]["items"]["pattern"] = portable_path_pattern
    _security_finding_constraints(schema["$defs"]["SecurityFinding"]["properties"], portable_path_pattern)
    schema.setdefault("allOf", []).extend(_screening_state_rules())
    _semantic_validation(
        schema,
        "Validate finding-code uniqueness with "
        + _VALIDATOR
        + "; standard JSON Schema cannot compare arbitrary object fields.",
        ["security finding codes must be unique"],
    )


def _security_finding_constraints(finding: dict[str, Any], portable_path_pattern: str) -> None:
    finding["evidence_refs"]["items"]["pattern"] = portable_path_pattern
    finding["code"]["pattern"] = _NON_WHITESPACE
    finding["message"]["pattern"] = _NON_WHITESPACE


def _screening_state_rules() -> list[dict[str, Any]]:
    review_finding = _contains_findings({"enum": ["warning", "blocker"]})
    warning = _contains_findings({"const": "warning"})
    blocker = _contains_findings({"const": "blocker"})
    return [
        _status("pass", {"not": {"required": ["findings"], **review_finding}}),
        _status("needs_review", {"allOf": [{"required": ["findings"], **warning}, {"not": blocker}]}),
        _status("blocked", {"required": ["findings"], **blocker}),
    ]


def _contains_findings(severity: dict[str, Any]) -> dict[str, Any]:
    return {"properties": {"findings": {"contains": _require("severity", severity)}}}


def append_skill_validation_constraints(schema: dict[str, Any]) -> None:
    """Project skill validation state invariants and label candidate binding checks."""
    schema["allOf"] = [_passing_skill(), _blocked_skill()]
    _semantic_validation(
        schema,
        "Validate candidate/identity package_id binding and file-path uniqueness with "
        + _VALIDATOR
        + "; JSON Schema cannot compare arbitrary fields.",
        [
            "passing identity package_id must match the candidate package_id",
            "skill validation file paths must be unique",
        ],
    )


def _passing_skill() -> dict[str, Any]:
    properties = {
        "candidate": {"not": {"type": "null"}},
        "identity": {"not": {"type": "null"}},
        "files": {"minItems": 1},
        "findings": {"not": {"contains": _require("severity", {"const": "blocker"})}},
    }
    return _status("pass", {"required": ["candidate", "identity", "files"], "properties": properties})


def _blocked_skill() -> dict[str, Any]:
    return _status("blocked", {"required": ["findings"], **_contains_findings({"const": "blocker"})})
