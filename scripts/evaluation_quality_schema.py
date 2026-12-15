"""Project evaluation quality and judge evidence rules into portable JSON Schemas."""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from typing import Any

from scripts.package_safety_schema import MACHINE_PATH_SCHEMA_PATTERN, PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN

_NONBLANK = r".*\S.*"
_NORMALIZED_TEXT = r"^\S(?:[\s\S]*\S)?$(?![\s\S])"
_CANDIDATE = "#/$defs/PackageCandidateIdentity"
_SAFE_TEXT_RULES = (
    {"pattern": _NORMALIZED_TEXT},
    {"not": {"pattern": PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN}},
    {"not": {"pattern": MACHINE_PATH_SCHEMA_PATTERN}},
)


def _when(fields: dict[str, str], rules: dict[str, Any]) -> dict[str, Any]:
    return {
        "if": {
            "properties": {field: {"const": value} for field, value in fields.items()},
            "required": list(fields),
        },
        "then": rules,
    }


def _require_fields(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"properties": properties, "required": required}


def _blocked_findings_rule() -> dict[str, Any]:
    return _when({"status": "blocked"}, _require_fields({"findings": {"minItems": 1}}, ["findings"]))


def append_scenario_quality_constraints(schema: dict[str, Any], *, active_v2: bool = False) -> None:
    """Add receipt state, release scope, and coverage invariants."""
    rules = [
        _when({"status": "pass"}, _scenario_pass_requirements()),
        _blocked_findings_rule(),
        _release_scope_rule(),
        _when({"status": "pass", "scope": "release"}, _coverage_requirements(active_v2)),
    ]
    if active_v2:
        rules.append(_when({"status": "pass"}, {"properties": {"scope": {"const": "release"}}}))
    schema["allOf"] = rules


def _scenario_pass_requirements() -> dict[str, Any]:
    properties = {
        "candidate": {"$ref": _CANDIDATE},
        "scenario_count": {"minimum": 1},
        "findings": {"maxItems": 0},
    }
    return _require_fields(properties, ["candidate", "scenario_count"])


def _release_scope_rule() -> dict[str, Any]:
    scenario_set = {"type": "string", "minLength": 1, "pattern": _NONBLANK}
    rule = _when({"scope": "release"}, _require_fields({"scenario_set_id": scenario_set}, ["scenario_set_id"]))
    rule["else"] = {"properties": {"scenario_set_id": {"type": "null"}}}
    return rule


def _coverage_requirements(active_v2: bool) -> dict[str, Any]:
    properties = {
        "scenario_count": {"minimum": 10 if active_v2 else 5, "maximum": 10},
        "pressure_or_regression_count": {"minimum": 1},
        "negative_or_edge_count": {"minimum": 1},
    }
    rules: dict[str, Any] = {"properties": properties}
    if active_v2:
        rules["required"] = ["pressure_or_regression_count", "negative_or_edge_count"]
    return rules


def append_scorer_receipt_constraints(schema: dict[str, Any], filename: str) -> None:
    """Add receipt state requirements for the quality and calibration variants."""
    finding = schema["$defs"]["ScenarioQualityFinding"]["properties"]
    finding["message"]["pattern"] = _NONBLANK
    finding["case_id"]["anyOf"][0]["pattern"] = _NONBLANK
    quality = filename == "scorer-quality.v1.schema.json"
    schema["allOf"] = [
        _when({"status": "pass"}, _scorer_pass_requirements(quality)),
        _blocked_findings_rule(),
    ]
    if not quality:
        _add_calibration_validator_metadata(schema)


def _scorer_pass_requirements(quality: bool) -> dict[str, Any]:
    common = {
        "candidate": {"$ref": _CANDIDATE},
        "findings": {"maxItems": 0},
        "scorer_id": {"minLength": 1, "pattern": _NONBLANK},
        "scorer_version_or_digest": {"minLength": 1, "pattern": _NONBLANK},
    }
    variant = _quality_properties() if quality else _calibration_properties()
    required = ["candidate", "scorer_id", "scorer_version_or_digest", *variant]
    return _require_fields({**common, **variant}, required)


def _quality_properties() -> dict[str, Any]:
    return {
        "calibration_probe_count": {"minimum": 6},
        "pass_threshold": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
    }


def _calibration_properties() -> dict[str, Any]:
    return {
        "example_count": {"minimum": 1},
        "effective_policy": {"$ref": "#/$defs/ScorerCalibrationAppliedPolicy"},
        "parameters": {"$ref": "#/$defs/ScorerJudgeParameters"},
        "prompt_version": {"minLength": 1, "pattern": _NONBLANK},
    }


def _add_calibration_validator_metadata(schema: dict[str, Any]) -> None:
    schema["$defs"]["ScorerJudgeParameters"]["properties"]["model"]["pattern"] = _NONBLANK
    schema["$comment"] = (
        "Validate confusion-matrix arithmetic, rates, and effective policy with "
        "skills_sdk.core.schema_registry.SchemaRegistry.validate."
    )
    schema["x-skills-sdk-semantic-validator"] = {
        "entrypoint": "skills_sdk.core.schema_registry.SchemaRegistry.validate",
        "required_for": ["passing calibration metrics must match the confusion matrix and effective policy"],
    }


def append_selected_case_constraints(schema: dict[str, Any], filename: str) -> None:
    """Add normalized identifiers and public-safe references to selected-case judge evidence."""
    if filename != "selected-case-judge-evidence.v1.schema.json":
        return
    _add_selected_case_identity_rules(schema)
    _add_selected_case_path_rules(schema["properties"])


def _add_selected_case_identity_rules(schema: dict[str, Any]) -> None:
    candidate = schema["$defs"]["PackageCandidateIdentity"]["properties"]
    _append_field_rules(candidate, ("package_id", "source_revision", "content_sha256"), _SAFE_TEXT_RULES[:1])
    candidate["package_id"]["allOf"].append({"not": {"pattern": PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN}})
    provider = schema["$defs"]["ProviderIdentityV2"]["properties"]
    fields = ("provider_id", "model_id", "version_or_digest", "adapter_id", "adapter_version_or_digest")
    _append_field_rules(provider, fields, _SAFE_TEXT_RULES)


def _add_selected_case_path_rules(properties: dict[str, Any]) -> None:
    refs = properties["evidence_refs"]
    _append_rules(refs["items"], _SAFE_TEXT_RULES[1:])
    refs["uniqueItems"] = True
    assertions = properties["satisfied_assertion_ids"]
    assertions["uniqueItems"] = True
    digests = ("output_sha256", "assertion_contract_sha256", "judge_result_sha256")
    _append_field_rules(properties, digests, _SAFE_TEXT_RULES[:1])
    _append_field_rules(properties, ("case_id", "scenario_set_id"), _SAFE_TEXT_RULES)
    _append_rules(assertions["items"], _SAFE_TEXT_RULES)


def _append_field_rules(properties: dict[str, Any], fields: tuple[str, ...], rules: Iterable[dict[str, Any]]) -> None:
    for field in fields:
        _append_rules(properties[field], rules)


def _append_rules(target: dict[str, Any], rules: Iterable[dict[str, Any]]) -> None:
    target.setdefault("allOf", []).extend(deepcopy(rule) for rule in rules)
