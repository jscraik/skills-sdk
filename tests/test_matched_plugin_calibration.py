"""Plugin bundles retain exact child/assertion calibration rather than aliasing it."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from operator import attrgetter
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_matched_calibration import DimensionJudge, _dimensions
from test_matched_comparison import _plan
from test_selected_case_evaluation import REVISION, _prepared_request, _safety_for

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.evaluation.matched_calibration import execute_matched_calibration
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.evaluation.selected_case import SelectedCaseDefinition, load_selected_case
from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt
from skills_sdk.models.matched_comparison import MatchedComparisonRubric, MatchedLaneSpec
from skills_sdk.models.matched_plugin_calibration import (
    MatchedCalibrationTarget,
    MatchedVariantCalibrationBundle,
    _CalibrationTargets,
    _require_plugin_calibration_bundle,
)
from skills_sdk.models.observed_calibration import ObservedCalibrationPlan
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI, PluginPackageValidation
from skills_sdk.providers.types import JsonValue
from skills_sdk.validation.plugin_package import validate_plugin_package
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_list, _fixture_mapping


def _bundle(
    root: Path,
) -> tuple[PluginPackageValidation, MatchedVariantCalibrationBundle, MatchedLaneSpec, _CalibrationTargets]:
    """Observe two distinct assertion targets for one captured child."""
    (root / "skills").mkdir()
    (root / "plugin.json").write_text(json.dumps({"$schema": PLUGIN_SCHEMA_URI, "name": "calibration"}))
    observed, frames, events = _dimensions(root / "skills")
    rubric = _plan().rubric
    receipts = _observe_targets(root, observed, frames, rubric, events)
    plugin = validate_plugin_package(root, source_revision=REVISION)
    assert plugin.status == "pass"
    bundle = _calibration_bundle(plugin, observed, rubric, receipts)
    lane = _plan().lanes[0].model_copy(update={"judge": observed.judge, "judge_parameters": observed.parameters})
    required = tuple((item.skill_path, item.assertion_contract_sha256, item.scorer) for item in bundle.targets)
    return plugin, bundle, lane, required


def _observe_targets(
    root: Path,
    observed: ObservedCalibrationPlan,
    frames: tuple[CalibrationProbeExecution, ...],
    rubric: MatchedComparisonRubric,
    events: list[str],
) -> tuple[MatchedCalibrationReceipt, MatchedCalibrationReceipt]:
    """Run real dimensional calibration for both assertion targets."""
    first = asyncio.run(execute_matched_calibration(observed, rubric, frames))
    second = _observe_secondary_target(root, observed, frames, rubric, events)
    assert first.status == second.status == "pass"
    return first, second


def _observe_secondary_target(
    root: Path,
    observed: ObservedCalibrationPlan,
    frames: tuple[CalibrationProbeExecution, ...],
    rubric: MatchedComparisonRubric,
    events: list[str],
) -> MatchedCalibrationReceipt:
    definition = load_selected_case(
        root / "skills/simplify", source_revision=REVISION, case_id="edge-empty-diff", mode="release"
    )
    second = ObservedCalibrationPlan.model_validate(
        dict(observed.__dict__, assertion_contract_sha256=definition.assertion_contract_sha256)
    )
    changed = _replace_calibration_frames(definition, frames, events)
    return asyncio.run(execute_matched_calibration(second, rubric, changed))


def _replace_calibration_frames(
    definition: SelectedCaseDefinition, frames: tuple[CalibrationProbeExecution, ...], events: list[str]
) -> tuple[CalibrationProbeExecution, ...]:
    """Bind each probe's request, safety input and judge to the second assertion contract."""
    payload: dict[str, JsonValue] = {"prompt": definition.scenario_set.cases[0].prompt}
    request = _prepared_request(definition, payload)
    changed = []
    for index, frame in enumerate(frames):
        original = _fixture_instance(frame.judge, DimensionJudge)
        judge = DimensionJudge(original, 4.5 if index % 2 == 0 else 0.5, events, original.parameters)
        judge.definition, judge.request = definition, request
        inputs = SelectedCaseExecutionInput(payload, _safety_for(definition, request))
        changed.append(replace(frame, definition=definition, request=request, inputs=inputs, judge=judge))
    return tuple(changed)


def _calibration_bundle(
    plugin: PluginPackageValidation,
    observed: ObservedCalibrationPlan,
    rubric: MatchedComparisonRubric,
    receipts: tuple[MatchedCalibrationReceipt, ...],
) -> MatchedVariantCalibrationBundle:
    assert plugin.candidate is not None and plugin.mode_manifest_sha256 is not None
    return MatchedVariantCalibrationBundle(
        plugin_candidate=plugin.candidate,
        mode_manifest_sha256=plugin.mode_manifest_sha256,
        judge=observed.judge,
        judge_parameters=observed.parameters,
        rubric=rubric,
        targets=tuple(sorted(map(_target, receipts), key=attrgetter("skill_path", "assertion_contract_sha256"))),
    )


def _target(receipt: MatchedCalibrationReceipt) -> MatchedCalibrationTarget:
    """Retain a calibration result for the exact child and assertion digest it observed."""
    assert receipt.calibration is not None and receipt.calibration.plan is not None
    plan = receipt.calibration.plan
    return MatchedCalibrationTarget(
        skill_path="skills/simplify",
        child_candidate=plan.candidate,
        assertion_contract_sha256=plan.assertion_contract_sha256,
        scorer=plan.scorer,
        receipt=receipt,
    )


def _require(
    plugin: PluginPackageValidation,
    bundle: MatchedVariantCalibrationBundle,
    lane: MatchedLaneSpec,
    required: _CalibrationTargets,
) -> MatchedVariantCalibrationBundle:
    return _require_plugin_calibration_bundle(
        bundle, plugin, bundle.rubric, (lane, canonical_json_sha256(bundle.model_dump(mode="json"))), required
    )


def test_distinct_assertions_require_distinct_observed_targets(tmp_path: Path) -> None:
    plugin, bundle, lane, required = _bundle(tmp_path)
    assert bundle.plugin_candidate != bundle.targets[0].child_candidate
    assert _require(plugin, bundle, lane, required) == bundle
    assert MatchedVariantCalibrationBundle.model_validate_json(bundle.model_dump_json()) == bundle
    Draft202012Validator(MatchedVariantCalibrationBundle.model_json_schema()).validate(bundle.model_dump(mode="json"))
    with pytest.raises(ValueError, match="exact required"):
        _require(plugin, bundle.model_copy(update={"targets": bundle.targets[:1]}), lane, required)
    with pytest.raises(ValueError, match="exact required"):
        _require(plugin, bundle, lane, required[:1])
    assert _require(plugin, bundle, lane, (*required, required[0])) == bundle


@pytest.mark.parametrize(
    "change", ["child", "assertions", "scorer", "plugin_as_child", "duplicate", "judge", "settings", "rubric"]
)
def test_calibration_bundle_tampering_rejects_and_recovers(tmp_path: Path, change: str) -> None:
    _plugin, bundle, _lane, _required = _bundle(tmp_path)
    raw = bundle.model_dump(mode="json")
    _tamper_with_bundle(raw, change)
    with pytest.raises(ValidationError):
        MatchedVariantCalibrationBundle.model_validate(raw)
    with pytest.raises(ValidationError):
        MatchedVariantCalibrationBundle.model_validate_json(json.dumps(raw))
    assert MatchedVariantCalibrationBundle.model_validate(bundle) == bundle


def _tamper_with_bundle(raw: dict[str, object], change: str) -> None:
    """Change one bundle-level field or delegate a target-level mutation."""
    if change == "judge":
        _fixture_mapping(raw["judge"])["adapter_version_or_digest"] = "different"
    elif change == "settings":
        _fixture_mapping(raw["judge_parameters"])["temperature"] = 0.2
    elif change == "rubric":
        _fixture_mapping(raw["rubric"])["rubric_id"] = "different"
    else:
        _tamper_with_target(raw, change)


def _tamper_with_target(raw: dict[str, object], change: str) -> None:
    """Alter target identity, bound assertions or uniqueness."""
    target = _fixture_mapping(_fixture_list(raw["targets"])[0])
    if change == "child":
        _fixture_mapping(target["child_candidate"])["content_sha256"] = "0" * 64
    elif change == "assertions":
        target["assertion_contract_sha256"] = "0" * 64
    elif change == "scorer":
        _fixture_mapping(target["scorer"])["version_or_digest"] = "different"
    elif change == "plugin_as_child":
        target["child_candidate"] = raw["plugin_candidate"]
    else:
        raw["targets"] = [target, target]


@pytest.mark.parametrize("change", ["mode", "plugin", "digest", "missing_child", "wrong_scorer"])
def test_bundle_join_rejects_drift_and_corrected_input_recovers(tmp_path: Path, change: str) -> None:
    plugin, bundle, lane, required = _bundle(tmp_path)
    supplied = _mismatched_bundle(bundle, change)
    digest = "0" * 64 if change == "digest" else canonical_json_sha256(bundle.model_dump(mode="json"))
    targets = _mismatched_targets(required, change)
    with pytest.raises(ValueError):
        _require_plugin_calibration_bundle(supplied, plugin, bundle.rubric, (lane, digest), targets)
    assert _require(plugin, bundle, lane, required) == bundle


def _mismatched_bundle(bundle: MatchedVariantCalibrationBundle, change: str) -> MatchedVariantCalibrationBundle:
    """Alter the bundle capture or plugin identity for the selected drift case."""
    if change == "mode":
        return bundle.model_copy(update={"mode_manifest_sha256": "0" * 64})
    if change == "plugin":
        return bundle.model_copy(update={"plugin_candidate": bundle.targets[0].child_candidate})
    return bundle


def _mismatched_targets(required: _CalibrationTargets, change: str) -> _CalibrationTargets:
    """Require a missing child or a different scorer for the selected drift case."""
    path, assertions, scorer = required[0]
    if change == "missing_child":
        return (("skills/unknown", assertions, scorer), *required[1:])
    if change == "wrong_scorer":
        changed = scorer.model_copy(update={"version_or_digest": "different"})
        return ((path, assertions, changed), *required[1:])
    return required
