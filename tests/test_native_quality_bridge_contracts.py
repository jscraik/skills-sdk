"""Native quality evidence and supplied receipt validation boundaries."""

from __future__ import annotations

import asyncio
from collections import UserDict
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from jsonschema import ValidationError as SchemaValidationError
from pydantic import ValidationError
from test_native_quality_bridge import _assess_native_quality, _fixture
from test_quality_workflow import _assessment

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.quality_workflow import check_local_quality
from skills_sdk.models.native_quality import (
    NativeLocalCheckRequest,
    NativeLocalCheckResult,
    NativeScorerCalibrationReceipt,
)
from skills_sdk.models.observed_calibration import (
    HeldOutCalibrationProbe,
    NativeCalibrationPlan,
    NativeCalibrationReceipt,
)
from tests.installed_observed_calibration_smoke import _fixture_instance


class _ForeignProbe(HeldOutCalibrationProbe):
    pass


@pytest.mark.parametrize("mapping", [dict, MappingProxyType])
def test_native_audit_rejects_receipt_subclass_in_mappings(tmp_path: Path, mapping: type) -> None:
    class UntrustedReceipt(NativeCalibrationReceipt):
        pass

    package, request, observed = _fixture(tmp_path)
    payload = {**request, "calibration": observed}
    assert asyncio.run(check_local_quality(package, mapping(payload), assessment=_assessment(package))).status == (
        "local_checks_passed"
    )
    payload["calibration"] = UntrustedReceipt.model_validate(observed.model_dump())
    result = asyncio.run(check_local_quality(package, mapping(payload)))
    assert result.blocked_stage == "request"
    assert not result.stages


def test_native_summary_and_result_reject_forged_bindings(tmp_path: Path) -> None:
    package, request, observed = _fixture(tmp_path)
    passed = _assess_native_quality(package, request, observed)
    summary = passed.stages[-2].receipt
    from skills_sdk.models.native_quality import NativeScorerCalibrationReceipt

    for field, value in (("example_count", 7), ("prompt_version", "a" * 64), ("execution_performed", 0)):
        with pytest.raises(ValidationError):
            NativeScorerCalibrationReceipt.model_validate(summary.model_copy(update={field: value}))
    raw = passed.model_dump(mode="json")
    raw["request"]["calibration_plan"]["assertion_contract_sha256"] = "a" * 64
    with pytest.raises(ValidationError):
        NativeLocalCheckResult.model_validate(raw)


def test_native_schemas_and_semantic_registry(tmp_path: Path) -> None:
    package, request, observed = _fixture(tmp_path)
    passed = _assess_native_quality(package, request, observed)
    registry = SchemaRegistry()
    _assert_native_schema_examples(passed, registry)
    raw = passed.model_dump(mode="json")
    raw["stages"][-2]["receipt"]["prompt_version"] = "a" * 64
    with pytest.raises(ContractError):
        registry.validate("native-local-check.v1", raw)
    with pytest.raises(ValidationError):
        NativeLocalCheckRequest.model_validate({**request, "promotion_authorized": True})


def test_native_request_schema_version_is_required(tmp_path: Path) -> None:
    package, request, observed = _fixture(tmp_path)
    result = _assess_native_quality(package, request, observed)
    assert result.status == "local_checks_passed"
    raw = result.model_dump(mode="json")
    del raw["request"]["schema_version"]
    _reject_versionless_request_wire(raw)
    with pytest.raises(ValidationError, match="schema_version"):
        NativeLocalCheckRequest.model_validate(raw["request"])
    invalid = asyncio.run(check_local_quality(package, raw["request"]))
    assert invalid.blocked_stage == "request"


@pytest.mark.parametrize("blocked", [False, True])
def test_native_result_retains_the_selected_observation(tmp_path: Path, blocked: bool) -> None:
    package, request, observed = _fixture(tmp_path)
    if blocked:
        request["calibration_plan"]["assertion_contract_sha256"] = "a" * 64
    result = _assess_native_quality(package, request, observed)
    if blocked:
        assert result.blocked_stage == "scorer-calibration"
        assert _fixture_instance(result.stages[-1].receipt, NativeScorerCalibrationReceipt).observation == observed
        assert NativeLocalCheckResult.model_validate_json(result.model_dump_json()) == result
    else:
        assert result.status == "local_checks_passed"
    raw = result.model_dump(mode="json")
    raw["request"]["calibration"]["results"][0]["judge_result_sha256"] = "a" * 64
    with pytest.raises(ValidationError, match="exact selected calibration observation"):
        NativeLocalCheckResult.model_validate(raw)


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("slot", ["calibration_plan", "calibration"])
@pytest.mark.parametrize("defect", ["subclass", "unknown", "mapping"])
def test_mixed_calibration_members_reject_before_normalisation(
    tmp_path: Path, wrapped: bool, slot: str, defect: str
) -> None:
    package, request, observed = _fixture(tmp_path)
    request["calibration"] = observed.model_dump(mode="python")
    plan = request[slot] if slot == "calibration_plan" else request[slot]["plan"]
    plan["probes"] = list(plan["probes"])
    valid_probe = plan["probes"][0]
    plan["probes"][0] = _invalid_probe(valid_probe, defect)
    payload = UserDict(request) if wrapped else request
    _reject_mixed_probe(package, plan, payload)
    plan["probes"][0] = HeldOutCalibrationProbe.model_validate(valid_probe)
    recovered = asyncio.run(check_local_quality(package, payload, assessment=_assessment(package)))
    assert recovered.status == "local_checks_passed"


def test_calibration_audit_deduplicates_shared_subtrees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.models import native_quality

    _, request, _ = _fixture(tmp_path)
    shared = request["calibration_plan"]
    original = native_quality._audit_copied_members
    calls = []

    def count_audit(value: object) -> None:
        calls.append(id(value))
        original(value)

    monkeypatch.setattr(native_quality, "_audit_copied_members", count_audit)
    native_quality._native_quality_input([{"calibration": shared} for _ in range(100)])
    assert calls == [id(shared)]


def _assert_native_schema_examples(passed: NativeLocalCheckResult, registry: SchemaRegistry) -> None:
    values = [
        ("native-local-check-request.v1", passed.request),
        ("native-local-check.v1", passed),
        ("native-scorer-quality.v1", passed.stages[-3].receipt),
        ("native-scorer-calibration.v1", passed.stages[-2].receipt),
    ]
    for name, value in values:
        assert value is not None
        payload = value.model_dump(mode="json")
        Draft202012Validator(registry.load(name)).validate(payload)
        registry.validate(name, payload)


def _reject_versionless_request_wire(raw: dict[str, Any]) -> None:
    registry = SchemaRegistry()
    for name, payload in (("native-local-check-request.v1", raw["request"]), ("native-local-check.v1", raw)):
        with pytest.raises(SchemaValidationError) as failure:
            Draft202012Validator(registry.load(name)).validate(payload)
        assert any(
            error.validator == "required" and error.message == "'schema_version' is a required property"
            for error in (failure.value, *failure.value.context)
        )
        with pytest.raises(ContractError):
            registry.validate(name, payload)


def _invalid_probe(valid_probe: dict[str, Any], defect: str) -> object:
    if defect == "subclass":
        return _ForeignProbe.model_validate(valid_probe)
    if defect == "unknown":
        return HeldOutCalibrationProbe.model_validate(valid_probe).model_copy(update={"hidden": True})
    return UserDict(valid_probe)


def _reject_mixed_probe(package: Path, plan: dict[str, Any], payload: dict | UserDict) -> None:
    with pytest.raises(ValidationError):
        NativeCalibrationPlan.model_validate(plan)
    with pytest.raises(ValidationError):
        NativeLocalCheckRequest.model_validate(payload)
    rejected = asyncio.run(check_local_quality(package, payload))
    assert rejected.blocked_stage == "request" and not rejected.stages
