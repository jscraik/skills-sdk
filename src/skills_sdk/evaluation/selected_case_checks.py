"""Normalization and digest binding for selected-case assertions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypeGuard, cast

from pydantic import JsonValue

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider_execution import _identity_is_public
from skills_sdk.models.safety import _public_text_is_redaction_safe

if TYPE_CHECKING:
    from skills_sdk.evaluation.selected_case_definition import SelectedCaseDefinition


@dataclass(frozen=True, slots=True)
class SelectedCaseExecutionInput:
    """Host input and actual safety artifacts; construction does not grant admission."""

    payload: JsonValue
    safety_evidence: object


SemanticAssertion = tuple[str, str, tuple[str, ...], tuple[str, ...]]
_SEMANTIC_ASSERTIONS = {"discovery_question", "expected_signal", "semantic_requirements"}
_DETERMINISTIC_ASSERTIONS = {"contains", "must_not", "not_contains"}


def _contract_error(code: str, message: str) -> ContractError:
    """Create a selected-case contract error with a stable code."""
    return ContractError(code=code, message=message)


def _assertion_signals(
    case: dict[str, object],
) -> tuple[tuple[SemanticAssertion, ...], tuple[tuple[str, str, str], ...]]:
    """Normalize a case's semantic and deterministic acceptance assertions."""
    acceptance = case.get("acceptance")
    if not isinstance(acceptance, list) or not acceptance:
        raise _contract_error("missing_acceptance_evidence", "selected case requires acceptance assertions")
    semantic: list[SemanticAssertion] = []
    deterministic: list[tuple[str, str, str]] = []
    for index, raw in enumerate(acceptance, start=1):
        semantic_items, deterministic_item = _assertion_signal(raw, index)
        semantic.extend(semantic_items)
        if deterministic_item is not None:
            deterministic.append(deterministic_item)
    return tuple(semantic), tuple(deterministic)


def _assertion_signal(raw: object, index: int) -> tuple[tuple[SemanticAssertion, ...], tuple[str, str, str] | None]:
    """Normalize one typed acceptance assertion into evaluation signals."""
    assertion_type, fields = _typed_assertion(raw)
    prefix = f"acceptance-{index}"
    if assertion_type == "semantic_requirements":
        return _semantic_requirements(prefix, fields.get("requirements")), None
    if assertion_type in _SEMANTIC_ASSERTIONS:
        return ((prefix, assertion_type, (_semantic_operand(fields.get("value")),), ()),), None
    return (), _deterministic_operand(prefix, assertion_type, fields.get("value"))


def _typed_assertion(raw: object) -> tuple[str, dict[str, object]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("type"), str):
        raise _contract_error("invalid_acceptance_assertion", "acceptance assertions must be typed mappings")
    assertion_type = cast(str, raw["type"])
    allowed_fields = {"type", "requirements"} if assertion_type == "semantic_requirements" else {"type", "value"}
    if set(raw) - allowed_fields:
        raise _contract_error("invalid_acceptance_assertion", "acceptance assertions contain unsupported fields")
    return assertion_type, raw


def _semantic_requirements(prefix: str, requirements: object) -> tuple[SemanticAssertion, ...]:
    if not _has_requirements(requirements):
        raise _contract_error("invalid_acceptance_assertion", "semantic requirements must be non-empty")
    items = cast(list[object], requirements)
    assertions = _mapping_requirements(prefix, items)
    if len(assertions) != len(items):
        raise _contract_error("invalid_acceptance_assertion", "semantic requirements require stable ids")
    if not _unique_assertion_ids(assertions):
        raise _contract_error("invalid_acceptance_assertion", "semantic requirement ids must be unique")
    return assertions


def _has_requirements(requirements: object) -> bool:
    return isinstance(requirements, list) and bool(requirements)


def _mapping_requirements(prefix: str, items: list[object]) -> tuple[SemanticAssertion, ...]:
    return tuple(_semantic_requirement(prefix, item) for item in items if isinstance(item, dict))


def _unique_assertion_ids(assertions: tuple[SemanticAssertion, ...]) -> bool:
    return len(assertions) == len({item[0] for item in assertions})


def _semantic_operand(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _contract_error("invalid_acceptance_assertion", "semantic assertions require expected behavior")
    return value


def _deterministic_operand(prefix: str, assertion_type: str, value: object) -> tuple[str, str, str]:
    if assertion_type not in _DETERMINISTIC_ASSERTIONS or not isinstance(value, str):
        raise _contract_error("unsupported_acceptance_assertion", "selected case uses an unsupported assertion type")
    if not value.strip():
        raise _contract_error("invalid_acceptance_assertion", "deterministic assertions require non-empty values")
    return prefix, assertion_type, value


def _public_identity(value: str) -> bool:
    return _identity_is_public(value) and _public_text_is_redaction_safe(value)


def _trimmed_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _semantic_requirement(prefix: str, raw: dict[object, object]) -> SemanticAssertion:
    if set(raw) - {"id", "all_of", "any_of"}:
        raise _contract_error("invalid_acceptance_assertion", "semantic requirements contain unsupported fields")
    requirement_id = raw.get("id")
    if not _public_requirement_id(requirement_id):
        raise _contract_error("invalid_acceptance_assertion", "semantic requirements require stable terms")
    all_of = _required_terms(raw, "all_of")
    any_of = _required_terms(raw, "any_of")
    if not all_of and not any_of:
        raise _contract_error("invalid_acceptance_assertion", "semantic requirements require stable terms")
    return f"{prefix}-{requirement_id}", "semantic_requirements", all_of, any_of


def _public_requirement_id(value: object) -> bool:
    return _trimmed_text(value) and _public_identity(cast(str, value))


def _nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _required_terms(raw: dict[object, object], field: str) -> tuple[str, ...]:
    if field not in raw:
        return ()
    terms = raw[field]
    if not isinstance(terms, (list, tuple)) or not terms or not all(map(_nonempty_text, terms)):
        raise _contract_error("invalid_acceptance_assertion", "semantic requirements require stable terms")
    return tuple(terms)


def _is_direct_category(value: str) -> TypeGuard[Literal["happy", "pressure", "regression"]]:
    return value in {"happy", "pressure", "regression"}


def _category(value: object) -> Literal["happy", "pressure", "boundary", "regression"]:
    """Map supported package categories onto the evaluation-v2 contract."""
    if not isinstance(value, str):
        raise ContractError(code="invalid_selected_case", message="selected case category must be text")
    if _is_direct_category(value):
        return value
    if value in {"boundary", "edge", "negative"}:
        return "boundary"
    raise ContractError(code="invalid_selected_case", message="selected case category is unsupported")


def _check_contract_digest(definition: SelectedCaseDefinition) -> str:
    return canonical_json_sha256(
        {
            "semantic": definition.semantic_assertions,
            "deterministic": definition.deterministic_assertions,
            "forbidden_commands": definition.scenario_set.cases[0].forbidden_commands,
        }
    )
