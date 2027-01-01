"""One plan, identical inputs at each supported boundary."""

from __future__ import annotations

import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_installation_planning import _package_receipt, _plan, _registry_receipt
from test_lifecycle_contracts import _entry, _planned_payload
from test_runtime_execution_evidence import _installation

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.lifecycle import InstallPlan, RuntimeLock

_IDS = (
    "plan_id",
    "package_receipt_id",
    "registry_preparation_receipt_id",
    "registry_input_receipt_id",
    "proposed_entry.package_receipt_id",
    "proposed_entry.registry_preparation_receipt_id",
)


def _padded(path: str, template: str) -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(json.dumps(_planned_payload()))
    Draft202012Validator(SchemaRegistry().load("install-plan.v1")).validate(raw)
    child, _, key = path.rpartition(".")
    fields: Any = raw[child] if child else raw
    fields[key] = template.format(fields[key])
    return raw


@pytest.mark.parametrize("path", _IDS)
@pytest.mark.parametrize("template", [" {}", "{} ", "{}\n", "\t{}", "{}\r\n", "{}\u00a0"])
def test_exact_id_at_each_boundary(path: str, template: str) -> None:
    raw = _padded(path, template)
    with pytest.raises(ValidationError):
        InstallPlan.model_validate(raw)
    with pytest.raises(ValidationError):
        InstallPlan.model_validate_json(json.dumps(raw))
    _reject_wire("install-plan.v1", raw, path.split(".")[0])


def _reject_wire(name: str, raw: dict[str, Any], field: str) -> None:
    registry = SchemaRegistry()
    errors = Draft202012Validator(registry.load(name)).iter_errors(raw)
    assert any(error.path and error.path[0] == field for error in errors)
    with pytest.raises(ContractError):
        registry.validate(name, raw)


@pytest.mark.parametrize("path", ["version", "proposed_entry.version"])
def test_display_versions_still_normalize(path: str) -> None:
    raw = _padded(path, " {}\n")
    assert InstallPlan.model_validate_json(json.dumps(raw)) == InstallPlan.model_validate(_planned_payload())
    SchemaRegistry().validate("install-plan.v1", raw)


@pytest.mark.parametrize("key", ["package_receipt_id", "registry_preparation_receipt_id"])
def test_lock_revalidates_copied_entry(key: str) -> None:
    entry = _entry()
    changed = entry.model_copy(update={key: getattr(entry, key) + "\n"})
    lock = RuntimeLock(entries=(entry,)).model_copy(update={"entries": (changed,)})
    with pytest.raises(ValidationError):
        RuntimeLock.model_validate(lock)
    _reject_wire("runtime-lock.v1", lock.model_dump(mode="json"), "entries")


def test_plan_inputs_are_checked_before_receipt_normalization() -> None:
    package = _package_receipt()
    registry = _registry_receipt(package)
    assert _plan(package, registry, RuntimeLock()).status == "planned"
    with pytest.raises(ValueError, match="padding"):
        _plan(package.model_copy(update={"receipt_id": package.receipt_id + "\n"}), registry, RuntimeLock())
    for key in ("receipt_id", "input_receipt_id"):
        changed = registry.model_copy(update={key: " " + getattr(registry, key)})
        with pytest.raises(ValueError, match="padding"):
            _plan(package, changed, RuntimeLock())


def test_execution_rejects_a_padded_plan_on_either_side() -> None:
    plan = InstallPlan.model_validate(_planned_payload())
    result = _installation(plan)
    result.validate_against_install_plan(plan)
    padded = {"plan_id": plan.plan_id + "\n"}
    with pytest.raises(ValidationError):
        result.validate_against_install_plan(plan.model_copy(update=padded))
    with pytest.raises(ValidationError):
        type(result).model_validate(result.model_copy(update=padded))
    _reject_wire("installation-result.v1", {**result.model_dump(mode="json"), **padded}, "plan_id")


@pytest.mark.parametrize(
    "name",
    [
        "installation-result.v1",
        "discovery-observation.v1",
        "activation-observation.v1",
        "rollback-journal.v1",
        "rollback-outcome.v1",
        "runtime-outcome.v1",
    ],
)
def test_execution_schema_plan_reference(name: str) -> None:
    schema = SchemaRegistry().load(name)
    reference = Draft202012Validator(schema["properties"]["plan_id"])
    reference.validate("install-plan-123")
    assert not reference.is_valid("install-plan-123\n")
