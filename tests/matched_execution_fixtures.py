"""Create source-bound paired executions and calibrated offline capabilities."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import yaml
from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping, _fixture_text
from test_live_selected_case import _Provider
from test_matched_calibration import DimensionJudge
from test_matched_comparison import _plan, _scope_fixture
from test_plugin_pre_execution_safety import _evidence as plugin_safety_fixture
from test_selected_case_evaluation import REVISION, _case, _prepared_request, _safety_for, _skill

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.evaluation import CalibrationTrialAdapters
from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, MatchedTrialAdapters, MatchedVariantExecution
from skills_sdk.evaluation.matched_calibration import execute_matched_calibration
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext, prepare_matched_plugin_context
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.evaluation.selected_case import SelectedCaseDefinition, load_selected_case
from skills_sdk.evaluation.skill_context import prepare_selected_case_context
from skills_sdk.models.evaluation import ScorerProfile
from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedComparisonRubric
from skills_sdk.models.matched_plugin_calibration import MatchedCalibrationTarget, MatchedVariantCalibrationBundle
from skills_sdk.models.observed_calibration import ObservedCalibrationPlan
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers import JsonValue, ProviderAdapterComplete
from skills_sdk.validation import validate_plugin_package

type VariantSettings = tuple[int, ProviderIdentityV2 | None, int]
type MatchedFixture = tuple[
    MatchedComparisonPlan,
    tuple[MatchedVariantCalibrationBundle, MatchedVariantCalibrationBundle],
    tuple[MatchedCaseExecution, ...],
    list[str],
]


class MatchedProvider(_Provider):
    def __init__(self, request: ProviderExecutionRequest, events: list[str]) -> None:
        super().__init__(request, events)
        self.parameters = ScorerJudgeParameters(model=request.provider.model_id, temperature=0.0, trial_count=1)

    async def complete(self, request: ProviderExecutionRequest, input_payload: object) -> ProviderAdapterComplete:
        assert request.input_sha256 == canonical_json_sha256(input_payload)
        assert isinstance(input_payload, dict)
        plugin = input_payload["plugin_context"]
        assert isinstance(plugin, dict)
        skills = plugin["selected_skills"]
        assert isinstance(skills, list)
        assert request.candidate.model_dump(mode="json") in [item["candidate"] for item in skills]
        return await super().complete(request, input_payload)


@dataclass(frozen=True)
class _SelectedFrame:
    """Bind a selected case and prepared request to its source context."""

    definition: SelectedCaseDefinition
    request: ProviderExecutionRequest
    payload: JsonValue
    context: PluginExecutionContext


@dataclass(frozen=True)
class _Variant:
    """Retain one independently captured variant in case order."""

    frames: tuple[MatchedVariantExecution, ...]
    calibration: MatchedVariantCalibrationBundle
    scorers: tuple[ScorerProfile, ...]


def _plugin_definitions(root: Path, score: float, count: int) -> tuple[SelectedCaseDefinition, ...]:
    """Create ten managed cases across the captured plugin children."""
    (root / "skills").mkdir(parents=True)
    (root / "plugin.json").write_text(json.dumps({"$schema": PLUGIN_SCHEMA_URI, "name": "matched-fixture"}))
    (root / "shared.md").write_text("Shared bounded guidance.\n")
    cases = [_case(f"case-{index}", ["release"]) for index in range(10)]
    cases[-1]["category"] = "regression"
    packages = [_write_child(root, score, index, cases[index::count]) for index in range(count)]
    return tuple(
        load_selected_case(
            packages[index % count], source_revision=REVISION, case_id=_fixture_text(case["id"]), mode="release"
        )
        for index, case in enumerate(cases)
    )


def _write_child(root: Path, score: float, index: int, cases: list[dict[str, object]]) -> Path:
    """Write one child and its assigned cases with a distinct source digest per variant."""
    name = "simplify" if index == 0 else f"supplement-{index}"
    package = _skill(root / "skills" / name)
    source = (package / "SKILL.md").read_text().replace("name: simplify", f"name: {name}")
    (package / "SKILL.md").write_text(source + f"\nVariant instructions {score}.\n")
    payload = {"schema_version": "2.0", "skill_name": name, "cases": cases}
    (package / "references/evals.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    return package


def _calibrate_child(
    frame: _SelectedFrame, rubric: MatchedComparisonRubric, parameters: ScorerJudgeParameters, events: list[str]
) -> MatchedCalibrationReceipt:
    """Observe held-out outputs for this exact child, assertion and scorer target."""
    payload = prepare_selected_case_context(frame.definition)
    request = frame.request.model_copy(update={"input_sha256": canonical_json_sha256(payload)})
    selected = replace(frame, request=request, payload=payload)
    texts = [f"calibration output {index}" for index in range(6)]
    calibration = _calibration_plan(selected, parameters, texts)
    frames = tuple(_calibration_probe(selected, parameters, events, index, text) for index, text in enumerate(texts))
    frames = tuple(_add_calibration_trials(frame, parameters, events) for frame in frames)
    receipt = asyncio.run(execute_matched_calibration(calibration, rubric, frames))
    assert receipt.status == "pass"
    return receipt


def _calibration_plan(
    frame: _SelectedFrame, parameters: ScorerJudgeParameters, texts: list[str]
) -> ObservedCalibrationPlan:
    """Bind the canonical scorer declaration to alternating held-out outcomes."""
    identity = frame.request.candidate.model_dump(mode="json")
    raw = {
        "candidate": identity,
        "scorer": _held_out_scorer(identity),
        "judge": frame.request.provider.model_dump(mode="json"),
        "parameters": parameters.model_dump(mode="json"),
        "assertion_contract_sha256": frame.definition.assertion_contract_sha256,
        "policy": _CALIBRATION_POLICY,
        "probes": [_probe_definition(index, text) for index, text in enumerate(texts)],
    }
    return ObservedCalibrationPlan.model_validate(raw)


def _held_out_scorer(identity: dict[str, object]) -> dict[str, object]:
    """Use a leaf scorer declaration without materializing a comparison plan."""
    first = _fixture_mapping(_fixture_list(_scope_fixture()["cases"])[0])
    scorer = dict(_fixture_mapping(first["baseline_scorer"]))
    scorer.update(candidate=identity, calibration_probe_ids=[f"held-out-{index}" for index in range(6)])
    return scorer


_CALIBRATION_POLICY = {
    "threshold": 0.5,
    "minimum_examples": 6,
    "minimum_true_positives": 1,
    "minimum_true_negatives": 1,
    "max_false_positives": 0,
    "max_false_negatives": 0,
}


def _probe_definition(index: int, text: str) -> dict[str, object]:
    """Populate the held-out label and digest for one local probe."""
    return {
        "probe_id": f"held-out-{index}",
        "output_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "expected_label": "pass" if index % 2 == 0 else "fail",
    }


def _judge(
    frame: _SelectedFrame, parameters: ScorerJudgeParameters, score: float, events: list[str]
) -> DimensionJudge[ScorerJudgeParameters]:
    """Create an independent dimensional judge for the exact request."""
    inputs = SimpleNamespace(
        identity=frame.request.provider, parameters=parameters, definition=frame.definition, request=frame.request
    )
    return DimensionJudge(inputs, score, events, parameters)


def _calibration_probe(
    frame: _SelectedFrame, parameters: ScorerJudgeParameters, events: list[str], index: int, text: str
) -> CalibrationProbeExecution:
    """Bind one supplied output and judge to the source-selected calibration case."""
    return CalibrationProbeExecution(
        frame.definition,
        frame.request,
        SelectedCaseExecutionInput(frame.payload, _safety_for(frame.definition, frame.request)),
        _Provider(frame.request, events, text),
        _judge(frame, parameters, 4.5 if index % 2 == 0 else 0.5, events),
    )


def _add_calibration_trials(
    frame: CalibrationProbeExecution, parameters: ScorerJudgeParameters, events: list[str]
) -> CalibrationProbeExecution:
    """Give each extra calibration trial its own provider and judge."""
    assert isinstance(frame.provider, _Provider) and isinstance(frame.judge, DimensionJudge)
    adapters = tuple(
        CalibrationTrialAdapters(
            _Provider(frame.request, events, frame.provider.text),
            DimensionJudge(frame.judge, frame.judge.score, events, parameters),
        )
        for _ in range(parameters.trial_count - 1)
    )
    return replace(frame, trial_adapters=adapters)


def _variant(
    root: Path, score: float, rubric: MatchedComparisonRubric, events: list[str], settings: VariantSettings
) -> _Variant:
    """Prepare one set of ordered cases and its unique calibration targets."""
    selected, parameters = _variant_requests(root, score, settings)
    targets = _calibration_targets(selected, rubric, parameters, events)
    bundle = _calibration_bundle(selected[0], rubric, parameters, tuple(targets[key] for key in sorted(targets)))
    frames = tuple(_execution_frame(frame, parameters, score, events) for frame in selected)
    scorers = tuple(targets[_target_key(frame)].scorer for frame in selected)
    return _Variant(frames, bundle, scorers)


def _variant_requests(
    root: Path, score: float, settings: VariantSettings
) -> tuple[tuple[_SelectedFrame, ...], ScorerJudgeParameters]:
    """Capture the chosen child cases and freeze their supplied trial parameters."""
    trials, identity, count = settings
    definitions = _plugin_definitions(root, score, count)
    contexts = _variant_contexts(root, definitions, count)
    selected = _selected_frames(definitions, contexts, identity)
    parameters = ScorerJudgeParameters(model=selected[0].request.provider.model_id, temperature=0.0, trial_count=trials)
    return selected, parameters


def _variant_contexts(
    root: Path, definitions: tuple[SelectedCaseDefinition, ...], count: int
) -> tuple[PluginExecutionContext, ...]:
    """Capture the plugin and bind exact driver and cross-skill selections."""
    capture = validate_plugin_package(root, source_revision=REVISION)
    safety = plugin_safety_fixture(root, risky=True).model_copy(update={"observed_at": datetime.now(UTC)})
    paths = tuple(child.path for child in capture.skills)
    resolved = root.resolve()
    context = partial(PluginExecutionContext, resolved, capture, reference_paths=("shared.md",), safety_evidence=safety)
    selected = []
    for index, definition in enumerate(definitions):
        driver = str(definition._package_root.relative_to(resolved))
        selected.append(context(driver, paths if count > 1 and index == 9 else (driver,)))
    return tuple(selected)


def _selected_frames(
    definitions: tuple[SelectedCaseDefinition, ...],
    contexts: tuple[PluginExecutionContext, ...],
    identity: ProviderIdentityV2 | None,
) -> tuple[_SelectedFrame, ...]:
    """Prepare all inputs in case order before constructing their requests."""
    inputs = tuple(
        prepare_matched_plugin_context(definition, context)
        for definition, context in zip(definitions, contexts, strict=True)
    )
    requests = _bind_requests(definitions, inputs, identity)
    return tuple(_SelectedFrame(*parts) for parts in zip(definitions, requests, inputs, contexts, strict=True))


def _bind_requests(
    definitions: tuple[SelectedCaseDefinition, ...], inputs: tuple[object, ...], identity: ProviderIdentityV2 | None
) -> tuple[ProviderExecutionRequest, ...]:
    """Bind each prepared request to the selected provider when specified."""
    requests = tuple(
        _prepared_request(definition, payload) for definition, payload in zip(definitions, inputs, strict=True)
    )
    if identity is None:
        return requests
    return tuple(request.model_copy(update={"provider": identity}) for request in requests)


def _target_key(frame: _SelectedFrame) -> tuple[str, str]:
    """Identify calibration by child and exact assertion contract."""
    return frame.context.driver_skill_path, frame.definition.assertion_contract_sha256


def _calibration_targets(
    frames: tuple[_SelectedFrame, ...],
    rubric: MatchedComparisonRubric,
    parameters: ScorerJudgeParameters,
    events: list[str],
) -> dict[tuple[str, str], MatchedCalibrationTarget]:
    """Observe calibration once per distinct child and assertion contract."""
    targets = {}
    for frame in frames:
        key = _target_key(frame)
        if key not in targets:
            receipt = _calibrate_child(frame, rubric, parameters, events)
            targets[key] = _calibration_target(frame, receipt)
    return targets


def _calibration_target(frame: _SelectedFrame, receipt: MatchedCalibrationReceipt) -> MatchedCalibrationTarget:
    """Bind a retained calibration receipt to the exact child candidate."""
    assert receipt.calibration is not None
    assert receipt.calibration.plan is not None
    return MatchedCalibrationTarget(
        skill_path=frame.context.driver_skill_path,
        child_candidate=frame.request.candidate,
        assertion_contract_sha256=frame.definition.assertion_contract_sha256,
        scorer=receipt.calibration.plan.scorer,
        receipt=receipt,
    )


def _calibration_bundle(
    first: _SelectedFrame,
    rubric: MatchedComparisonRubric,
    parameters: ScorerJudgeParameters,
    targets: tuple[MatchedCalibrationTarget, ...],
) -> MatchedVariantCalibrationBundle:
    assert first.context.validation.candidate is not None and first.context.validation.mode_manifest_sha256 is not None
    return MatchedVariantCalibrationBundle(
        plugin_candidate=first.context.validation.candidate,
        mode_manifest_sha256=first.context.validation.mode_manifest_sha256,
        judge=first.request.provider,
        judge_parameters=parameters,
        rubric=rubric,
        targets=targets,
    )


def _execution_frame(
    frame: _SelectedFrame, parameters: ScorerJudgeParameters, score: float, events: list[str]
) -> MatchedVariantExecution:
    """Create fresh provider and judge instances for each trial of a variant."""
    first = _execution_adapters(frame, parameters, score, events)
    inputs = SelectedCaseExecutionInput(frame.payload, _safety_for(frame.definition, frame.request))
    repeats = tuple(_execution_adapters(frame, parameters, score, events) for _ in range(parameters.trial_count - 1))
    return MatchedVariantExecution(
        frame.definition, frame.request, inputs, first.provider, first.judge, frame.context, repeats
    )


def _execution_adapters(
    frame: _SelectedFrame, parameters: ScorerJudgeParameters, score: float, events: list[str]
) -> MatchedTrialAdapters:
    """Bind the frozen trial parameters to both supplied capabilities."""
    provider = MatchedProvider(frame.request, events)
    provider.parameters = parameters
    return MatchedTrialAdapters(provider, _judge(frame, parameters, score, events))


def build_matched(root: Path, variants: tuple[float, float, str], supplied: VariantSettings) -> MatchedFixture:
    """Create the plan and retained paired cases used by public execution tests."""
    template = _plan()
    events: list[str] = []
    trials, provider, child_count = supplied
    lane = variants[2]
    settings = (trials, _selected_identity(template, lane, provider), child_count)
    left = _variant(root / "baseline", variants[0], template.rubric, events, settings)
    right = _variant(root / "candidate", variants[1], template.rubric, events, settings)
    plan = _bound_plan(template, lane, left, right)
    events.clear()
    pairs = tuple(MatchedCaseExecution(a, b) for a, b in zip(left.frames, right.frames, strict=True))
    return plan, (left.calibration, right.calibration), pairs, events


def _selected_identity(
    template: MatchedComparisonPlan, lane: str, supplied: ProviderIdentityV2 | None
) -> ProviderIdentityV2 | None:
    """Prefer an explicit identity, otherwise use the template cloud generator outside local execution."""
    if supplied is not None:
        return supplied
    return None if lane == "local" else template.lanes[1].generator


def _bound_plan(template: MatchedComparisonPlan, lane: str, left: _Variant, right: _Variant) -> MatchedComparisonPlan:
    """Bind each captured variant, ordered cases and lane controls to the plan."""
    raw = template.model_dump(mode="json")
    _bind_variant(raw, "baseline", left.frames)
    _bind_variant(raw, "candidate", right.frames)
    raw["plugin_scope"]["cases"] = [
        _scope_case(index, a, ls, rs)
        for index, (a, ls, rs) in enumerate(zip(left.frames, left.scorers, right.scorers, strict=True))
    ]
    raw["case_bindings"] = [_case_binding(a, b) for a, b in zip(left.frames, right.frames, strict=True)]
    _bind_lane(raw["lanes"][0 if lane == "local" else 1], left, right)
    return MatchedComparisonPlan.model_validate(raw)


def _bind_variant(raw: dict[str, object], name: str, frames: tuple[MatchedVariantExecution, ...]) -> None:
    """Retain scenario sets and coverage identity from the captured source variant."""
    context = frames[0].plugin_context
    assert context is not None
    capture = context.validation
    raw[f"{name}_scenarios"] = [frame.definition.scenario_set.model_dump(mode="json") for frame in frames]
    scope = _fixture_mapping(raw["plugin_scope"])
    scope[name] = capture.model_dump(mode="json")
    assert capture.candidate is not None
    _fixture_mapping(scope[f"{name}_coverage"])["candidate"] = capture.candidate.model_dump(mode="json")


def _scope_case(
    index: int, frame: MatchedVariantExecution, baseline: ScorerProfile, candidate: ScorerProfile
) -> dict[str, object]:
    context = frame.plugin_context
    assert context is not None
    return {
        "case_id": frame.request.case_id,
        "scope": "cross_skill" if len(context.selected_skill_paths) > 1 else "per_skill",
        "driver_skill_path": context.driver_skill_path,
        "selected_skill_paths": context.selected_skill_paths,
        "reference_paths": context.reference_paths,
        "baseline_scorer": baseline.model_dump(mode="json"),
        "candidate_scorer": candidate.model_dump(mode="json"),
        "claim_ids": [f"claim-{index}"],
    }


def _case_binding(left: MatchedVariantExecution, right: MatchedVariantExecution) -> dict[str, object]:
    """Bind cases to the exact ordered source inputs and deterministic checks."""
    return {
        "case_id": left.request.case_id,
        "baseline_scenario_set_id": left.request.scenario_set_id,
        "candidate_scenario_set_id": right.request.scenario_set_id,
        "assertion_contract_sha256": left.definition.assertion_contract_sha256,
        "check_contract_sha256": left.definition.check_contract_sha256,
        "baseline_input_sha256": left.request.input_sha256,
        "candidate_input_sha256": right.request.input_sha256,
        "semantic_signal_ids": left.definition.semantic_signal_ids,
    }


def _bind_lane(lane: dict[str, object], left: _Variant, right: _Variant) -> None:
    """Retain frozen adapter parameters and both calibration commitments."""
    first = left.frames[0]
    lane.update(
        generator=first.request.provider.model_dump(mode="json"),
        judge=first.judge.identity.model_dump(mode="json"),
        generator_parameters=first.provider.parameters.model_dump(mode="json"),
        judge_parameters=first.judge.parameters.model_dump(mode="json"),
        baseline_calibration_sha256=canonical_json_sha256(left.calibration.model_dump(mode="json")),
        candidate_calibration_sha256=canonical_json_sha256(right.calibration.model_dump(mode="json")),
    )
