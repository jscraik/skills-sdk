"""Offline native evidence joins through the maintained local workflow."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
import yaml
from installed_observed_calibration_smoke import _fixture_present
from pydantic import ValidationError
from test_local_check_cli import REVISION
from test_quality_workflow import QualityFixtureReviewer, _assessment, _request

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.evaluation.quality_workflow import check_local_quality
from skills_sdk.models.native_quality import NativeLocalCheckRequest, NativeLocalCheckResult, NativeScorerQualityReceipt
from skills_sdk.models.observed_calibration import (
    CalibrationJudgeVerdict,
    HeldOutCalibrationProbe,
    NativeCalibrationPlan,
    NativeCalibrationReceipt,
    ObservedCalibrationProbeResult,
)
from skills_sdk.models.quality_workflow import LocalCheckRequestV2
from skills_sdk.providers.codex_judge import CodexJudgeSettings
from skills_sdk.validation import validate_skill_package

_SETTINGS = CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ())
_CALIBRATION_MINIMUMS = {
    "minimum_examples": 6,
    "minimum_true_positives": 1,
    "minimum_true_negatives": 1,
    "max_false_positives": 0,
    "max_false_negatives": 0,
}


def _calibration_plan(scorer: dict, assertions: str, labels: tuple[str, ...]) -> NativeCalibrationPlan:
    """Construct a controlled, supplied calibration plan."""
    return NativeCalibrationPlan.model_validate(
        {
            "candidate": scorer["candidate"],
            "scorer": scorer,
            "judge": _native_judge(),
            "parameters": _SETTINGS.calibration_parameters().model_dump(mode="json"),
            "assertion_contract_sha256": assertions,
            "rubric_sha256": "b" * 64,
            "policy": {**_CALIBRATION_MINIMUMS, "threshold": scorer["pass_threshold"]},
            "probes": _calibration_probes(scorer["calibration_probe_ids"], labels),
        }
    )


def _observation(plan: NativeCalibrationPlan) -> NativeCalibrationReceipt:
    results = [_trial_result(plan, probe) for probe in plan.probes]
    return NativeCalibrationReceipt(
        plan=plan,
        status="pass",
        results=tuple(ObservedCalibrationProbeResult.model_validate(row) for row in results),
        judge_invocation_count=len(results),
        judge_execution_performed=True,
    )


def _fixture(root: Path, external: bool = False) -> tuple:
    request = _request(root)
    package = next(root.rglob("SKILL.md")).parent
    metadata = _declare_native_scorer(package, external)
    candidate = _fixture_present(validate_skill_package(package, source_revision=REVISION).candidate).model_dump(
        mode="json"
    )
    scorer = _scorer_identity(candidate, metadata, external)
    labels = tuple(
        "pass" if case["probe_type"] == "obvious_correct" else "fail" for case in metadata["calibration_cases"]
    )
    plan = _calibration_plan(scorer, "e" * 64, labels)
    _bind_native_request(request, candidate, plan)
    return package, request, _observation(plan)


def _bind_native_request(request: dict[str, Any], candidate: dict[str, Any], plan: NativeCalibrationPlan) -> None:
    request.update(
        schema_version="native-local-check-request/v1",
        candidate=candidate,
        calibration_plan=plan.model_dump(mode="json"),
    )
    request["coverage_plan"]["candidate"] = candidate


def test_native_bridge_stops_recovers_and_round_trips(tmp_path: Path) -> None:
    package, request, observation = _fixture(tmp_path)
    blocked = asyncio.run(check_local_quality(package, request))
    assert blocked.blocked_stage == "scorer-calibration"
    passed = asyncio.run(
        check_local_quality(package, {**request, "calibration": observation}, assessment=_assessment(package))
    )
    assert passed.status == "local_checks_passed", passed
    assert type(passed.request) is NativeLocalCheckRequest
    assert passed.final_capture is not None
    assert passed.final_capture.candidate == passed.request.candidate
    assert not passed.evaluation_executed and not passed.promotion_authorized
    assert NativeLocalCheckResult.model_validate_json(passed.model_dump_json()) == passed
    with pytest.raises(ValidationError):
        NativeLocalCheckResult.model_validate(passed.model_copy(update={"stages": passed.stages[:-1]}))


@pytest.mark.parametrize("defect", ["ids", "order", "type", "settings", "plan", "labels"])
def test_native_bridge_rejects_substituted_evidence(tmp_path: Path, defect: str) -> None:
    package, request, observation = _fixture(tmp_path)
    raw = request["calibration_plan"]
    _change_plan(raw, defect)
    if defect in {"ids", "order", "type", "labels"}:
        observation = _observation(NativeCalibrationPlan.model_validate(raw))
    result = asyncio.run(check_local_quality(package, {**request, "calibration": observation}))
    assert result.status == "blocked"
    assert result.blocked_stage in {"request", "scorer-calibration"}


def test_legacy_request_rejects_supplied_native_calibration(tmp_path: Path) -> None:
    request = _request(tmp_path)
    package = next(tmp_path.rglob("SKILL.md")).parent
    request.pop("schema_version", None)
    legacy = asyncio.run(check_local_quality(package, request, assessment=_assessment(package)))
    assert legacy.status == "local_checks_passed"
    assert type(legacy.request) is LocalCheckRequestV2
    result = asyncio.run(check_local_quality(package, {**request, "calibration": {}}))
    assert result.blocked_stage == "request"


@pytest.mark.parametrize("defect", ["partial", "failed", "copied", "candidate"])
def test_invalid_observation_stops_before_content_review(tmp_path: Path, defect: str) -> None:
    package, request, observed = _fixture(tmp_path)
    invalid = _invalid_observation(observed, defect)
    result = asyncio.run(check_local_quality(package, {**request, "calibration": invalid}))
    assert result.blocked_stage == "request"
    assert not result.stages
    assert result.final_capture is None


def test_external_declaration_maps_to_canonical_plan_type(tmp_path: Path) -> None:
    package, request, observed = _fixture(tmp_path, external=True)
    passed = _assess_native_quality(package, request, observed)
    assert passed.status == "local_checks_passed", passed
    stage = passed.stages[-3]
    assert isinstance(stage.receipt, NativeScorerQualityReceipt)
    assert stage.receipt.scorer_type == "external"


@pytest.mark.parametrize("intent", ["create", "update"])
def test_native_observed_content_and_update_capture(tmp_path: Path, intent: str) -> None:
    package, request, observed = _fixture(tmp_path)
    request.update(intent=intent, content_review_mode="observed", calibration=observed)
    options = {}
    if intent == "update":
        request["update_baseline"] = request["candidate"]
        options["baseline_root"] = package
    result = asyncio.run(
        check_local_quality(package, request, adapter=QualityFixtureReviewer(_assessment(package)), **options)
    )
    assert result.status == "local_checks_passed"
    assert result.stages[-1].receipt.schema_version == "content-review-execution/v1"
    assert (result.baseline_final_capture is not None) == (intent == "update")
    assert NativeLocalCheckResult.model_validate_json(result.model_dump_json()) == result


def test_native_final_recapture_rejects_changed_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package, request, observed = _fixture(tmp_path)
    request["calibration"] = observed
    review = _assessment(package)
    entrypoint = package / "SKILL.md"
    before = entrypoint.read_bytes()
    with monkeypatch.context() as patch:
        _change_source_after_review(patch, entrypoint, before)
        result = asyncio.run(check_local_quality(package, request, assessment=review))
    assert result.blocked_stage == "final-capture"
    entrypoint.write_bytes(before)
    assert asyncio.run(check_local_quality(package, request, assessment=review)).status == "local_checks_passed"


def _native_judge() -> dict[str, Any]:
    descriptor = _SETTINGS.calibration_parameters().model_dump(mode="json", exclude={"schema_version"})
    return {
        "provider_id": "codex",
        "provider_kind": "agent",
        "model_id": _SETTINGS.model,
        "version_or_digest": _SETTINGS.cli_version,
        "adapter_id": "codex-cli-judge",
        "adapter_version_or_digest": canonical_json_sha256({"settings": descriptor, "rubric_sha256": "b" * 64}),
    }


def _calibration_probes(names: list[str], labels: tuple[str, ...]) -> list[dict[str, str]]:
    return [
        {"probe_id": name, "output_sha256": f"{i + 1:064x}", "expected_label": labels[i]}
        for i, name in enumerate(names)
    ]


def _trial_evidence(plan: NativeCalibrationPlan, probe: HeldOutCalibrationProbe) -> dict[str, Any]:
    return {
        "candidate": plan.candidate,
        "scenario_set_id": "held-out",
        "case_id": probe.probe_id,
        "provider": plan.judge,
        "judge": plan.judge,
        "output_sha256": probe.output_sha256,
        "assertion_contract_sha256": plan.assertion_contract_sha256,
        "judge_result_sha256": "c" * 64,
        "evidence_refs": ["evidence/controlled.json", "judge-results/" + "c" * 64],
    }


def _trial_result(plan: NativeCalibrationPlan, probe: HeldOutCalibrationProbe) -> dict[str, Any]:
    score = 1.0 if probe.expected_label == "pass" else 0.0
    verdict = CalibrationJudgeVerdict.model_validate({"evidence": _trial_evidence(plan, probe), "score": score})
    return {
        "probe_id": probe.probe_id,
        "trial_index": 0,
        "output_sha256": probe.output_sha256,
        "expected_label": probe.expected_label,
        "predicted_label": probe.expected_label,
        "score": score,
        "judge_result_sha256": canonical_json_sha256(verdict.model_dump(mode="json")),
    }


def _declare_native_scorer(package: Path, external: bool) -> dict[str, Any]:
    path = package / "references/evals.yaml"
    data = yaml.safe_load(path.read_text())
    metadata = data["scorer_quality"]
    if external:
        metadata.update(scorer_type="external_tessl", rationale_audit={"required": True, "sampled_count": 3})
    metadata.update(
        schema_version="skills-sdk.native-scorer-quality.v1",
        parameters=_SETTINGS.calibration_parameters().model_dump(mode="json"),
    )
    path.write_text(yaml.safe_dump(data))
    return metadata


def _scorer_identity(candidate: dict[str, Any], metadata: dict[str, Any], external: bool) -> dict[str, Any]:
    return {
        "candidate": candidate,
        "scorer_id": metadata["scorer_id"],
        "scorer_type": "external" if external else metadata["scorer_type"],
        "version_or_digest": metadata["scorer_version_or_digest"],
        "pass_threshold": metadata["pass_threshold"],
        "deterministic_checks_first": True,
        "calibration_required": True,
        "calibration_probe_ids": [case["id"] for case in metadata["calibration_cases"]],
    }


def _assess_native_quality(
    package: Path, request: dict[str, Any], observation: NativeCalibrationReceipt
) -> NativeLocalCheckResult:
    result = asyncio.run(
        check_local_quality(package, {**request, "calibration": observation}, assessment=_assessment(package))
    )
    assert isinstance(result, NativeLocalCheckResult)
    return result


def _change_plan(raw: dict[str, Any], defect: str) -> None:
    if defect in {"ids", "order", "labels"}:
        _change_probes(raw, defect)
    elif defect == "type":
        raw["scorer"]["scorer_type"] = "hybrid"
    elif defect == "plan":
        raw["assertion_contract_sha256"] = "a" * 64
    else:
        raw["parameters"]["reasoning_effort"] = "high"


def _change_probes(raw: dict[str, Any], defect: str) -> None:
    probes = raw["probes"]
    if defect == "ids":
        raw["scorer"]["calibration_probe_ids"] = _replace_probe_ids(probes)
    elif defect == "order":
        probes.reverse()
        raw["scorer"]["calibration_probe_ids"].reverse()
    else:
        for probe in probes:
            probe["expected_label"] = "fail" if probe["expected_label"] == "pass" else "pass"


def _replace_probe_ids(probes: list[dict[str, Any]]) -> list[str]:
    ids = [f"replacement-{i}" for i in range(len(probes))]
    for probe, identifier in zip(probes, ids, strict=True):
        probe["probe_id"] = identifier
    return ids


def _invalid_observation(observed: NativeCalibrationReceipt, defect: str) -> NativeCalibrationReceipt:
    if defect == "candidate":
        assert observed.plan is not None
        candidate = observed.plan.candidate.model_copy(update={"source_revision": "2" * 40})
        assert observed.plan is not None
        return observed.model_copy(update={"plan": observed.plan.model_copy(update={"candidate": candidate})})
    overwrites: dict[str, dict[str, object]] = {
        "partial": {"results": observed.results[:-1]},
        "failed": {"status": "blocked"},
        "copied": {"judge_invocation_count": True},
    }
    return observed.model_copy(update=overwrites[defect])


def _change_source_after_review(monkeypatch: pytest.MonkeyPatch, entrypoint: Path, before: bytes) -> None:
    from skills_sdk.evaluation import quality_workflow as workflow

    original = workflow.assess_content_review

    def change_after_review(root: Path, *, source_revision: str, assessment: object) -> object:
        result = original(root, source_revision=source_revision, assessment=assessment)
        entrypoint.write_bytes(before + b"\nChanged.\n")
        return result

    monkeypatch.setattr(workflow, "assess_content_review", change_after_review)
