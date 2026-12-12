"""Read-only structure and acceptance checks for scenario cases."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import cast

from skills_sdk.models.scenario_quality import ScenarioQualityFinding
from skills_sdk.validation.diagnostics import render_untrusted_identifiers, safe_diagnostic_identifier

_EVALS_PATH = "references/evals.yaml"
_CASE_FIELDS = {
    "id",
    "name",
    "category",
    "task",
    "given",
    "should",
    "realistic",
    "why_realistic",
    "unit",
    "actual_artifact",
    "expected_artifact",
    "reproduce",
    "deterministic_checks",
    "eval_modes",
    "smoke_mode",
    "should_trigger",
    "prepend_skill",
    "claim_ids",
    "prompt",
    "acceptance",
    "output_contract",
    "expected_outcome",
}
_FIELD_ASSERTIONS = {"text_field_equals", "text_field_in", "text_field_present"}
_ASSERTION_FIELDS = {
    "contains": {"type", "value"},
    "not_contains": {"type", "value"},
    "regex": {"type", "value"},
    "not_regex": {"type", "value"},
    "skill_selected": {"type", "expected_skill"},
    "skill_not_selected": {"type", "expected_skill"},
    "expected_signal": {"type", "value"},
    "semantic_requirements": {"type", "requirements"},
    "discovery_question": {"type", "value"},
    "text_field_equals": {"type", "field", "value"},
    "text_field_in": {"type", "field", "values"},
    "text_field_present": {"type", "field"},
    "text_field_absent": {"type", "field"},
    "must_not": {"type", "value"},
}


def _finding(code: str, message: str, case_id: str | None = None) -> ScenarioQualityFinding:
    return ScenarioQualityFinding(code=code, message=message, case_id=case_id, evidence_refs=(_EVALS_PATH,))


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _text_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(_text(item) for item in value)


_VALUE_ASSERTIONS = {"contains", "not_contains", "expected_signal", "discovery_question", "must_not"}
_REGEX_ASSERTIONS = {"regex", "not_regex"}
_SELECTION_ASSERTIONS = {"skill_selected", "skill_not_selected"}
_PRESENCE_ASSERTIONS = {"text_field_present", "text_field_absent"}
_REQUIRED_FIELDS = ("id", "category", "unit", "given", "should", "why_realistic", "prompt", "reproduce")
_OPTIONAL_TEXT_FIELDS = ("name", "task", "actual_artifact", "expected_artifact")
_OPTIONAL_BOOLEAN_FIELDS = ("smoke_mode", "should_trigger", "prepend_skill")


def _assertion_valid(assertion: Mapping[object, object], assertion_type: str) -> bool:
    if set(assertion) - _ASSERTION_FIELDS[assertion_type]:
        return False
    if assertion_type in _VALUE_ASSERTIONS:
        return _text(assertion.get("value"))
    if assertion_type in _REGEX_ASSERTIONS:
        return _regex_valid(assertion.get("value"))
    if assertion_type in _SELECTION_ASSERTIONS:
        return _text(assertion.get("expected_skill"))
    return _assertion_fields_valid(assertion, assertion_type)


def _assertion_fields_valid(assertion: Mapping[object, object], assertion_type: str) -> bool:
    match assertion_type:
        case "semantic_requirements":
            return _requirements_valid(assertion.get("requirements"))
        case "text_field_equals":
            return _text_field_payload(assertion, "value")
        case "text_field_in":
            return _text_field_payload(assertion, "values")
        case _:
            return assertion_type in _PRESENCE_ASSERTIONS and _text(assertion.get("field"))


def _text_field_payload(assertion: Mapping[object, object], value_field: str) -> bool:
    validate = _text if value_field == "value" else _text_list
    return _text(assertion.get("field")) and validate(assertion.get(value_field))


def _regex_valid(value: object) -> bool:
    if not _text(value):
        return False
    try:
        re.compile(cast(str, value))
    except re.error:
        return False
    return True


def _requirements_valid(requirements: object) -> bool:
    return isinstance(requirements, list) and bool(requirements) and all(map(_requirement_valid, requirements))


def _requirement_valid(requirement: object) -> bool:
    if not isinstance(requirement, Mapping) or set(requirement) - {"id", "all_of", "any_of"}:
        return False
    return _text(requirement.get("id")) and _requirement_terms(requirement.get("all_of"), requirement.get("any_of"))


def _requirement_terms(all_of: object, any_of: object) -> bool:
    has_all = _text_list(all_of)
    has_any = _text_list(any_of)
    if not has_all and not has_any:
        return False
    return _optional_terms_match(all_of, has_all) and _optional_terms_match(any_of, has_any)


def _optional_terms_match(terms: object, valid: bool) -> bool:
    return terms is None or valid


def _case_findings(case: object) -> list[ScenarioQualityFinding]:
    if not isinstance(case, Mapping):
        return [_finding("invalid_scenario_case", "scenario cases must be mappings")]
    identifier = case.get("id")
    case_id = safe_diagnostic_identifier(cast(str, identifier)) if _text(identifier) else None
    findings = _scenario_field_findings(case, case_id)
    if case.get("expected_outcome", "text") not in ("text", "silence", "diagnostic"):
        findings.append(_finding("invalid_scenario_field", "unsupported expected outcome", case_id))
    findings.extend(_check_declared_modes_and_commands(case, case_id))
    fields = _check_acceptance(case.get("acceptance"), case_id, findings)
    findings.extend(_output_contract_findings(case.get("output_contract"), case_id, fields))
    return findings


def _scenario_field_findings(case: Mapping[object, object], case_id: str | None) -> list[ScenarioQualityFinding]:
    findings = _required_field_findings(case, case_id)
    findings.extend(_optional_text_findings(case, case_id))
    findings.extend(_optional_boolean_findings(case, case_id))
    if "claim_ids" in case and not _text_list(case.get("claim_ids")):
        findings.append(_finding("invalid_scenario_field", "scenario claim_ids must contain text IDs", case_id))
    return findings


def _required_field_findings(case: Mapping[object, object], case_id: str | None) -> list[ScenarioQualityFinding]:
    findings = []
    unsupported = sorted(cast(set[str], set(case)) - _CASE_FIELDS)
    if unsupported:
        fields = render_untrusted_identifiers(unsupported)
        findings.append(_finding("unsupported_scenario_field", f"unsupported scenario fields: {fields}", case_id))
    for field in _REQUIRED_FIELDS:
        if not _text(case.get(field)):
            findings.append(_finding("missing_scenario_field", f"scenario requires non-empty {field}", case_id))
    if case.get("realistic") is not True:
        findings.append(_finding("scenario_not_realistic", "scenario realistic must be true", case_id))
    return findings


def _optional_text_findings(case: Mapping[object, object], case_id: str | None) -> list[ScenarioQualityFinding]:
    return [
        _finding("invalid_scenario_field", f"scenario {field} must be non-empty text", case_id)
        for field in _OPTIONAL_TEXT_FIELDS
        if field in case and not _text(case.get(field))
    ]


def _optional_boolean_findings(case: Mapping[object, object], case_id: str | None) -> list[ScenarioQualityFinding]:
    return [
        _finding("invalid_scenario_field", f"scenario {field} must be boolean", case_id)
        for field in _OPTIONAL_BOOLEAN_FIELDS
        if field in case and not isinstance(case.get(field), bool)
    ]


def _check_declared_modes_and_commands(
    case: Mapping[object, object], case_id: str | None
) -> list[ScenarioQualityFinding]:
    findings = []
    if not _valid_modes(case.get("eval_modes")):
        findings.append(_finding("invalid_eval_modes", "eval_modes must contain smoke or release", case_id))
    checks = case.get("deterministic_checks")
    forbidden = checks.get("forbidden_commands") if isinstance(checks, Mapping) else None
    if not _valid_commands(forbidden):
        findings.append(_finding("missing_deterministic_checks", "scenario requires forbidden_commands", case_id))
    return findings


def _valid_commands(commands: object) -> bool:
    return isinstance(commands, list) and all(map(_text, commands))


def _valid_modes(modes: object) -> bool:
    return isinstance(modes, list) and bool(modes) and all(map(_supported_mode, modes))


def _supported_mode(mode: object) -> bool:
    return isinstance(mode, str) and mode in {"smoke", "release"}


def _check_acceptance(assertions: object, case_id: str | None, findings: list[ScenarioQualityFinding]) -> set[str]:
    if not isinstance(assertions, list) or not assertions:
        findings.append(_finding("missing_acceptance", "scenario requires acceptance assertions", case_id))
        return set()
    fields: set[str] = set()
    for assertion in assertions:
        _check_assertion(assertion, case_id, findings, fields)
    return fields


def _check_assertion(
    assertion: object, case_id: str | None, findings: list[ScenarioQualityFinding], fields: set[str]
) -> None:
    assertion_type = assertion.get("type") if isinstance(assertion, Mapping) else None
    if not _known_assertion_type(assertion_type):
        findings.append(
            _finding("unsupported_acceptance_assertion", "acceptance assertion type is unsupported", case_id)
        )
        return
    payload = cast(Mapping[object, object], assertion)
    kind = cast(str, assertion_type)
    if not _assertion_valid(payload, kind):
        findings.append(_finding("invalid_acceptance_assertion", "acceptance assertion payload is invalid", case_id))
    elif kind in _FIELD_ASSERTIONS:
        fields.add(str(payload["field"]))


def _known_assertion_type(kind: object) -> bool:
    return isinstance(kind, str) and kind in _ASSERTION_FIELDS


def _output_contract_findings(
    contract: object, case_id: str | None, field_assertions: set[str]
) -> list[ScenarioQualityFinding]:
    if contract is None:
        return []
    fields = _output_fields(contract)
    if fields is None:
        return [_finding("invalid_output_contract", "output_contract requires non-empty required_fields", case_id)]
    return [
        _finding("missing_field_assertion", f"required output field lacks field-aware proof: {field}", case_id)
        for field in fields
        if field not in field_assertions
    ]


def _output_fields(contract: object) -> list[str] | None:
    if not isinstance(contract, Mapping) or set(contract) - {"required_fields"}:
        return None
    fields = contract.get("required_fields")
    return cast(list[str], fields) if _text_list(fields) else None
