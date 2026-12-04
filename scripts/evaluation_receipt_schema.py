"""Project evaluation scenario, scorer, and receipt invariants into JSON Schema."""

from __future__ import annotations

from typing import Any

_NON_WHITESPACE = r"^[\s\S]*\S[\s\S]*$"
_BLOCKER = "#/$defs/PackageReceiptBlocker"
_REGISTRY_ENTRYPOINT = "skills_sdk.core.schema_registry.SchemaRegistry.validate"


def _properties_rule(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {"properties": properties, "required": list(required)}


def _match(field: str, constraint: dict[str, Any]) -> dict[str, Any]:
    return _properties_rule({field: constraint}, field)


def _when(field: str, constraint: dict[str, Any], then: dict[str, Any]) -> dict[str, Any]:
    return {"if": _match(field, constraint), "then": then}


def _status(status: str, then: dict[str, Any]) -> dict[str, Any]:
    return _when("status", {"const": status}, then)


def _note_semantics(schema: dict[str, Any], comment: str, required_for: list[str]) -> None:
    schema["$comment"] = comment
    schema["x-skills-sdk-semantic-validator"] = {"entrypoint": _REGISTRY_ENTRYPOINT, "required_for": required_for}


def append_evaluation_constraints(schema: dict[str, Any], filename: str) -> None:
    """Project rules for scenario sets and scorer profiles."""
    if filename in {"scenario-set.v1.schema.json", "scenario-set.v2.schema.json"}:
        case_name = "ScenarioCase" if filename.endswith("v1.schema.json") else "ScenarioCaseV2"
        _add_scenario_set_rules(schema, case_name)
    elif filename == "scorer-profile.v1.schema.json":
        _add_scorer_profile_rules(schema)


def _add_scenario_set_rules(schema: dict[str, Any], case_name: str) -> None:
    _add_scenario_case_rules(schema["$defs"][case_name]["properties"])
    schema["properties"]["scenario_set_id"]["pattern"] = _NON_WHITESPACE
    schema["properties"]["cases"]["items"]["$ref"] = f"#/$defs/{case_name}"
    regression = _match("category", {"const": "regression"})
    schema.setdefault("allOf", []).append(_when("release", {"const": True}, _match("cases", {"contains": regression})))
    _note_semantics(
        schema,
        "Validate scenario-case identifier uniqueness and release regression coverage with "
        + _REGISTRY_ENTRYPOINT
        + ".",
        ["scenario case ids must be unique"],
    )


def _add_scenario_case_rules(case: dict[str, Any]) -> None:
    case["case_id"]["pattern"] = _NON_WHITESPACE
    case["prompt"]["pattern"] = _NON_WHITESPACE
    case["expected_signals"]["items"]["pattern"] = _NON_WHITESPACE
    case["forbidden_commands"]["items"]["pattern"] = _NON_WHITESPACE


def _add_scorer_profile_rules(schema: dict[str, Any]) -> None:
    properties = schema["properties"]
    properties["scorer_id"]["pattern"] = _NON_WHITESPACE
    properties["version_or_digest"]["pattern"] = _NON_WHITESPACE
    properties["calibration_probe_ids"]["items"]["pattern"] = _NON_WHITESPACE
    properties["calibration_probe_ids"]["uniqueItems"] = True
    schema.setdefault("allOf", []).extend(_scorer_profile_constraints())
    _note_semantics(
        schema,
        "Validate calibration and deterministic-first policy with " + _REGISTRY_ENTRYPOINT + ".",
        ["calibration probes and deterministic checks must match scorer policy"],
    )


def _scorer_profile_constraints() -> list[dict[str, Any]]:
    probes = {"minItems": 1}
    calibration = _when("calibration_required", {"const": True}, _match("calibration_probe_ids", probes))
    review = {
        "calibration_required": {"const": True},
        "calibration_probe_ids": {"minItems": 1},
        "deterministic_checks_first": {"const": True},
    }
    external = _when("scorer_type", {"enum": ["llm_judge", "external"]}, _properties_rule(review, *review))
    return [calibration, external]


def append_evaluation_result_constraints(schema: dict[str, Any], filename: str) -> None:
    """Project result status invariants and label model-only comparisons."""
    schema["properties"]["evidence_refs"]["uniqueItems"] = True
    if filename in {"scenario-observation.v1.schema.json", "scenario-observation.v2.schema.json"}:
        schema["allOf"] = _observation_status_rules()
        required_for = ["scenario observation evidence refs must be unique"]
    else:
        schema["allOf"] = _case_result_rules(filename == "scenario-case-result.v2.schema.json")
        required_for = ["scenario result evidence refs and case ids must be unique"]
    _note_semantics(
        schema,
        "Validate candidate, scenario-set, and identifier binding with " + _REGISTRY_ENTRYPOINT + ".",
        required_for,
    )


def _observation_status_rules() -> list[dict[str, Any]]:
    completed = _properties_rule({"blocker": {"type": "null"}, "output_sha256": {"type": "string"}}, "output_sha256")
    blocked = {
        "blocker": {"$ref": _BLOCKER},
        "observed_commands": {"maxItems": 0},
        "observed_signals": {"maxItems": 0},
        "output_sha256": {"type": "null"},
    }
    return [_status("completed", completed), _status("blocked", _properties_rule(blocked, "blocker"))]


def _case_result_rules(has_digest: bool) -> list[dict[str, Any]]:
    passing = {
        "blocker": {"type": "null"},
        "forbidden_commands_observed": {"maxItems": 0},
        "missing_signals": {"maxItems": 0},
        "observation_sha256": {"type": "string"},
    }
    blocked = {"blocker": {"$ref": _BLOCKER}, "observation_sha256": {"type": "null"}}
    return [
        _status("pass", _properties_rule(passing, "observation_sha256")),
        _status("fail", _case_failure_requirements(has_digest)),
        _status("blocked", _properties_rule(blocked, "blocker")),
    ]


def _case_failure_requirements(has_digest: bool) -> dict[str, Any]:
    properties = {"blocker": {"type": "null"}, "observation_sha256": {"type": "string"}}
    failures = [
        _match("missing_signals", {"minItems": 1}),
        _match("forbidden_commands_observed", {"minItems": 1}),
    ]
    if has_digest:
        failures.append(_match("output_digest_mismatch", {"const": True}))
    return {**_properties_rule(properties, "observation_sha256"), "anyOf": failures}


def append_evaluation_receipt_constraints(schema: dict[str, Any], filename: str) -> None:
    """Project receipt states and label cross-object model checks."""
    properties = schema["properties"]
    properties["case_results"]["uniqueItems"] = True
    properties["completed_calibration_probe_ids"]["uniqueItems"] = True
    second_version = filename == "evaluation-receipt.v2.schema.json"
    schema["allOf"] = _evaluation_states(second_version)
    _note_semantics(
        schema,
        "Validate candidate, scorer, case-result, calibration, threshold, and identifier binding with "
        + _REGISTRY_ENTRYPOINT
        + ".",
        _evaluation_checks(second_version),
    )


def _evaluation_states(second_version: bool) -> list[dict[str, Any]]:
    properties = {
        "blocker": {"type": "null"},
        "case_results": {"minItems": 1},
        "score": {"type": "number"},
    }
    complete = _properties_rule(properties, "score", "case_results")
    rules = [_status("pass", complete), _status("fail", complete), _status("blocked", _evaluation_blocked())]
    if second_version:
        rules.append(_when("case_results", {"minItems": 1}, _match("provider", {"not": {"type": "null"}})))
    return rules


def _evaluation_blocked() -> dict[str, Any]:
    blocked_case = _match("status", {"const": "blocked"})
    return {
        "properties": {"score": {"type": "null"}},
        "anyOf": [_match("blocker", {"$ref": _BLOCKER}), _match("case_results", {"contains": blocked_case})],
    }


def _evaluation_checks(second_version: bool) -> list[str]:
    requirements = [
        "evaluation case ids must be unique",
        "completed calibration probes must match scorer policy",
        "receipt status must match the scorer threshold",
    ]
    if second_version:
        requirements.append("a receipt retaining case results must bind one provider")
    return requirements
