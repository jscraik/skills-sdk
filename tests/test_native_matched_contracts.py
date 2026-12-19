"""Exercise native matched evidence joins, receipts and schema admission."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_matched_comparison import _plan
from test_native_matched_calibration import _judge_identity_digest, _native_identity, _native_pair, _pair_judgment

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_native_matched_pair
from skills_sdk.models import (
    CodexNativeJudgeParameters,
    NativeMatchedCalibrationReceipt,
    NativeMatchedComparisonPlan,
    NativeMatchedLaneSpec,
    NativeMatchedPairAssessment,
    NativeMatchedVariantCalibrationBundle,
)
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_ingress import _canonical_matched_input
from skills_sdk.models.provider import ProviderIdentityV2

type _NativePairFixture = tuple[
    NativeMatchedComparisonPlan, tuple[NativeMatchedVariantCalibrationBundle, NativeMatchedVariantCalibrationBundle]
]


def test_native_supplied_consumer_requires_both_exact_bundles(tmp_path: Path) -> None:
    plan, bundles = _native_pair(tmp_path)
    left, right = _pair_judgment(plan, "baseline", 2.5), _pair_judgment(plan, "candidate", 4.0)
    result = assess_native_matched_pair(plan, "local", bundles, left, right)
    assert result.status == "assessed" and result.decision == "candidate", result
    assert not result.execution_performed and not result.promotion_authorized
    assert NativeMatchedPairAssessment.model_validate_json(result.model_dump_json()) == result
    assert assess_native_matched_pair(plan, "local", bundles[:1], left, right).status == "blocked"
    assert assess_native_matched_pair(plan, "local", bundles[::-1], left, right).status == "blocked"
    assert assess_native_matched_pair(plan, "local", bundles, left, right).status == "assessed"
    with pytest.raises(ValidationError):
        MatchedComparisonPlan.model_validate(plan)


@pytest.fixture(scope="module")
def native_pair_fixture(tmp_path_factory: pytest.TempPathFactory) -> _NativePairFixture:
    return _native_pair(tmp_path_factory.mktemp("native-pair"))


@pytest.mark.parametrize("change", ["candidate", "modes", "targets", "settings", "child", "extra"])
def test_reconstructed_bundle_binding_rejects_and_recovers(
    native_pair_fixture: _NativePairFixture, change: str
) -> None:
    """Reconstruct missing bundle-neighbour coverage; original bytes unavailable."""
    plan, bundles = native_pair_fixture
    raw = bundles[1].model_dump(mode="json")
    _alter_bundle(raw, change)
    assert _assess_pair(plan, (bundles[0], raw)).status == "blocked"
    assert _assess_pair(plan, bundles).status == "assessed"


@pytest.mark.parametrize("change", ["modes", "candidate"])
def test_reconstructed_rebound_bundle_still_requires_exact_capture(
    native_pair_fixture: _NativePairFixture, change: str
) -> None:
    """Reach the capture join after rebinding the superficial bundle digest."""
    plan, bundles = native_pair_fixture
    raw = bundles[1].model_dump(mode="json")
    _alter_bundle(raw, change)
    altered = NativeMatchedVariantCalibrationBundle.model_validate(raw)
    rebound = plan.model_dump(mode="json")
    for lane in rebound["lanes"]:
        lane["candidate_calibration_sha256"] = canonical_json_sha256(altered.model_dump(mode="json"))
    parsed = NativeMatchedComparisonPlan.model_validate(rebound)
    assert _assess_pair(parsed, (bundles[0], altered)).status == "blocked"
    assert _assess_pair(plan, bundles).status == "assessed"


@pytest.mark.parametrize("change", ["trials", "case_count", "rubric", "settings", "digest", "dimensions"])
def test_native_plan_and_supplied_evidence_boundaries(native_pair_fixture: _NativePairFixture, change: str) -> None:
    plan, bundles = native_pair_fixture
    raw = plan.model_dump(mode="json")
    left, right = _pair_judgment(plan, "baseline", 2.5), _pair_judgment(plan, "candidate", 4.0)
    if change == "dimensions":
        first = right.dimensions[0].model_copy(update={"score": 3.9})
        right = right.model_copy(update={"dimensions": (first, *right.dimensions[1:])})
    else:
        _change_native_plan(raw, change)
    assert assess_native_matched_pair(raw, "local", bundles, left, right).status == "blocked"


def test_native_ingress_rejects_forgery_cycles_and_coercion(native_pair_fixture: _NativePairFixture) -> None:
    plan, bundles = native_pair_fixture
    source = bundles[0].targets[0].receipt
    _reject_altered_judgments(source)
    for value in (0, "false", True):
        with pytest.raises(ValidationError):
            NativeMatchedCalibrationReceipt.model_validate(source.model_copy(update={"promotion_authorized": value}))
    with pytest.raises(ValidationError):
        NativeMatchedCalibrationReceipt.model_validate(source.calibration)
    assert NativeMatchedComparisonPlan.model_validate(plan) == plan


def test_native_public_packaged_schemas_and_semantics(native_pair_fixture: _NativePairFixture) -> None:
    plan, bundles = native_pair_fixture
    left, right = _pair_judgment(plan, "baseline", 2.5), _pair_judgment(plan, "candidate", 4.0)
    result = assess_native_matched_pair(plan, "local", bundles, left, right)
    for artifact in (plan, bundles[0], bundles[0].targets[0].receipt, result):
        name = artifact.schema_version.replace("/", ".")
        SchemaRegistry().validate(name, artifact.model_dump(mode="json"))
        assert type(artifact).model_validate_json(artifact.model_dump_json()) == artifact


def test_native_ingress_graph_does_not_expand_numeric_ingress() -> None:
    parameters, _identity = _native_identity(_plan().rubric)
    with pytest.raises(ValueError, match="canonical"):
        _canonical_matched_input(parameters)
    assert _canonical_matched_input(parameters, native=True) == parameters.model_dump(mode="json")
    raw = {"apps": "ordinary caller data", "plugins": 3, "ephemeral": "text"}
    assert _canonical_matched_input(raw) == raw
    with pytest.raises(ValueError, match="Boolean"):
        _canonical_matched_input(raw, native=True)


def _native_parameters(lane: NativeMatchedLaneSpec) -> CodexNativeJudgeParameters:
    parameters = lane.judge_parameters
    assert isinstance(parameters, CodexNativeJudgeParameters)
    return parameters


def _with_native_mcp_names(
    plan: NativeMatchedComparisonPlan, names: tuple[str, ...], form: str, index: int
) -> tuple[object, object]:
    original = plan.lanes[index]
    parameters = _native_parameters(original).model_copy(update={"disabled_mcp_servers": names})
    identity = original.judge.model_copy(
        update={"adapter_version_or_digest": _judge_identity_digest(parameters, plan.rubric)}
    )
    if form == "copied":
        lane = original.model_copy(update={"judge_parameters": parameters, "judge": identity})
        lanes = list(plan.lanes)
        lanes[index] = lane
        return plan.model_copy(update={"lanes": tuple(lanes)}), lane
    return _raw_plan_with_mcp(plan, index, parameters, identity, form)


@pytest.mark.parametrize("form", ["raw", "typed", "copied"])
@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("name", ["sk-fixture-not-a-secret", "ghp_fixture_not_a_secret", "AKIA_fixture_not_a_secret"])
def test_private_mcp_names_cannot_reach_native_plan_or_blocked_receipt(
    native_pair_fixture: _NativePairFixture, form: str, index: int, name: str
) -> None:
    plan, bundles = native_pair_fixture
    malformed, lane = _with_native_mcp_names(plan, (name,), form, index)
    rejected = assess_native_matched_pair(malformed, "local", bundles, {}, {})
    assert rejected.status == "blocked" and rejected.plan is None
    assert name not in rejected.model_dump_json()
    assert NativeMatchedPairAssessment.model_validate_json(rejected.model_dump_json()) == rejected
    _reject_nonpublic_mcp_models(lane, malformed, rejected)
    if form == "raw":
        _reject_nonpublic_mcp_wire(malformed, rejected)
    assert NativeMatchedComparisonPlan.model_validate(plan) == plan


@pytest.mark.parametrize("form", ["raw", "typed", "copied"])
def test_public_mcp_names_remain_valid_in_native_plan_and_blocked_receipt(
    native_pair_fixture: _NativePairFixture, form: str
) -> None:
    plan, bundles = native_pair_fixture
    supplied, lane = _with_native_mcp_names(plan, ("filesystem", "github", "project_tools"), form, 1)
    parsed = NativeMatchedComparisonPlan.model_validate(supplied)
    assert NativeMatchedLaneSpec.model_validate(lane) == parsed.lanes[1]
    assert NativeMatchedComparisonPlan.model_validate_json(parsed.model_dump_json()) == parsed
    rejected = assess_native_matched_pair(supplied, "local", bundles, {}, {})
    assert rejected.status == "blocked" and rejected.plan == parsed
    assert NativeMatchedPairAssessment.model_validate_json(rejected.model_dump_json()) == rejected


def _alter_bundle(raw: dict[str, Any], change: str) -> None:
    if change == "targets":
        raw["targets"] = []
        return
    edits = {
        "candidate": (raw["plugin_candidate"], "source_revision", "f" * 40),
        "modes": (raw, "mode_manifest_sha256", "f" * 64),
        "settings": (raw["judge_parameters"], "timeout_seconds", 31),
        "child": (raw["targets"][0]["child_candidate"], "content_sha256", "f" * 64),
        "extra": (raw, "unknown", "must not disappear"),
    }
    target, key, value = edits[change]
    target[key] = value


def _assess_pair(plan: NativeMatchedComparisonPlan, bundles: tuple[Any, ...]) -> NativeMatchedPairAssessment:
    left = _pair_judgment(plan, "baseline", 2.5)
    right = _pair_judgment(plan, "candidate", 4.0)
    return assess_native_matched_pair(plan, "local", bundles, left, right)


def _change_native_plan(raw: dict[str, Any], change: str) -> None:
    if change == "case_count":
        raw["case_bindings"].pop()
        return
    lane = raw["lanes"][0]
    edits = {
        "trials": (lane["generator_parameters"], "trial_count", 1),
        "rubric": (raw["rubric"]["dimensions"][0], "criterion", "Changed rubric."),
        "settings": (lane["judge_parameters"], "timeout_seconds", 31),
        "digest": (lane, "baseline_calibration_sha256", "0" * 64),
    }
    target, key, value = edits[change]
    target[key] = value


def _reject_altered_judgments(source: NativeMatchedCalibrationReceipt) -> None:
    cycle: list[object] = []
    cycle.append(cycle)
    forged = source.judgments[0].model_copy(update={"unknown": "must not disappear"})
    for malformed in (cycle, list(range(65537)), (forged, *source.judgments[1:])):
        with pytest.raises(ValidationError):
            NativeMatchedCalibrationReceipt.model_validate(source.model_copy(update={"judgments": malformed}))


def _raw_plan_with_mcp(
    plan: NativeMatchedComparisonPlan,
    index: int,
    parameters: CodexNativeJudgeParameters,
    identity: ProviderIdentityV2,
    form: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    raw = plan.model_dump(mode="json")
    lane = raw["lanes"][index]
    lane.update(judge_parameters=parameters.model_dump(mode="json"), judge=identity.model_dump(mode="json"))
    if form == "typed":
        lane["judge_parameters"] = CodexNativeJudgeParameters.model_validate(lane["judge_parameters"])
        lane["judge"] = ProviderIdentityV2.model_validate(lane["judge"])
    return raw, lane


def _reject_nonpublic_mcp_models(lane: object, malformed: object, rejected: NativeMatchedPairAssessment) -> None:
    with pytest.raises(ValidationError, match="MCP names must be public identities"):
        NativeMatchedLaneSpec.model_validate(lane)
    with pytest.raises(ValidationError, match="MCP names must be public identities"):
        NativeMatchedComparisonPlan.model_validate(malformed)
    with pytest.raises(ValidationError, match="MCP names must be public identities"):
        NativeMatchedPairAssessment.model_validate(rejected.model_copy(update={"plan": malformed}))


def _reject_nonpublic_mcp_wire(malformed: object, rejected: NativeMatchedPairAssessment) -> None:
    with pytest.raises(ValidationError, match="MCP names must be public identities"):
        NativeMatchedComparisonPlan.model_validate_json(json.dumps(malformed))
    with pytest.raises(ContractError):
        SchemaRegistry().validate("native-matched-comparison-plan.v1", malformed)
    receipt = rejected.model_dump(mode="json")
    receipt["plan"] = malformed
    with pytest.raises(ContractError):
        SchemaRegistry().validate("native-matched-pair-assessment.v1", receipt)
