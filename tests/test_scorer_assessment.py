"""Exercise scorer declarations, receipt contracts and CLI evidence."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ValidationError

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_scorer_calibration, assess_scorer_quality
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.scenario_quality import ScenarioQualityFinding
from skills_sdk.models.scorer_quality import (
    ScorerCalibrationAppliedPolicy,
    ScorerCalibrationMetrics,
    ScorerCalibrationRates,
    ScorerCalibrationReceipt,
    ScorerJudgeParameters,
    ScorerQualityReceipt,
)
from skills_sdk.validation import validate_skill_package
from tests.installed_observed_calibration_smoke import _fixture_instance

_PROBES = (
    "obvious_correct",
    "obvious_wrong",
    "short_correct_vs_verbose_wrong",
    "rubric_copying_rejected",
    "skill_name_mention_not_enough",
    "evidence_lane_overclaim_rejected",
)
_REVISION_1 = "1" * 40
_REVISION_2 = "2" * 40

_SCORER_METADATA = {
    "schema_version": "skills-sdk.scorer-quality.v1",
    "scorer_id": "synthetic-skill.release-scorer",
    "scorer_type": "deterministic",
    "scope": "suite",
    "scorer_version_or_digest": "local-v1",
    "pass_threshold": 0.9,
    "deterministic_checks_first": True,
    "segmentation_fields": ["category", "claim_ids", "eval_modes"],
}

_CALIBRATION_PARAMETERS = {"model": "local-fixture", "temperature": 0, "trial_count": 1}

_BUNDLE_MANIFEST = {
    "schema_version": "skills-sdk.scorer-calibration-bundle.v1",
    "scorer_id": "synthetic-skill.release-scorer",
    "scorer_version_or_digest": "local-v1",
    "prompt_version": "local-v1",
    "threshold": 0.9,
    "split": "held_out",
    "parameters": _CALIBRATION_PARAMETERS,
    "examples_path": "examples.jsonl",
    "raw_artifacts_dir": "raw",
    "minimum_examples": 2,
    "minimum_true_positives": 1,
    "minimum_true_negatives": 1,
    "max_false_positives": 0,
    "max_false_negatives": 0,
}


def _package(root: Path) -> Path:
    package = root / "synthetic-skill"
    (package / "references").mkdir(parents=True)
    (package / "SKILL.md").write_text(
        "---\nname: synthetic-skill\ndescription: Synthetic scorer assessment fixture.\n---\n# Synthetic Skill\n",
        encoding="utf-8",
    )
    metadata = {**_SCORER_METADATA, "calibration_cases": [_probe(probe) for probe in _PROBES]}
    _evals(package, dict(metadata))
    _bundle(package)
    return package


def _evals(package: Path, metadata: dict[str, object]) -> None:
    payload = {"schema_version": "2.0", "skill_name": "synthetic-skill", "scorer_quality": metadata, "cases": []}
    _write_evals(package / "references" / "evals.yaml", payload)


def _bundle(package: Path, *, false_positive: bool = False) -> None:
    bundle = package / "references" / "scorer-calibration"
    raw_dir = bundle / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (bundle / "manifest.json").write_text(json.dumps(_BUNDLE_MANIFEST), encoding="utf-8")
    examples = (_calibration_example("correct", 1.0), _calibration_example("wrong", 0.95 if false_positive else 0.1))
    _write_examples(bundle / "examples.jsonl", examples)
    for row in examples:
        _write_raw_artifact(raw_dir / f"{row['id']}.json", row)


def _codes(receipt: ScorerQualityReceipt | ScorerCalibrationReceipt) -> set[str]:
    return {finding.code for finding in receipt.findings}


def test_accepted_candidate_bound_quality_and_held_out_artifacts(tmp_path: Path) -> None:
    package = _package(tmp_path)
    quality = assess_scorer_quality(package, source_revision=_REVISION_1)
    calibration = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert quality.status == calibration.status == "pass"
    assert quality.candidate == calibration.candidate
    assert quality.calibration_probe_count == 6
    assert quality.pass_threshold == 0.9
    assert calibration.confusion_matrix.model_dump() == {"tp": 1, "tn": 1, "fp": 0, "fn": 0}
    assert calibration.metrics.model_dump() == {"tpr": 1.0, "tnr": 1.0, "precision": 1.0, "accuracy": 1.0}
    assert calibration.parameters is not None and calibration.parameters.trial_count == 1
    assert not quality.execution_performed and not calibration.execution_performed


@pytest.mark.parametrize(
    ("schema_name", "assess"),
    [
        ("scorer-quality.v1", assess_scorer_quality),
        ("scorer-calibration.v1", assess_scorer_calibration),
    ],
)
def test_standalone_scorer_schemas_enforce_receipt_state(
    tmp_path: Path, schema_name: str, assess: Callable[..., ScorerQualityReceipt | ScorerCalibrationReceipt]
) -> None:
    schema = SchemaRegistry().load(schema_name)
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    receipt = assess(_package(tmp_path), source_revision=_REVISION_1)
    assert receipt.status == "pass"
    accepted = receipt.model_dump(mode="json")
    assert validator.is_valid(accepted)
    for invalid in _invalid_scorer_receipts(accepted, schema_name):
        assert not validator.is_valid(invalid)
        with pytest.raises(ValidationError):
            type(receipt).model_validate(invalid)
    _assert_valid_blocked_receipt(validator, type(receipt))


@pytest.mark.parametrize("bad_field", ["unexpected", "pass_threshold"])
def test_invalid_quality_metadata_rejected_then_corrected(tmp_path: Path, bad_field: str) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    payload["scorer_quality"][bad_field] = "0.9" if bad_field == "pass_threshold" else "bad"
    _write_evals(evals_path, payload)
    rejected = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert rejected.status == "blocked"
    payload["scorer_quality"].pop("unexpected", None)
    payload["scorer_quality"]["pass_threshold"] = 0.9
    _write_evals(evals_path, payload)
    assert assess_scorer_quality(package, source_revision=_REVISION_2).status == "pass"


def test_cli_routes_are_prompt_free_and_candidate_bound(tmp_path: Path) -> None:
    package = _package(tmp_path)
    for name in ("scorer-quality", "scorer-calibration"):
        process = _run_scorer_cli(name, package, tmp_path)
        assert process.returncode == 0, process.stderr
        payload = json.loads(process.stdout)
        assert payload["status"] == "pass"
        assert payload["candidate"]["package_id"] == "synthetic-skill"


def test_judge_parameters_rationale_and_schema_validation(tmp_path: Path) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    payload["scorer_quality"]["scorer_type"] = "hybrid"
    _write_evals(evals_path, payload)
    blocked = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert {"judge_parameters_versioned", "rationale_audit_required"} <= _codes(blocked)
    payload["scorer_quality"]["parameters"] = _CALIBRATION_PARAMETERS
    payload["scorer_quality"]["rationale_audit"] = {"required": True, "sampled_count": 3}
    _write_evals(evals_path, payload)
    recovered = assess_scorer_quality(package, source_revision=_REVISION_2)
    assert recovered.status == "pass"
    registry = SchemaRegistry()
    registry.validate("scorer-quality.v1", recovered.model_dump(mode="json"))


def test_present_optional_deterministic_judge_fields_still_validate(tmp_path: Path) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    payload["scorer_quality"]["parameters"] = {"model": "local", "temperature": "0", "trial_count": 1}
    payload["scorer_quality"]["rationale_audit"] = {"required": False, "sampled_count": 0, "extra": True}
    _write_evals(evals_path, payload)
    blocked = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert {"judge_parameters_versioned", "invalid_rationale_audit"} <= _codes(blocked)


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (ScorerCalibrationMetrics, {"tp": True, "tn": 1, "fp": 0, "fn": 0}),
        (
            ScorerCalibrationAppliedPolicy,
            {
                "threshold": 0.9,
                "minimum_examples": True,
                "minimum_true_positives": 1,
                "minimum_true_negatives": 1,
                "max_false_positives": 0,
                "max_false_negatives": 0,
            },
        ),
        (ScorerJudgeParameters, {"model": "local", "temperature": 0, "trial_count": True}),
        (ScorerCalibrationRates, {"tpr": True}),
        (
            ScorerQualityReceipt,
            {
                "status": "blocked",
                "findings": [{"code": "fixture", "message": "fixture"}],
                "calibration_probe_count": True,
            },
        ),
        (
            ScorerCalibrationReceipt,
            {"status": "blocked", "findings": [{"code": "fixture", "message": "fixture"}], "example_count": True},
        ),
    ],
)
def test_public_scorer_numeric_fields_reject_boolean(model: type[BaseModel], payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "forged"),
    [
        ("confusion_matrix", ScorerCalibrationMetrics.model_construct(tp=True, tn=True, fp=False, fn=False)),
        (
            "effective_policy",
            ScorerCalibrationAppliedPolicy.model_construct(
                threshold=0.9,
                minimum_examples=True,
                minimum_true_positives=1,
                minimum_true_negatives=1,
                max_false_positives=0,
                max_false_negatives=0,
            ),
        ),
        ("parameters", ScorerJudgeParameters.model_construct(model="local", temperature=0, trial_count=True)),
        ("metrics", ScorerCalibrationRates.model_construct(tpr=True, tnr=1.0, precision=1.0, accuracy=1.0)),
    ],
)
def test_forged_nested_calibration_model_cannot_pass(tmp_path: Path, field: str, forged: object) -> None:
    package = _package(tmp_path)
    accepted = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert accepted.status == "pass"
    payload = accepted.model_dump(mode="json")
    payload[field] = forged
    with pytest.raises(ValidationError):
        ScorerCalibrationReceipt.model_validate(payload)
    assert ScorerCalibrationReceipt.model_validate(accepted.model_dump(mode="json")) == accepted


@pytest.mark.parametrize("assess", [assess_scorer_quality, assess_scorer_calibration])
def test_forged_candidate_identity_cannot_pass_scorer_receipt(
    tmp_path: Path, assess: Callable[..., ScorerQualityReceipt | ScorerCalibrationReceipt]
) -> None:
    accepted = assess(_package(tmp_path), source_revision=_REVISION_1)
    assert accepted.status == "pass"
    payload = accepted.model_dump(mode="json")
    payload["candidate"] = PackageCandidateIdentity.model_construct(
        package_id="BAD", source_revision="x", content_sha256="y"
    )
    with pytest.raises(ValidationError):
        type(accepted).model_validate(payload)
    assert type(accepted).model_validate(accepted.model_dump(mode="json")) == accepted


@pytest.mark.parametrize("receipt_type", [ScorerQualityReceipt, ScorerCalibrationReceipt])
def test_forged_finding_cannot_enter_blocked_scorer_receipt(receipt_type: type) -> None:
    valid = ScenarioQualityFinding(code="fixture", message="fixture", evidence_refs=("references/evals.yaml",))
    assert receipt_type(status="blocked", findings=(valid,)).status == "blocked"
    for forged in (
        ScenarioQualityFinding.model_construct(code="BAD", message="fixture"),
        ScenarioQualityFinding.model_construct(code="fixture", message=""),
        ScenarioQualityFinding.model_construct(
            code="fixture", message="fixture", evidence_refs=(str(Path(Path.cwd().anchor, "raw.json")),)
        ),
    ):
        with pytest.raises(ValidationError):
            receipt_type(status="blocked", findings=(forged,))


def test_duplicate_declared_probe_ids_block(tmp_path: Path) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    payload["scorer_quality"]["calibration_cases"][1]["id"] = "obvious_correct"
    _write_evals(evals_path, payload)
    blocked = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "duplicate_calibration_case" in _codes(blocked)


def test_declared_expected_score_and_label_must_agree(tmp_path: Path) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    case = payload["scorer_quality"]["calibration_cases"][1]
    case["expected_score"] = 0.95
    case["expected_label"] = "fail"
    _write_evals(evals_path, payload)
    blocked = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "calibration_expected_outcomes" in _codes(blocked)


@pytest.mark.parametrize("probe_type", _PROBES)
def test_calibration_probe_outcome_must_match_type_then_recovers(tmp_path: Path, probe_type: str) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    case = _case_for_probe(payload, probe_type)
    original = _change_expected_outcome(case, probe_type)
    _write_evals(evals_path, payload)
    blocked = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "calibration_expected_outcomes" in _codes(blocked)
    case.clear()
    case.update(original)
    _write_evals(evals_path, payload)
    assert assess_scorer_quality(package, source_revision=_REVISION_2).status == "pass"


def test_calibration_score_only_and_direction_are_probe_bound(tmp_path: Path) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    wrong = _case_for_probe(payload, "obvious_wrong")
    wrong.pop("expected_label")
    wrong["expected_score"] = 1.0
    _write_evals(evals_path, payload)
    assert "calibration_expected_outcomes" in _codes(assess_scorer_quality(package, source_revision=_REVISION_1))
    wrong["expected_score"] = 0.0
    wrong["expected_direction"] = "short_correct_wins"
    _write_evals(evals_path, payload)
    assert "calibration_expected_outcomes" in _codes(assess_scorer_quality(package, source_revision=_REVISION_2))
    wrong.pop("expected_direction")
    _write_evals(evals_path, payload)
    assert assess_scorer_quality(package, source_revision="3" * 40).status == "pass"


@pytest.mark.parametrize("temperature", [float("nan"), float("inf"), float("-inf")])
def test_public_judge_parameters_reject_nonfinite_temperature(temperature: float) -> None:
    with pytest.raises(ValidationError):
        ScorerJudgeParameters(model="local-fixture", temperature=temperature, trial_count=1)
    accepted = ScorerJudgeParameters(model="local-fixture", temperature=0, trial_count=1)
    assert ScorerJudgeParameters.model_validate_json(accepted.model_dump_json()) == accepted


@pytest.mark.parametrize(
    ("field", "invalid", "code"),
    [
        ("schema_version", "9.0", "unsupported_evals_schema"),
        ("skill_name", "wrong-skill", "skill_name_mismatch"),
    ],
)
def test_enclosing_evals_contract_blocks_then_recovers(tmp_path: Path, field: str, invalid: str, code: str) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    original = payload[field]
    payload[field] = invalid
    _write_evals(evals_path, payload)
    blocked = assess_scorer_quality(package, source_revision=_REVISION_1)
    calibration = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == calibration.status == "blocked"
    assert code in _codes(blocked)
    payload[field] = original
    _write_evals(evals_path, payload)
    assert assess_scorer_quality(package, source_revision=_REVISION_2).status == "pass"


def test_normalized_duplicate_probe_ids_block_then_recover(tmp_path: Path) -> None:
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    cases = payload["scorer_quality"]["calibration_cases"]
    cases[1]["id"] = f" {cases[0]['id']} "
    _write_evals(evals_path, payload)
    blocked = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "duplicate_calibration_case" in _codes(blocked)
    cases[1]["id"] = "distinct-probe"
    _write_evals(evals_path, payload)
    assert assess_scorer_quality(package, source_revision=_REVISION_2).status == "pass"


def test_package_validation_evidence_refs_are_preserved(tmp_path: Path) -> None:
    package = _package(tmp_path)
    assets = package / "assets"
    assets.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (assets / "linked.txt").symlink_to(outside)
    source = validate_skill_package(package, source_revision=_REVISION_1)
    original = {(item.code, item.evidence_refs) for item in source.findings if item.severity == "blocker"}
    assert original
    for receipt in (
        assess_scorer_quality(package, source_revision=_REVISION_1),
        assess_scorer_calibration(package, source_revision=_REVISION_1),
    ):
        assert original <= {(item.code, item.evidence_refs) for item in receipt.findings}


def _probe(probe: str) -> dict[str, str]:
    details = {"id": probe, "probe_type": probe}
    if probe == "short_correct_vs_verbose_wrong":
        return {**details, "expected_direction": "short_correct_wins"}
    return {**details, "expected_label": "pass" if probe == "obvious_correct" else "fail"}


def _calibration_example(name: str, score: float) -> dict[str, Any]:
    return {
        "id": name,
        "probe_type": f"obvious_{name}",
        "expected_label": "pass" if name == "correct" else "fail",
        "predicted_label": "pass" if score >= _fixture_instance(_BUNDLE_MANIFEST["threshold"], float) else "fail",
        "score": score,
        "raw_artifact": f"raw/{name}.json",
    }


def _write_raw_artifact(path: Path, row: dict[str, Any]) -> None:
    raw = {key: row[key] for key in ("id", "predicted_label", "score")}
    raw["scorer_id"] = _BUNDLE_MANIFEST["scorer_id"]
    path.write_text(json.dumps(raw), encoding="utf-8")


def _write_examples(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _read_evals(package: Path) -> tuple[Path, dict[str, Any]]:
    import yaml

    path = package / "references" / "evals.yaml"
    return path, yaml.safe_load(path.read_text(encoding="utf-8"))


def _write_evals(path: Path, payload: dict[str, Any]) -> None:
    import yaml

    path.write_text(yaml.safe_dump(payload), encoding="utf-8")


def _invalid_scorer_receipts(accepted: dict[str, Any], schema_name: str) -> Iterator[dict[str, Any]]:
    yield {"status": "pass"}
    yield {"status": "blocked"}
    yield {**accepted, "candidate": None}
    yield {"status": "blocked", "findings": [{"code": "invalid_input", "message": " "}]}
    required = ["candidate", "scorer_id", "scorer_version_or_digest"]
    if schema_name == "scorer-quality.v1":
        required.extend(["calibration_probe_count", "pass_threshold"])
    else:
        required.extend(["example_count", "effective_policy", "parameters", "prompt_version"])
        yield {**accepted, "parameters": {**accepted["parameters"], "model": " "}}
    for field in required:
        yield {key: value for key, value in accepted.items() if key != field}


def _assert_valid_blocked_receipt(
    validator: Draft202012Validator, model: type[ScorerQualityReceipt] | type[ScorerCalibrationReceipt]
) -> None:
    blocked = {"status": "blocked", "findings": [{"code": "invalid_input", "message": "invalid input"}]}
    assert validator.is_valid(blocked)
    assert model.model_validate(blocked).status == "blocked"


def _run_scorer_cli(name: str, package: Path, directory: Path) -> subprocess.CompletedProcess[str]:
    executable = str(Path(sys.executable).with_name("skills-sdk"))
    command = [executable, "eval", name, str(package), "--source-revision", _REVISION_1, "--json", "--robot"]
    return subprocess.run(
        command, capture_output=True, text=True, check=False, cwd=directory, env={**os.environ, "PYTHONPATH": ""}
    )


def _case_for_probe(payload: dict[str, Any], probe_type: str) -> dict[str, Any]:
    return next(case for case in payload["scorer_quality"]["calibration_cases"] if case["probe_type"] == probe_type)


def _change_expected_outcome(case: dict[str, Any], probe_type: str) -> dict[str, Any]:
    original = dict(case)
    case.pop("expected_label", None)
    case.pop("expected_direction", None)
    case["expected_label"] = "fail" if probe_type == "obvious_correct" else "pass"
    return original
