"""Check explicit profile input, calibration, and matched CLI execution with offline fixtures."""

import asyncio
import json
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_codex_profile_binding import _CLOUD, _profile_plan
from test_codex_profile_invocation import _CONFIGURED, _judge_input, _request_for
from test_matched_calibration import _dimensions
from test_matched_comparison import _judgment
from test_matched_execution import _matched
from test_matched_offline_cli import _mode_plan, _pairs, _variant

from skills_sdk.cli.main import main
from skills_sdk.cli.matched_offline import _batch, _FixtureJudge, _FixtureProvider
from skills_sdk.cli.matched_profiles import (
    _profile_batch,
    _profile_calibration,
    _profile_selection,
    _ProfileFixtureDriver,
)
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import DimensionalJudgeInput, execute_matched_lane, prepare_matched_cloud_handoff
from skills_sdk.evaluation.matched_admission import MatchedTrialAdapters
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution, CalibrationTrialAdapters
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.matched_handoff import MatchedCloudExecutionReceipt
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers import execute_provider_call
from skills_sdk.providers._codex_profile_adapter import _CodexProfiledAdapterBase
from skills_sdk.providers.codex_profiles import CodexProfileSource, compile_codex_profile, describe_codex_profile


def _profiles(plan: object, source: CodexProfileSource = _CONFIGURED) -> dict:
    raw = {
        "name": source.name,
        "profile_toml": source.profile_bytes.decode(),
        "provider_toml": source.provider_bytes.decode() if source.provider_bytes is not None else None,
        "catalogue_json": source.catalogue_bytes.decode() if source.catalogue_bytes is not None else None,
        "defaults_toml": source.defaults_bytes.decode() if source.defaults_bytes is not None else None,
    }
    return {
        role: dict(raw, configuration_sha256=compile_codex_profile(plan, source, role).configuration_sha256)
        for role in ("generator", "judge")
    }


def test_cli_profile_selection_applies_settings_to_fresh_fixture_adapters() -> None:
    plan = _profile_plan(_CONFIGURED)
    selection = _profile_selection(plan, _profiles(plan))
    original = _trial_adapters(plan)
    first, second = selection.trial(original), selection.trial(original)
    assert first.provider is not second.provider and first.judge is not second.judge
    outcome = asyncio.run(execute_provider_call(_request_for(first.provider), None, first.provider))
    assert outcome.public_result.status == "completed" and outcome.complete_text == "controlled answer"
    assert isinstance(original.judge, _FixtureJudge)
    judgment = original.judge.judgment
    inputs = DimensionalJudgeInput(_judge_input(judgment), plan.rubric)
    assert asyncio.run(first.judge.judge(inputs)) == judgment


def _trial_adapters(plan: MatchedComparisonPlan) -> MatchedTrialAdapters:
    lane = plan.lanes[0]
    descriptor = TextProviderAdapterDescriptor(provider=lane.generator, mode="complete")
    provider = _FixtureProvider(
        descriptor, lane.generator_parameters, "controlled answer", ("evidence/profile-fixture.json",)
    )
    parameters = lane.judge_parameters
    assert isinstance(parameters, ScorerJudgeParameters)
    judge = _FixtureJudge(lane.judge, parameters, _judgment(plan, "baseline", 4.0))
    return MatchedTrialAdapters(provider, judge)


@pytest.mark.parametrize("fault", ["digest", "lane", "unknown", "missing", "type"])
def test_invalid_profile_cli_inputs_reject_before_allocation_and_recover(fault: str) -> None:
    plan = _profile_plan(_CONFIGURED)
    valid = _profiles(plan)
    raw = deepcopy(valid)
    _corrupt_profile_args(raw, fault)
    with pytest.raises((ValueError, ContractError)):
        _profile_selection(plan, raw)
    assert _profile_selection(plan, valid).plan == plan


def _corrupt_profile_args(raw: dict, fault: str) -> None:
    if fault == "digest":
        raw["judge"]["configuration_sha256"] = "0" * 64
    elif fault == "lane":
        raw["judge"]["name"] = "oss-cloud.config.toml"
    elif fault == "unknown":
        raw["generator"]["home"] = "/unavailable"
    elif fault == "missing":
        del raw["generator"]["profile_toml"]
    else:
        raw["generator"]["profile_toml"] = []


def test_calibration_profile_wrapping_preserves_fresh_trial_ownership(tmp_path: Path) -> None:
    plan = _profile_plan(_CONFIGURED)
    frame = _calibration_frame(tmp_path, plan)
    wrapped = _profile_calibration((frame,), plan, _profiles(plan))[0]
    assert wrapped.provider is not wrapped.trial_adapters[0].provider
    assert wrapped.judge is not wrapped.trial_adapters[0].judge
    assert _wrapped_delegate(wrapped.provider) is frame.provider
    assert _wrapped_delegate(wrapped.trial_adapters[0].provider) is frame.trial_adapters[0].provider
    aliased = replace(frame, trial_adapters=(CalibrationTrialAdapters(frame.provider, frame.judge),))
    with pytest.raises(ValueError, match="independently owned"):
        _profile_calibration((aliased,), plan, _profiles(plan))
    assert len(_profile_calibration((frame,), plan, _profiles(plan))) == 1


def _wrapped_delegate(adapter: object) -> object:
    assert isinstance(adapter, _CodexProfiledAdapterBase)
    driver = adapter.driver
    assert isinstance(driver, _ProfileFixtureDriver)
    return driver.delegate


def _calibration_frame(root: Path, plan: MatchedComparisonPlan) -> CalibrationProbeExecution:
    _, probes, _ = _dimensions(root)
    trial = _trial_adapters(plan)
    assert isinstance(trial.provider, _FixtureProvider) and isinstance(trial.judge, _FixtureJudge)
    fresh = CalibrationTrialAdapters(replace(trial.provider), replace(trial.judge))
    return replace(probes[0], provider=trial.provider, judge=trial.judge, trial_adapters=(fresh,))


_JsonPayload = dict[str, Any]


def _cli_outputs(
    command: str, path: Path, capsys: pytest.CaptureFixture[str], cases: tuple[tuple[_JsonPayload, int], ...]
) -> Iterator[tuple[int, str]]:
    args = ["eval", command, "--input", str(path), "--adapter-mode", "supplied-offline", "--json"]
    for data, status in cases:
        path.write_text(json.dumps(data))
        assert main(args) == status
        yield status, capsys.readouterr().out


def test_profile_calibration_cli_rejects_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_plan = _profile_plan(_CONFIGURED)
    trials = profile_plan.lanes[0].judge_parameters.trial_count
    payload = _calibration_payload(tmp_path, profile_plan)
    calls = _record_calibration_calls(monkeypatch)
    cases = (*_invalid_calibration_cases(payload), (payload, 0))
    for status, output in _cli_outputs("matched-calibration", tmp_path / "profile-calibration.json", capsys, cases):
        _assert_calibration_case(output, status, len(calls), trials)


def _calibration_payload(root: Path, profile_plan: MatchedComparisonPlan) -> _JsonPayload:
    lane = profile_plan.lanes[0]
    plan, frames, _ = _dimensions(root, trials=lane.judge_parameters.trial_count, provider_identity=lane.judge)
    return {
        "plan": plan.model_dump(mode="json"),
        "rubric": profile_plan.rubric.model_dump(mode="json"),
        "executions": [_variant(frame, profile_plan.rubric) for frame in frames],
        "profile_plan": profile_plan.model_dump(mode="json"),
        "profiles": _profiles(profile_plan),
    }


def _record_calibration_calls(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    calls: list[object] = []
    original = _FixtureJudge.judge

    async def observe(self: _FixtureJudge, inputs: Any) -> object:
        assert "expected_label" not in inputs.__dataclass_fields__
        assert "expected_label" not in str(inputs.selected.request.model_dump(mode="json"))
        calls.append(inputs)
        return await original(self, inputs)

    monkeypatch.setattr(_FixtureJudge, "judge", observe)
    return calls


def _invalid_calibration_cases(payload: _JsonPayload) -> tuple[tuple[_JsonPayload, int], ...]:
    rejected = deepcopy(payload)
    rejected["profiles"]["judge"]["configuration_sha256"] = "0" * 64
    mismatched = deepcopy(payload)
    mismatched["executions"][0]["judge"]["parameters"]["temperature"] = 0.5
    missing_plan = deepcopy(payload)
    del missing_plan["profile_plan"]
    return (rejected, 2), (mismatched, 2), (missing_plan, 2)


def _assert_calibration_case(output: str, status: int, call_count: int, trials: int) -> None:
    receipt = json.loads(output)
    SchemaRegistry().validate("matched-calibration.v1", receipt)
    if status:
        assert call_count == 0
        return
    assert call_count == 6 * trials
    assert receipt["status"] == "pass"
    assert not receipt["external_authenticity_verified"]


@pytest.mark.parametrize("mode", ["complete", "stream"])
def test_profile_local_cli_rejects_wrong_configuration_then_runs_ten_cases(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    plan, payload = _local_cli_payload(tmp_path, mode)
    invalid = deepcopy(payload)
    invalid["profiles"]["judge"]["configuration_sha256"] = "0" * 64
    cases = (invalid, 2), (payload, 0)
    for status, output in _cli_outputs("matched-local", tmp_path / "profile-execution.json", capsys, cases):
        _assert_local_cli_case(output, status, plan)


def _local_cli_payload(root: Path, mode: str) -> tuple[MatchedComparisonPlan, _JsonPayload]:
    identity = describe_codex_profile(_CONFIGURED, model_revision="fixture-v1")
    plan, calibrations, batch, _ = _matched(root, provider_identity=identity)
    plan = _mode_plan(plan, mode, "local")
    assert plan.lanes[0].generator.adapter_version_or_digest == identity.adapter_version_or_digest
    return plan, {
        "plan": plan.model_dump(mode="json"),
        "calibrations": [item.model_dump(mode="json") for item in calibrations],
        "executions": _pairs(batch, plan.rubric, mode),
        "profiles": _profiles(plan),
    }


def _assert_local_cli_case(output: str, status: int, plan: MatchedComparisonPlan) -> None:
    receipt = MatchedExecutionReceipt.model_validate_json(output)
    assert receipt.provider_invocation_count == receipt.judge_invocation_count == (0 if status else 40)
    if not status:
        assert receipt.plan == plan
        assert len(receipt.plan.case_bindings) == 10
        assert receipt.external_authenticity_verified is False


_CLOUD_DEFAULTS = b"""approval_policy = "never"
approvals_reviewer = "user"
default_permissions = "read-only"
model_reasoning_summary = "none"
model_reasoning_effort = "low"
web_search = "disabled"
hide_agent_reasoning = true
"""


def test_profile_cloud_cli_rejects_drift_then_retains_local_winner(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local = _completed_local_profile(tmp_path / "local")
    payload = _cloud_cli_payload(tmp_path / "cloud", local)
    invalid = deepcopy(payload)
    invalid["profiles"]["generator"]["profile_toml"] += "\n"
    cases = (invalid, 2), (payload, 0)
    for status, output in _cli_outputs("matched-cloud", tmp_path / "profile-cloud.json", capsys, cases):
        _assert_cloud_cli_case(output, status, local)


def _completed_local_profile(root: Path) -> MatchedExecutionReceipt:
    root.mkdir()
    identity = describe_codex_profile(_CONFIGURED, model_revision="fixture-v1")
    plan, calibration, batch, _ = _matched(root, provider_identity=identity)
    fixtures = _pairs(batch, plan.rubric)
    profiled = _profile_batch(_batch(fixtures), plan, _profiles(plan))
    receipt = asyncio.run(execute_matched_lane(plan, "local", calibration, profiled))
    assert receipt.status == "completed"
    return receipt


def _cloud_cli_payload(root: Path, local: MatchedExecutionReceipt) -> _JsonPayload:
    root.mkdir()
    source = CodexProfileSource("oss-cloud.config.toml", _CLOUD, defaults_bytes=_CLOUD_DEFAULTS)
    identity = describe_codex_profile(source, model_revision="fixture-v1")
    plan, calibration, batch, _ = _matched(root, variants=(4.5, 5.0, "cloud"), provider_identity=identity)
    handoff = prepare_matched_cloud_handoff(local, plan)
    assert local.plan is not None
    assert handoff.cloud_plan is not None
    assert handoff.status == "ready" and handoff.cloud_plan.baseline == local.plan.candidate
    return {
        "handoff": handoff.model_dump(mode="json"),
        "calibrations": [item.model_dump(mode="json") for item in calibration],
        "executions": _pairs(batch, plan.rubric),
        "profiles": _profiles(plan, source),
    }


def _assert_cloud_cli_case(output: str, status: int, local: MatchedExecutionReceipt) -> None:
    receipt = MatchedCloudExecutionReceipt.model_validate_json(output)
    assert receipt.execution.provider_invocation_count == (0 if status else 40)
    if not status:
        source = CodexProfileSource("oss-cloud.config.toml", _CLOUD, defaults_bytes=_CLOUD_DEFAULTS)
        assert local.plan is not None
        assert receipt.execution.plan is not None
        assert receipt.execution.plan.baseline == local.plan.candidate
        assert receipt.execution.lane == "cloud"
        assert receipt.execution.plan is not None
        assert len(receipt.execution.plan.case_bindings) == 10
        assert receipt.execution.plan is not None
        assert receipt.execution.plan.lanes[1].generator == describe_codex_profile(source, model_revision="fixture-v1")
