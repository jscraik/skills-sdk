"""Draft 2020-12 projections for provider execution envelopes."""

from __future__ import annotations

from typing import Any

_PUBLIC_ID_PATTERN = (
    r"-----[bB][eE][gG][iI][nN](?: [A-Za-z0-9]+)? [pP][rR][iI][vV][aA][tT][eE] "
    r"[kK][eE][yY]-----|(^|[^A-Za-z0-9])(?:[aA][iI][zZ][aA]|[aA][kK][iI][aA]|"
    r"[bB][eE][aA][rR][eE][rR]|"
    r"[gG][hH][pP]_|[gG][iI][tT][hH][uU][bB]_[pP][aA][tT]_|[hH][fF]_|[sS][kK]-|"
    r"[xX][oO][xX][bB]-|[xX][oO][xX][pP]-|(?:[aA][pP][iI][_-]?[kK][eE][yY]|"
    r"[cC][rR][eE][dD][eE][nN][tT][iI][aA][lL]|[pP][aA][sS][sS][wW][oO][rR][dD]|"
    r"[pP][rR][iI][vV][aA][tT][eE][ _-]?[kK][eE][yY]|"
    r"""[sS][eE][cC][rR][eE][tT]|[tT][oO][kK][eE][nN])["']?\s*[:=])"""
)
_MACHINE_PATH_PATTERN = (
    r"(?:[fF][iI][lL][eE]:)?/+(?:[Uu][sS][eE][rR][sS]|[Hh][oO][mM][eE]|"
    r"[Pp][rR][iI][vV][aA][tT][eE]|[Tt][mM][pP]|[Ww][oO][rR][kK][sS][pP][aA][cC][eE]|"
    r"[Vv][aA][rR]/[Ff][oO][lL][dD][eE][rR][sS])/|"
    r"[A-Za-z]:[\\/]+(?:[Uu][sS][eE][rR][sS]|[Hh][oO][mM][eE])[\\/]|"
    r"(?:^|[\\/])(?:\$(?:\{)?(?:[hH][oO][mM][eE]|[uU][sS][eE][rR]|"
    r"[uU][sS][eE][rR][pP][rR][oO][fF][iI][lL][eE])(?:\})?|"
    r"%(?:[hH][oO][mM][eE]|[uU][sS][eE][rR]|"
    r"[uU][sS][eE][rR][pP][rR][oO][fF][iI][lL][eE])%|[Rr][Oo][Oo][Tt]|~)(?:[\\/]|$)"
)
_RFC3339_PATTERN = r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})$"


def _reject_private_text_patterns(schema: dict[str, Any]) -> None:
    if schema.get("type") == "string":
        schema.setdefault("allOf", []).extend(
            ({"not": {"pattern": _PUBLIC_ID_PATTERN}}, {"not": {"pattern": _MACHINE_PATH_PATTERN}})
        )
    for branch in schema.get("anyOf", []):
        if isinstance(branch, dict):
            _reject_private_text_patterns(branch)


_IDENTITY_FIELDS = {
    "ProviderExecutionRequest": ("request_id", "scenario_set_id", "case_id", "package_safety_receipt_id"),
    "ProviderExecutionResult": ("result_id", "request_id", "scenario_set_id", "case_id", "replay_of_result_id"),
    "PackageCandidateIdentity": ("package_id",),
    "ProviderExecutionBlocker": ("code",),
    "ProviderExecutionError": ("code",),
}
_WITH_EVIDENCE_REFS = frozenset(
    {
        "ProviderExecutionRequest",
        "ProviderExecutionResult",
        "ProviderExecutionBlocker",
        "ProviderExecutionError",
    }
)
_SEMANTIC_VALIDATOR = "skills_sdk.core.schema_registry.SchemaRegistry.validate"
_BLOCKER = "#/$defs/ProviderExecutionBlocker"
_ERROR = "#/$defs/ProviderExecutionError"


def _append_public_id_constraints(schema: dict[str, Any]) -> None:
    _protect_identity_fields(schema.get("title"), schema.get("properties", {}))
    for value in schema.values():
        _visit_schema_child(value)


def _visit_schema_child(value: object) -> None:
    if isinstance(value, dict):
        _append_public_id_constraints(value)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                _append_public_id_constraints(item)


def _protect_identity_fields(title: str | None, properties: dict[str, Any]) -> None:
    for field in _IDENTITY_FIELDS.get(title or "", ()):
        _reject_private_text_patterns(properties[field])
    if title in _WITH_EVIDENCE_REFS:
        _reject_private_text_patterns(properties["evidence_refs"]["items"])


def _request_semantics() -> dict[str, Any]:
    return {
        "entrypoint": _SEMANTIC_VALIDATOR,
        "required_for": ["request status and blocker must agree"],
        "external_inputs_required_for": [
            "safety receipt identity, canonical digest, and candidate must match the supplied receipt",
            "prepared requests require a reviewed_no_issue supplied safety receipt",
        ],
    }


def _result_semantics() -> dict[str, Any]:
    return {
        "entrypoint": _SEMANTIC_VALIDATOR,
        "required_for": [
            "timestamps must be ordered",
            "usage totals must match their components",
            "a replay result cannot reference itself",
        ],
        "external_inputs_required_for": [
            "request canonical digest and duplicated candidate, scenario, provider, and idempotency bindings must "
            "match the supplied request",
            "result start time cannot precede the supplied request preparation time",
            "replay identity and canonical digest must match the supplied prior result",
        ],
    }


def append_provider_execution_constraints(schema: dict[str, Any], filename: str) -> None:
    """Add public identifiers and state-dependent provider execution invariants."""
    _append_public_id_constraints(schema)
    schema["properties"]["evidence_refs"]["uniqueItems"] = True
    _unique_evidence_refs(schema, "ProviderExecutionBlocker")
    if filename == "provider-execution-request.v1.schema.json":
        _append_request_constraints(schema)
        schema["x-skills-sdk-semantic-validator"] = _request_semantics()
    else:
        _append_result_constraints(schema)
        schema["x-skills-sdk-semantic-validator"] = _result_semantics()


def _unique_evidence_refs(schema: dict[str, Any], definition: str) -> None:
    schema["$defs"][definition]["properties"]["evidence_refs"]["uniqueItems"] = True


def _append_request_constraints(schema: dict[str, Any]) -> None:
    schema["properties"]["prepared_at"]["pattern"] = _RFC3339_PATTERN
    schema["allOf"] = [
        _status_rule("prepared", {"blocker": {"type": "null"}}),
        _status_rule("blocked", {"blocker": {"$ref": _BLOCKER}}, ("blocker",)),
    ]


def _append_result_constraints(schema: dict[str, Any]) -> None:
    properties = schema["properties"]
    properties["started_at"]["pattern"] = _RFC3339_PATTERN
    properties["finished_at"]["pattern"] = _RFC3339_PATTERN
    _unique_evidence_refs(schema, "ProviderExecutionError")
    schema["allOf"] = [
        _replay_binding_rule("replay_of_result_id", "replay_of_result_sha256"),
        _replay_binding_rule("replay_of_result_sha256", "replay_of_result_id"),
        *_result_state_rules(),
    ]


def _status_rule(status: str, properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    outcome: dict[str, Any] = {"properties": properties}
    if required:
        outcome["required"] = list(required)
    return {
        "if": {"properties": {"status": {"const": status}}, "required": ["status"]},
        "then": outcome,
    }


def _replay_binding_rule(field: str, bound_field: str) -> dict[str, Any]:
    return {
        "if": {"properties": {field: {"type": "string"}}, "required": [field]},
        "then": {"properties": {bound_field: {"type": "string"}}, "required": [bound_field]},
    }


def _result_state_rules() -> list[dict[str, Any]]:
    return [
        _status_rule("completed", _completed_result(), ("output_sha256", "evidence_refs")),
        _status_rule("failed", _failed_result(), ("error",)),
        _status_rule("blocked", _blocked_result(), ("blocker",)),
        _status_rule("indeterminate", _indeterminate_result(), ("error",)),
    ]


def _completed_result() -> dict[str, Any]:
    return {
        "output_sha256": {"type": "string"},
        "evidence_refs": {"minItems": 1},
        "blocker": {"type": "null"},
        "error": {"type": "null"},
    }


def _failed_result() -> dict[str, Any]:
    return {
        "output_sha256": {"type": "null"},
        "blocker": {"type": "null"},
        "error": {"$ref": _ERROR},
    }


def _blocked_result() -> dict[str, Any]:
    return {
        "output_sha256": {"type": "null"},
        "usage": {"type": "null"},
        "error": {"type": "null"},
        "blocker": {"$ref": _BLOCKER},
    }


def _indeterminate_result() -> dict[str, Any]:
    return {**_failed_result(), "usage": {"type": "null"}}


__all__ = ["append_provider_execution_constraints"]
