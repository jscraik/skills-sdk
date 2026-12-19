"""JSON Schema projections for package-safety-evidence/v1."""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from typing import Any, Final, Protocol

from skills_sdk.models.pre_execution_safety import SAFETY_CHECK_IDS
from skills_sdk.models.registry import REGISTRY_PACKAGE_NAME_MAX_LENGTH, REGISTRY_VERSION_PATTERN


class SchemaModel(Protocol):
    """Minimal generated-schema model surface."""

    @classmethod
    def model_json_schema(cls) -> dict[str, Any]: ...


PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN = (
    r"(^|[^A-Za-z0-9])(?:[aA][iI][zZ][aA]|[aA][kK][iI][aA]|[bB][eE][aA][rR][eE][rR]|"
    r"[gG][hH][pP]_|[gG][iI][tT][hH][uU][bB]_[pP][aA][tT]_|[hH][fF]_|[sS][kK]-|"
    r"[xX][oO][xX][bB]-|[xX][oO][xX][pP]-|"
    r"-----[Bb][Ee][Gg][Ii][Nn](?: [A-Za-z0-9]+)? [Pp][Rr][Ii][Vv][Aa][Tt][Ee] [Kk][Ee][Yy]-----|"
    r"[eE][yY][jJ][A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"(?:[cC][lL][iI][eE][nN][tT]|[aA][cC][cC][eE][sS][sS])[_-]?(?:[sS][eE][cC][rR][eE][tT]|"
    r"[tT][oO][kK][eE][nN]|[kK][eE][yY](?:[_-]?[iI][dD])?)[0-9]*(?:[_-][A-Za-z0-9]+)*(?![A-Za-z0-9_-])|"
    r"(?:[cC][lL][iI][eE][nN][tT]|[aA][cC][cC][eE][sS][sS])[_-]?(?:[sS][eE][cC][rR][eE][tT]|"
    r"[tT][oO][kK][eE][nN]|[kK][eE][yY](?:[_-]?[iI][dD])?)"
    r"[A-Za-z0-9_-]*[\"']?[\s\u001c-\u001f\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*[:=]|"
    r"(?:(?:[sS][sS][hH]_)?[pP][rR][iI][vV][aA][tT][eE][_-]?[kK][eE][yY]|"
    r"[aA][pP][iI][_-]?[kK][eE][yY]|[cC][rR][eE][dD][eE][nN][tT][iI][aA][lL]|"
    r"[pP][aA][sS][sS][wW][oO][rR][dD]|[sS][eE][cC][rR][eE][tT]|[tT][oO][kK][eE][nN])"
    r"(?:[_-][A-Za-z0-9]+)*"
    r"[\"']?[\s\u001c-\u001f\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*[:=])|"
    r"[a-z][A-Z](?:piKey|ccessToken|uthToken|assword|rivateKey|ecret|oken)"
    r"(?:[_-][A-Za-z0-9]+)*[\"']?[\s\u001c-\u001f\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*[:=]"
)
MACHINE_PATH_SCHEMA_PATTERN = (
    r"(?:[fF][iI][lL][eE]:)/+|(?:^|[^A-Za-z0-9])\$[A-Za-z_][A-Za-z0-9_]*/|"
    r"(?:^|[^A-Za-z0-9._-])(?:[A-Za-z0-9._-]+\\)+[A-Za-z0-9._-]+|"
    r"(?:^|[^A-Za-z0-9])\\|(?:^|[\s\u001c-\u001f\u0085\[\](){}=:;'\"`<>*@])/(?!/)|"
    r"(?:^|[\s\u001c-\u001f\u0085\[\](){}=;'\"`<>*@])//|"
    r"(?:^|[^A-Za-z0-9/])/(?:[Uu][sS][eE][rR][sS]|[Hh][oO][mM][eE]|[Pp][rR][iI][vV][aA][tT][eE]|"
    r"[Tt][mM][pP]|[Ww][oO][rR][kK][sS][pP][aA][cC][eE]|[Vv][aA][rR]/[Ff][oO][lL][dD][eE][rR][sS]|"
    r"[Rr][Oo][Oo][Tt])/|"
    r"(?:^|[^A-Za-z0-9.:/])(?:[A-Za-z0-9._-]+/)+(?:[Uu][sS][eE][rR][sS]|[Hh][oO][mM][eE]|"
    r"[Pp][rR][iI][vV][aA][tT][eE]|[Tt][mM][pP]|[Ww][oO][rR][kK][sS][pP][aA][cC][eE]|"
    r"[Vv][aA][rR]/[Ff][oO][lL][dD][eE][rR][sS]|[Rr][Oo][Oo][Tt])/|"
    r"(?:^|[^A-Za-z0-9])[A-Za-z]:"
)
RFC3339_DATETIME_SCHEMA_PATTERN: Final[str] = (
    r"^\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])[Tt]"
    r"(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?"
    r"(?:[Zz]|[+-](?:[01]\d|2[0-3]):[0-5]\d)$"
)


def append_package_safety_identity_constraints(
    schema: Any,
    credential_pattern: str,
    machine_path_pattern: str,
) -> None:
    """Project secret-free public fields into package safety schemas."""

    if isinstance(schema, dict):
        _append_identity_fields(schema, credential_pattern, machine_path_pattern)
    for value in _schema_children(schema):
        append_package_safety_identity_constraints(value, credential_pattern, machine_path_pattern)


def _schema_children(schema: object) -> Iterable[object]:
    if isinstance(schema, dict):
        return schema.values()
    if isinstance(schema, list):
        return schema
    return ()


def _append_identity_fields(schema: dict[str, Any], credential: str, machine_path: str) -> None:
    title = schema.get("title")
    properties = schema.get("properties", {})
    _protect_receipt_identifiers(title, properties, credential)
    for exported in _public_fields(title, properties):
        _protect_public_text(exported, credential, machine_path)
    if title in ("PackageSafetyFinding", "PackageSafetyBlocker"):
        properties["message"].setdefault("allOf", []).append({"pattern": r"\S"})


def _protect_receipt_identifiers(title: object, properties: dict[str, Any], credential: str) -> None:
    if title == "PackageSafetyEvidenceReference":
        properties["evidence_id"]["not"] = {"pattern": credential}
    if title == "PackageSafetyEvidenceReceipt":
        for field in ("receipt_id", "input_receipt_id"):
            properties[field]["not"] = {"pattern": credential}


def _protect_public_text(schema: dict[str, Any], credential: str, machine_path: str) -> None:
    schema.setdefault("allOf", []).extend(({"not": {"pattern": credential}}, {"not": {"pattern": machine_path}}))


def _public_fields(title: object, properties: dict[str, Any]) -> list[dict[str, Any]]:
    if title == "ContentReviewItem":
        return _content_review_public_fields(properties)
    if title == "PackageSafetyFinding":
        return [properties["code"], properties["message"], properties["evidence_ids"]["items"]]
    if title == "PackageSafetyBlocker":
        return [properties["code"], properties["message"], properties["evidence_refs"]["items"]]
    return _other_public_fields(title, properties)


def _other_public_fields(title: object, properties: dict[str, Any]) -> list[dict[str, Any]]:
    if title == "PackageSafetyReviewer":
        return [properties["adapter_id"], properties["adapter_version_or_digest"]]
    if title == "PackageSafetyEvidenceReference":
        return [properties["ref"]]
    return []


def _content_review_public_fields(properties: dict[str, Any]) -> list[dict[str, Any]]:
    fields = [properties["path"], properties["rationale"], properties["evidence_ids"]["items"]]
    fields.extend(choice for choice in properties["owner"]["anyOf"] if choice.get("type") == "string")
    return fields


def append_package_safety_constraints(schema: dict[str, Any]) -> None:
    """Project JSON-Schema-expressible package safety state invariants."""

    properties = schema["properties"]
    properties["observed_at"]["pattern"] = RFC3339_DATETIME_SCHEMA_PATTERN
    for field in ("evidence", "findings", "blockers"):
        properties[field]["uniqueItems"] = True
    schema["$defs"]["PackageSafetyFinding"]["properties"]["evidence_ids"]["uniqueItems"] = True
    schema["$defs"]["PackageSafetyBlocker"]["properties"]["evidence_refs"]["uniqueItems"] = True
    schema["allOf"] = _safety_state_rules()
    _annotate_package_safety_schema(schema)


def _safety_state_rules() -> list[dict[str, Any]]:
    return [
        _safety_status("not_reviewed", _no_issue_properties({"maxItems": 0}), []),
        _safety_status("reviewed_no_issue", _no_issue_properties({"minItems": 1}), ["evidence"]),
        _safety_status("issue_found", _issue_found_properties(), ["evidence", "findings", "blocker", "blockers"]),
        _safety_status("metadata_insufficient", _blocked_properties({"maxItems": 0}), ["blocker", "blockers"]),
    ]


def _safety_status(status: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    outcome: dict[str, Any] = {"properties": properties}
    if required:
        outcome["required"] = required
    return {
        "if": {"properties": {"status": {"const": status}}, "required": ["status"]},
        "then": outcome,
    }


def _no_issue_properties(evidence: dict[str, int]) -> dict[str, Any]:
    return {
        "evidence": evidence,
        "findings": {"maxItems": 0},
        "blocker": {"type": "null"},
        "blockers": {"maxItems": 0},
    }


def _blocked_properties(findings: dict[str, Any]) -> dict[str, Any]:
    return {
        "findings": findings,
        "blocker": {"$ref": "#/$defs/PackageSafetyBlocker"},
        "blockers": {"minItems": 1},
    }


def _issue_found_properties() -> dict[str, Any]:
    findings = {
        "minItems": 1,
        "contains": {
            "properties": {"severity": {"enum": ["warning", "blocker"]}},
            "required": ["severity"],
        },
    }
    return {"evidence": {"minItems": 1}, **_blocked_properties(findings)}


def _annotate_package_safety_schema(schema: dict[str, Any]) -> None:
    schema["$comment"] = (
        "Validate evidence-id references, unique finding codes, and primary blocker ordering with "
        "skills_sdk.core.schema_registry.SchemaRegistry.validate."
    )
    schema["x-skills-sdk-semantic-validator"] = _package_safety_semantic_validator()


_SEMANTIC_REGISTRY = "skills_sdk.core.schema_registry.SchemaRegistry"


def _package_safety_semantic_validator() -> dict[str, Any]:
    return {
        "entrypoint": "skills_sdk.core.schema_registry.SchemaRegistry.validate",
        "required_for": [
            "findings must reference supplied evidence ids",
            "finding codes, evidence ids, and evidence refs must be unique",
            "issue and insufficient states must retain the primary blocker first",
            "blocker evidence refs must resolve to supplied digest-bound evidence",
        ],
        "external_entrypoint": _SEMANTIC_REGISTRY + ".validate_package_safety_evidence_against_package_receipt",
        "external_inputs_required_for": [
            "input receipt id, candidate, and package digest must match a supplied package-receipt/v2",
        ],
    }


def append_package_safety_schema_constraints(schema: dict[str, Any], filename: str) -> None:
    """Project package-safety constraints into generated schemas."""

    append_package_safety_identity_constraints(
        schema,
        PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN,
        MACHINE_PATH_SCHEMA_PATTERN,
    )
    if filename == "package-safety-evidence.v1.schema.json":
        append_package_safety_constraints(schema)


_NONBLANK_RATIONALE_PATTERN = (
    r"[^\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a"
    r"\u2028\u2029\u202f\u205f\u3000]"
)
_PORTABLE_WHITESPACE = r"\u0009-\u000d\u001c-\u001f\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000 "
_RATIONALE_CREDENTIAL_PATTERN = PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN.replace(
    r"\s*", f"[{_PORTABLE_WHITESPACE}]*"
).replace(r"\s", _PORTABLE_WHITESPACE)
_RATIONALE_MACHINE_PATH_PATTERN = MACHINE_PATH_SCHEMA_PATTERN.replace(r"\s", _PORTABLE_WHITESPACE)


def append_pre_execution_safety_constraints(schema: dict[str, Any]) -> None:
    """Project checklist shape and public rationale requirements."""
    _add_checklist_shape(schema["properties"]["checklist"])
    _add_checklist_item_rules(schema["$defs"]["CapabilitySafetyReview"]["properties"])
    _annotate_pre_execution_semantics(schema)


def _add_checklist_shape(checklist: dict[str, Any]) -> None:
    checklist.update(
        minItems=len(SAFETY_CHECK_IDS),
        maxItems=len(SAFETY_CHECK_IDS),
        items=False,
        prefixItems=[
            {
                "$ref": "#/$defs/CapabilitySafetyReview",
                "properties": {"check_id": {"const": check_id}},
            }
            for check_id in SAFETY_CHECK_IDS
        ],
    )


def _add_checklist_item_rules(properties: dict[str, Any]) -> None:
    properties["evidence_ids"]["uniqueItems"] = True
    properties["rationale"].setdefault("allOf", []).extend(
        (
            {"pattern": _NONBLANK_RATIONALE_PATTERN},
            {"not": {"pattern": _RATIONALE_CREDENTIAL_PATTERN}},
            {"not": {"pattern": _RATIONALE_MACHINE_PATH_PATTERN}},
        )
    )


def _annotate_pre_execution_semantics(schema: dict[str, Any]) -> None:
    schema["$comment"] = (
        "Validate digest and cross-object bindings, applicable capability outcomes, and supported "
        "completed screening with skills_sdk.core.schema_registry.SchemaRegistry.validate."
    )
    schema["x-skills-sdk-semantic-validator"] = {
        "entrypoint": "skills_sdk.core.schema_registry.SchemaRegistry.validate",
        "required_for": [
            "package, review and screening must bind the same candidate and captured manifest",
            "screening and checklist digests must match retained review evidence",
            "checklist evidence ids must resolve to supplied review evidence",
            "screening must be completed by the supported sensor and applicable checks reviewed",
        ],
    }


_REGISTRY_PUBLIC_CREDENTIAL_SCHEMA_PATTERN = (
    r"(^|[^A-Za-z0-9])(?:[aA][iI][zZ][aA]|[aA][kK][iI][aA]|[bB][eE][aA][rR][eE][rR]|[gG][hH][pP]_|"
    r"[gG][iI][tT][hH][uU][bB]_[pP][aA][tT]_|[hH][fF]_|[sS][kK]-|[xX][oO][xX][bB]-|[xX][oO][xX][pP]-)"
)
_REGISTRY_CREDENTIAL_COMPONENT_SCHEMA_PATTERN = (
    r"(^|[._:+-])(?:[aA][iI][zZ][aA]|[aA][kK][iI][aA]|[bB][eE][aA][rR][eE][rR]|[gG][hH][pP]_|"
    r"[gG][iI][tT][hH][uU][bB]_[pP][aA][tT]_|[hH][fF]_|[sS][kK]-|[xX][oO][xX][bB]-|[xX][oO][xX][pP]-)"
)
_REGISTRY_PUBLIC_TEXT_SCHEMA_DEFINITION = {
    "allOf": [
        {"not": {"pattern": PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN}},
        {"not": {"pattern": MACHINE_PATH_SCHEMA_PATTERN}},
    ]
}
_REGISTRY_PUBLIC_TEXT_SCHEMA_FILENAMES = {
    "registry-preparation-request.v1.schema.json",
    "registry-preparation.v1.schema.json",
}
_NORMALIZED_REGISTRY_TEXT_PATTERN = r"^\S(?:[\s\S]*\S)?$"


def _append_registry_public_text_constraint(property_schema: dict[str, Any], filename: str) -> None:
    if filename in _REGISTRY_PUBLIC_TEXT_SCHEMA_FILENAMES:
        property_schema.setdefault("allOf", []).append({"$ref": "#/$defs/RegistryPublicText"})
    else:
        property_schema["not"] = {"pattern": _REGISTRY_PUBLIC_CREDENTIAL_SCHEMA_PATTERN}


def append_registry_identity_constraints(schema: Any, filename: str, root_schema: dict[str, Any] | None = None) -> None:
    """Apply registry public-text constraints at their generated schema boundaries."""
    root: dict[str, Any] | None
    if isinstance(schema, dict):
        resolved = schema if root_schema is None else root_schema
        _append_registry_fields(schema, filename, resolved)
        root = resolved
    else:
        root = root_schema
    for child in _schema_children(schema):
        append_registry_identity_constraints(child, filename, root)


def _append_registry_fields(schema: dict[str, Any], filename: str, root: dict[str, Any]) -> None:
    if schema is root and filename in _REGISTRY_PUBLIC_TEXT_SCHEMA_FILENAMES:
        root.setdefault("$defs", {})["RegistryPublicText"] = deepcopy(_REGISTRY_PUBLIC_TEXT_SCHEMA_DEFINITION)
    title = schema.get("title")
    if title == "RegistryIdentity":
        _protect_registry_identity(schema.get("properties", {}))
    elif title in {"RegistryPreparationRequest", "RegistryPreparationReceipt"}:
        _protect_registry_preparation(schema["properties"], filename, request=title == "RegistryPreparationRequest")
    else:
        _protect_registry_findings(schema, filename)


def _protect_registry_identity(properties: dict[str, Any]) -> None:
    for field in ("registry_id", "namespace"):
        properties[field]["not"] = {"pattern": _REGISTRY_CREDENTIAL_COMPONENT_SCHEMA_PATTERN}


def _protect_registry_preparation(properties: dict[str, Any], filename: str, *, request: bool) -> None:
    for field in ("package_name", "version"):
        _append_registry_public_text_constraint(properties[field], filename)
    properties["version"]["pattern"] = _NORMALIZED_REGISTRY_TEXT_PATTERN
    if request:
        properties["evidence"]["uniqueItems"] = True
    _append_registry_public_text_constraint(properties["evidence"]["items"], filename)


def _protect_registry_findings(schema: dict[str, Any], filename: str) -> None:
    title = schema.get("title")
    if title not in {"RegistryPreparationBlocker", "RegistryPreparationWarning"}:
        return
    properties = schema["properties"]
    if title == "RegistryPreparationBlocker":
        for field in ("code", "message"):
            _append_registry_public_text_constraint(properties[field], filename)
    _append_registry_public_text_constraint(properties["evidence_refs"]["items"], filename)


def append_registry_preparation_constraints(schema: dict[str, Any]) -> None:
    """Project registry preparation states and unique evidence references."""
    properties = schema["properties"]
    properties["evidence"]["uniqueItems"] = True
    properties["warnings"]["items"] = {"$ref": "#/$defs/RegistryPreparationWarning"}
    _unique_registry_finding_refs(schema["$defs"])
    schema["allOf"] = [_prepared_registry_rule(), _blocked_registry_rule()]
    _annotate_registry_preparation(schema)


def _unique_registry_finding_refs(definitions: dict[str, Any]) -> None:
    for name in ("RegistryPreparationBlocker", "RegistryPreparationWarning"):
        definitions[name]["properties"]["evidence_refs"]["uniqueItems"] = True


def _prepared_registry_rule() -> dict[str, Any]:
    digest_names = ("hardening_receipt_sha256", "manifest_digest", "package_digest")
    properties = {
        "blocker": {"type": "null"},
        "blockers": {"maxItems": 0},
        "candidate": {"$ref": "#/$defs/PackageCandidateIdentity"},
        "package_name": {"maxLength": REGISTRY_PACKAGE_NAME_MAX_LENGTH},
        "version": {"pattern": REGISTRY_VERSION_PATTERN},
        **{key: {"type": "string"} for key in digest_names},
    }
    return _safety_status("prepared", properties, ["candidate", *digest_names])


def _blocked_registry_rule() -> dict[str, Any]:
    reference = "#/$defs/RegistryPreparationBlocker"
    properties = {
        "blocker": {"$ref": reference},
        "blockers": {"items": {"$ref": reference}, "minItems": 1},
        "hardening_receipt_sha256": {"type": "null"},
        "manifest_digest": {"type": "null"},
        "package_digest": {"type": "null"},
    }
    return _safety_status("blocked", properties, ["blocker", "blockers"])


def _annotate_registry_preparation(schema: dict[str, Any]) -> None:
    schema["$comment"] = (
        "Validate candidate, package-name, digest, warning, and evidence binding with "
        "skills_sdk.core.schema_registry.SchemaRegistry.validate."
    )
    schema["x-skills-sdk-semantic-validator"] = {
        "entrypoint": "skills_sdk.core.schema_registry.SchemaRegistry.validate",
        "required_for": [
            "package name must match candidate package_id",
            "package and manifest digests must match",
            "registry preparation evidence paths must be unique",
            "blocked registry receipt must retain its primary blocker first",
        ],
    }


__all__ = [
    "MACHINE_PATH_SCHEMA_PATTERN",
    "PUBLIC_TEXT_CREDENTIAL_SCHEMA_PATTERN",
    "RFC3339_DATETIME_SCHEMA_PATTERN",
    "SchemaModel",
    "append_package_safety_constraints",
    "append_package_safety_identity_constraints",
    "append_package_safety_schema_constraints",
    "append_pre_execution_safety_constraints",
    "append_registry_identity_constraints",
    "append_registry_preparation_constraints",
]
