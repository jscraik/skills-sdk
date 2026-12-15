"""Executed calibration admission and whole-batch rejection before host access."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from installed_observed_calibration_smoke import _fixture_instance, _invoke_untyped_fixture
from matched_execution_fixtures import MatchedProvider
from test_live_selected_case import _Provider
from test_matched_calibration import DimensionJudge
from test_matched_comparison import _plan
from test_matched_execution import _matched
from test_matched_feedback import _failure
from test_selected_case_evaluation import _safety_for

from skills_sdk.cli.main import main
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import execute_matched_lane, execute_matched_regression
from skills_sdk.evaluation.matched_admission import _require_calibration, preflight_matched_lane
from skills_sdk.evaluation.matched_calibration import execute_matched_calibration
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext, _validated_paths
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution, CalibrationTrialAdapters
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.evaluation.skill_context import prepare_selected_case_context
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_feedback import MatchedRegressionReceipt
from skills_sdk.models.matched_plugin_calibration import MatchedVariantCalibrationBundle
from skills_sdk.models.matched_plugin_scope import MatchedPluginCaseScope
from skills_sdk.models.observed_calibration import ObservedCalibrationPlan, ObservedCalibrationReceipt


def _calibrated(root: Path, count: int = 6) -> tuple[MatchedComparisonPlan, MatchedVariantCalibrationBundle, list[str]]:
    plan, bundles, batch, events = _matched(root)
    bundle = bundles[0]
    if count == 6:
        return plan, bundle, events
    texts = tuple(f"held-out output {index}" for index in range(count))
    observed = _fixture_instance(bundle.targets[0].receipt.calibration, ObservedCalibrationReceipt)
    original = _fixture_instance(observed.plan, ObservedCalibrationPlan)
    calibration = _calibration_plan_with_probes(original, texts)
    executions = _build_probe_frames(batch[0].baseline, calibration, texts, events)
    events.clear()
    receipt = asyncio.run(execute_matched_calibration(calibration, plan.rubric, executions))
    assert receipt.status == "pass" and events.count("dimensional_judge") == 2 * count
    incomplete = bundle.targets[0].model_copy(update={"receipt": receipt, "scorer": calibration.scorer})
    return plan, bundle.model_copy(update={"targets": (incomplete, *bundle.targets[1:])}), events


def _calibration_plan_with_probes(plan: ObservedCalibrationPlan, texts: tuple[str, ...]) -> ObservedCalibrationPlan:
    raw = plan.model_dump(mode="json")
    raw["scorer"]["calibration_probe_ids"] = [f"probe-{index}" for index in range(len(texts))]
    raw["policy"]["minimum_examples"] = len(texts)
    raw["probes"] = [_probe_identity(index, text) for index, text in enumerate(texts)]
    return ObservedCalibrationPlan.model_validate(raw)


def _probe_identity(index: int, text: str) -> dict[str, str]:
    return {
        "probe_id": f"probe-{index}",
        "output_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "expected_label": "pass" if index % 2 == 0 else "fail",
    }


def _build_probe_frames(
    frame: Any, calibration: ObservedCalibrationPlan, texts: tuple[str, ...], events: list[str]
) -> tuple[CalibrationProbeExecution, ...]:
    definition = frame.definition
    payload = prepare_selected_case_context(definition)
    request = frame.request.model_copy(update={"input_sha256": canonical_json_sha256(payload)})
    inputs = SelectedCaseExecutionInput(payload, _safety_for(definition, request))
    judge_context = SimpleNamespace(
        identity=calibration.judge, parameters=calibration.parameters, definition=definition, request=request
    )
    return tuple(_probe_frame(judge_context, inputs, text, index, events) for index, text in enumerate(texts))


def _probe_frame(
    context: SimpleNamespace, inputs: SelectedCaseExecutionInput, text: str, index: int, events: list[str]
) -> CalibrationProbeExecution:
    score = 4.5 if index % 2 == 0 else 0.5
    provider = _Provider(context.request, events, text)
    judge = DimensionJudge(context, score, events, context.parameters)
    repeats = tuple(
        CalibrationTrialAdapters(
            _Provider(context.request, events, text), DimensionJudge(judge, score, events, judge.parameters)
        )
        for _ in range(context.parameters.trial_count - 1)
    )
    return CalibrationProbeExecution(
        context.definition, context.request, inputs, provider, judge, trial_adapters=repeats
    )


def test_observed_calibration_binds_before_matched_execution(tmp_path: Path) -> None:
    plan, receipt, _ = _calibrated(tmp_path)
    _require_calibration(plan, plan.lanes[0], "baseline", receipt)
    target = receipt.targets[0]
    assert target.receipt.calibration is not None
    observed = target.receipt.calibration.model_copy(update={"judge_invocation_count": 0})
    forged_target = target.model_copy(update={"receipt": target.receipt.model_copy(update={"calibration": observed})})
    forged = receipt.model_copy(update={"targets": (forged_target, *receipt.targets[1:])})
    with pytest.raises(ValueError):
        _require_calibration(plan, plan.lanes[0], "baseline", forged)
    _require_calibration(plan, plan.lanes[0], "baseline", receipt)


@pytest.mark.parametrize("change", ["digest", "judge", "settings", "candidate"])
def test_changed_calibration_commitments_reject_and_recover(tmp_path: Path, change: str) -> None:
    plan, receipt, _ = _calibrated(tmp_path)
    raw = plan.model_dump(mode="json")
    _change_calibration_commitment(raw, change)
    changed = MatchedComparisonPlan.model_validate(raw)
    with pytest.raises(ValueError):
        _require_calibration(changed, changed.lanes[0], "baseline", receipt)
    _require_calibration(plan, plan.lanes[0], "baseline", receipt)


def _change_calibration_commitment(raw: dict[str, Any], change: str) -> None:
    lane = raw["lanes"][0]
    if change == "candidate":
        _change_baseline_revision(raw)
        return
    edits = {
        "digest": (lane, "baseline_calibration_sha256", "0" * 64),
        "judge": (lane["judge"], "adapter_version_or_digest", "changed"),
        "settings": (lane["judge_parameters"], "temperature", 0.2),
    }
    target, key, value = edits[change]
    target[key] = value


def _change_baseline_revision(raw: dict[str, Any]) -> None:
    capture = raw["plugin_scope"]["baseline"]
    capture["candidate"]["source_revision"] = "3" * 40
    for child in capture["skills"]:
        child["validation"]["candidate"]["source_revision"] = "3" * 40
    for case, scenario in zip(raw["plugin_scope"]["cases"], raw["baseline_scenarios"], strict=True):
        case["baseline_scorer"]["candidate"]["source_revision"] = "3" * 40
        scenario["candidate"]["source_revision"] = "3" * 40
    raw["plugin_scope"]["baseline_coverage"]["candidate"] = capture["candidate"]


def test_two_probe_calibration_is_not_full_scorer_quality_coverage(tmp_path: Path) -> None:
    plan, receipt, _ = _calibrated(tmp_path, count=2)
    with pytest.raises(ValueError, match="held-out coverage"):
        _require_calibration(plan, plan.lanes[0], "baseline", receipt)


def test_missing_calibration_blocks_without_inspecting_host_batch() -> None:
    class UnreadableBatch:
        def __iter__(self) -> object:
            raise AssertionError("host batch must not be accessed")

    blocker = _invoke_untyped_fixture(preflight_matched_lane, _plan(), "local", (None, None), UnreadableBatch())
    assert blocker is not None and blocker.code == "invalid_matched_execution"


@pytest.mark.parametrize(
    "reference",
    [
        "skills/skill-0/references/evals.yaml",
        "skills/skill-0/SKILL.md",
        "references/hidden-guide.md",
        "references/SCORER.md",
        "calibration/guide.markdown",
        "references/guide.txt",
    ],
)
@pytest.mark.parametrize("form", ["raw", "json", "copy", "construct"])
def test_plan_reference_eligibility_matches_runtime(reference: str, form: str) -> None:
    good = _plan().plugin_scope.cases[0]
    raw = good.model_dump(mode="json")
    raw["reference_paths"] = [reference]
    _assert_reference_denied_by_runtime(good, reference)
    _assert_reference_denied_by_plan(good, raw, form, reference)
    assert MatchedPluginCaseScope.model_validate(good) == good


def _assert_reference_denied_by_runtime(case: MatchedPluginCaseScope, reference: str) -> None:
    context = PluginExecutionContext(
        Path("unused"), _plan().plugin_scope.baseline, case.driver_skill_path, case.selected_skill_paths, (reference,)
    )
    with pytest.raises((ValueError, ContractError)):
        _validated_paths(context)


def _assert_reference_denied_by_plan(
    good: MatchedPluginCaseScope, raw: dict[str, Any], form: str, reference: str
) -> None:
    value: object = raw
    if form == "copy":
        value = good.model_copy(update={"reference_paths": (reference,)})
    elif form == "construct":
        value = MatchedPluginCaseScope.model_construct(**raw)
    with pytest.raises(ValueError):
        if form == "json":
            MatchedPluginCaseScope.model_validate_json(json.dumps(raw))
        else:
            MatchedPluginCaseScope.model_validate(value)


@pytest.mark.parametrize(
    "reference", ["README.md", "references/SKILL.md", "references/shared.markdown", "skills/skill-0/guide.MD"]
)
def test_ordinary_reference_neighbours_remain_eligible(reference: str) -> None:
    plan = _plan()
    case = plan.plugin_scope.cases[0].model_copy(update={"reference_paths": (reference,)})
    assert MatchedPluginCaseScope.model_validate(case) == case
    context = PluginExecutionContext(
        Path("unused"),
        plan.plugin_scope.baseline,
        case.driver_skill_path,
        case.selected_skill_paths,
        (reference,),
    )
    assert _validated_paths(context) == (reference,)


def test_nested_plan_and_registry_reject_automatic_entrypoint_then_recover() -> None:
    good = _plan()
    raw = good.model_dump(mode="json")
    raw["plugin_scope"]["cases"][0]["reference_paths"] = ["skills/skill-0/SKILL.md"]
    for value in (raw, good.model_copy(update={"plugin_scope": raw["plugin_scope"]})):
        with pytest.raises(ValueError):
            MatchedComparisonPlan.model_validate(value)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("matched-comparison-plan.v1", raw)
    SchemaRegistry().validate("matched-comparison-plan.v1", good.model_dump(mode="json"))


def test_recovery_keeps_passing_baseline_calibration_frozen(tmp_path: Path) -> None:
    failed, plan, calibrations, batch, events = _failure(tmp_path)
    owners = ({"case_id": "case-0", "owner": "SDK maintainer"},)
    _fixture_instance(batch[0].candidate.provider, MatchedProvider).text = "behavior preserved"
    changed, changed_bundle = _alter_baseline_calibration(plan, calibrations[0])
    altered = changed_bundle, calibrations[1]
    rejected = asyncio.run(execute_matched_regression(failed, owners, changed, altered, batch))
    assert rejected.status == "blocked" and rejected.rerun is None and not events
    assert rejected.blocker is not None
    assert rejected.blocker.code == "invalid_matched_feedback"
    recovered = asyncio.run(execute_matched_regression(failed, owners, plan, calibrations, batch))
    assert recovered.status == "closed"
    separate = asyncio.run(execute_matched_lane(changed, "local", altered, batch))
    assert separate.status == "completed"
    _reject_changed_recovery(recovered.model_dump(mode="json"), separate.model_dump(mode="json"))


def _alter_baseline_calibration(
    plan: MatchedComparisonPlan, baseline: MatchedVariantCalibrationBundle
) -> tuple[MatchedComparisonPlan, MatchedVariantCalibrationBundle]:
    raw_bundle = baseline.model_dump(mode="json")
    raw_bundle["targets"][0]["receipt"]["calibration"]["plan"]["policy"]["max_false_positives"] = 1
    changed_bundle = MatchedVariantCalibrationBundle.model_validate(raw_bundle)
    assert changed_bundle.targets[0].receipt.status == "pass"
    raw_plan = plan.model_dump(mode="json")
    raw_plan["lanes"][0]["baseline_calibration_sha256"] = canonical_json_sha256(raw_bundle)
    return MatchedComparisonPlan.model_validate(raw_plan), changed_bundle


def _reject_changed_recovery(forged: dict[str, Any], rerun: dict[str, Any]) -> None:
    forged["rerun"] = rerun
    with pytest.raises(ValueError, match="baseline calibration"):
        MatchedRegressionReceipt.model_validate(forged)
    with pytest.raises(ContractError) as rejected_receipt:
        SchemaRegistry().validate("matched-regression.v1", forged)
    assert rejected_receipt.value.code == "contract_validation_failed"
    assert any("baseline calibration" in detail for detail in rejected_receipt.value.details)


def test_cloud_regression_text_emits_nested_blocker(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "invalid.json"
    source.write_text("{}", encoding="utf-8")
    command = ["eval", "matched-cloud-regression", "--input", str(source), "--adapter-mode", "supplied-offline"]
    assert main([*command, "--json"]) == 2
    receipt = json.loads(capsys.readouterr().out)
    blocker = receipt["feedback"]["blocker"]
    assert main(command) == 2
    text = capsys.readouterr().out
    assert "matched-cloud-regression: blocked" in text
    assert f"{blocker['code']}: {blocker['message']}" in text
