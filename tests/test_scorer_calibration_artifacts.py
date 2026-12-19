"""Exercise held-out calibration evidence, artifact admission and recovery."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_scorer_assessment import (
    _CALIBRATION_PARAMETERS,
    _REVISION_1,
    _REVISION_2,
    _bundle,
    _codes,
    _package,
    _read_evals,
    _write_evals,
    _write_examples,
    _write_raw_artifact,
)

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_scorer_calibration, assess_scorer_quality
from skills_sdk.models.scorer_quality import (
    ScorerCalibrationReceipt,
)
from skills_sdk.models.validation import SkillPackageValidation


def test_false_positive_rejected_then_corrected(tmp_path: Path) -> None:
    package = _package(tmp_path)
    _bundle(package, false_positive=True)
    rejected = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert rejected.status == "blocked"
    assert "false_positive_limit" in _codes(rejected)
    _bundle(package)
    recovered = assess_scorer_calibration(package, source_revision=_REVISION_2)
    assert recovered.status == "pass"
    assert recovered.candidate != rejected.candidate


@pytest.mark.parametrize(("field", "value"), [("model", "other-judge"), ("temperature", 0.5), ("trial_count", 2)])
def test_held_out_judge_parameters_match_declaration_then_recover(tmp_path: Path, field: str, value: object) -> None:
    package = _package(tmp_path)
    _declare_judge(package)
    declared = assess_scorer_quality(package, source_revision=_REVISION_1)
    assert declared.status == "pass"
    assert declared.parameters is not None and declared.parameters.model == "local-fixture"
    assert assess_scorer_calibration(package, source_revision=_REVISION_1).status == "pass"
    _write_calibration_parameters(package, {**_CALIBRATION_PARAMETERS, field: value})
    rejected = assess_scorer_calibration(package, source_revision=_REVISION_2)
    assert rejected.status == "blocked"
    assert "judge_parameters_mismatch" in _codes(rejected)
    _write_calibration_parameters(package, _CALIBRATION_PARAMETERS)
    assert assess_scorer_calibration(package, source_revision="3" * 40).status == "pass"


def test_missing_raw_artifact_and_unsafe_example_path_block(tmp_path: Path) -> None:
    package = _package(tmp_path)
    raw = package / "references" / "scorer-calibration" / "raw" / "wrong.json"
    raw.unlink()
    missing = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert "raw_artifacts_present" in _codes(missing)
    _bundle(package)
    manifest_path = package / "references" / "scorer-calibration" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["examples_path"] = "../outside.jsonl"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    unsafe = assess_scorer_calibration(package, source_revision=_REVISION_2)
    assert "calibration_examples_parse" in _codes(unsafe)


def test_symlinked_manifest_blocks_without_following_it(tmp_path: Path) -> None:
    package = _package(tmp_path)
    manifest_path = package / "references" / "scorer-calibration" / "manifest.json"
    outside = tmp_path / "outside.json"
    outside.write_bytes(manifest_path.read_bytes())
    manifest_path.unlink()
    manifest_path.symlink_to(outside)
    receipt = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert receipt.status == "blocked"
    assert "symlink_not_allowed" in _codes(receipt)


def test_malformed_example_and_candidate_recovery(tmp_path: Path) -> None:
    package = _package(tmp_path)
    examples = package / "references" / "scorer-calibration" / "examples.jsonl"
    examples.write_text('{"id": "broken"\n', encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert "calibration_examples_parse" in _codes(blocked)
    _bundle(package)
    recovered = assess_scorer_calibration(package, source_revision=_REVISION_2)
    assert recovered.status == "pass"
    SchemaRegistry().validate("scorer-calibration.v1", recovered.model_dump(mode="json"))


def test_duplicate_held_out_example_and_forged_pass_rejected(tmp_path: Path) -> None:
    package = _package(tmp_path)
    accepted = assess_scorer_calibration(package, source_revision=_REVISION_1)
    payload = accepted.model_dump(mode="json")
    payload["confusion_matrix"]["fp"] = 1
    with pytest.raises(ValidationError):
        ScorerCalibrationReceipt.model_validate(payload)
    examples = package / "references" / "scorer-calibration" / "examples.jsonl"
    rows = examples.read_text(encoding="utf-8").splitlines()
    examples.write_text("\n".join([*rows, rows[0]]) + "\n", encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_2)
    assert "duplicate_calibration_example" in _codes(blocked)


def test_whitespace_equivalent_held_out_ids_block_then_recover(tmp_path: Path) -> None:
    package = _package(tmp_path)
    bundle = package / "references" / "scorer-calibration"
    examples = bundle / "examples.jsonl"
    rows = _read_examples(examples)
    duplicate = {**rows[0], "id": f" {rows[0]['id']} ", "raw_artifact": "raw/other.json"}
    _add_example(bundle, rows, duplicate)
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "duplicate_calibration_example" in _codes(blocked)
    _add_example(bundle, rows, {**duplicate, "id": "distinct"})
    assert assess_scorer_calibration(package, source_revision=_REVISION_2).status == "pass"


def test_artifact_path_alias_blocks_before_raw_reads_then_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _package(tmp_path)
    examples = package / "references" / "scorer-calibration" / "examples.jsonl"
    rows = _read_examples(examples)
    alias = {**rows[0], "id": "other", "raw_artifact": "raw//correct.json"}
    _write_examples(examples, [*rows, alias])
    reads = _observe_raw_reads(monkeypatch)
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "duplicate_calibration_example" in _codes(blocked)
    assert not reads
    _bundle(package)
    assert assess_scorer_calibration(package, source_revision=_REVISION_2).status == "pass"


@pytest.mark.parametrize(
    ("location", "constant", "expected_code"),
    [
        ("manifest.json", "NaN", "calibration_bundle_parse"),
        ("examples.jsonl", "Infinity", "calibration_examples_parse"),
        ("raw/correct.json", "-Infinity", "raw_artifacts_present"),
    ],
)
def test_nonstandard_json_constant_blocks_then_recovers(
    tmp_path: Path, location: str, constant: str, expected_code: str
) -> None:
    package = _package(tmp_path)
    path = package / "references" / "scorer-calibration" / location
    _write_nonstandard_json(path, constant)
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert expected_code in _codes(blocked)
    _bundle(package)
    assert assess_scorer_calibration(package, source_revision=_REVISION_2).status == "pass"


def test_raw_artifact_reads_share_one_candidate_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = _package(tmp_path)
    indexes = _observe_candidate_indexes(monkeypatch)
    raw_reads = _observe_raw_reads(monkeypatch)
    assert assess_scorer_calibration(package, source_revision=_REVISION_1).status == "pass"
    assert len(indexes) == 1
    assert len(raw_reads) == 2
    assert all(read.get("file_index") is indexes[0] for read in raw_reads)


def test_bundle_scorer_identity_must_match_candidate_declaration(tmp_path: Path) -> None:
    package = _package(tmp_path)
    manifest_path = package / "references" / "scorer-calibration" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["scorer_id"] = "different-scorer"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert "scorer_identity_mismatch" in _codes(blocked)


@pytest.mark.parametrize("invalid_version", [None, "   ", 7], ids=["missing", "blank", "numeric"])
def test_bundle_prompt_version_must_be_nonempty_text(tmp_path: Path, invalid_version: object) -> None:
    package = _package(tmp_path)
    manifest_path = package / "references" / "scorer-calibration" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if invalid_version is None:
        del manifest["prompt_version"]
    else:
        manifest["prompt_version"] = invalid_version
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "prompt_version_present" in _codes(blocked)
    _bundle(package)
    assert assess_scorer_calibration(package, source_revision=_REVISION_2).status == "pass"


def test_bundle_threshold_must_match_candidate_declaration(tmp_path: Path) -> None:
    package = _package(tmp_path)
    manifest_path = package / "references" / "scorer-calibration" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["threshold"] = 0.99
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "scorer_identity_mismatch" in _codes(blocked)


@pytest.mark.parametrize("target", ["manifest", "examples", "raw"])
def test_deeply_nested_json_returns_typed_blocker(tmp_path: Path, target: str) -> None:
    package = _package(tmp_path)
    bundle = package / "references" / "scorer-calibration"
    name, code = {
        "manifest": ("manifest.json", "calibration_bundle_parse"),
        "examples": ("examples.jsonl", "calibration_examples_parse"),
        "raw": ("raw/correct.json", "raw_artifacts_present"),
    }[target]
    nested = "[" * 20000 + "0" + "]" * 20000
    end = "\n" if target == "examples" else ""
    (bundle / name).write_text('{"extra":' + nested + "}" + end, encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert code in _codes(blocked)


def test_duplicate_rows_do_not_reread_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = _package(tmp_path)
    examples = package / "references" / "scorer-calibration" / "examples.jsonl"
    rows = examples.read_text(encoding="utf-8").splitlines()
    examples.write_text("\n".join([*rows, *([rows[0]] * 1000)]) + "\n", encoding="utf-8")
    reads = _observe_raw_reads(monkeypatch)
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert "duplicate_calibration_example" in _codes(blocked)
    assert not reads


def test_boolean_raw_score_blocks(tmp_path: Path) -> None:
    package = _package(tmp_path)
    raw_path = package / "references" / "scorer-calibration" / "raw" / "correct.json"
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    raw["score"] = True
    raw_path.write_text(json.dumps(raw), encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "raw_artifacts_match_examples" in _codes(blocked)


def test_unknown_manifest_policy_field_blocks(tmp_path: Path) -> None:
    package = _package(tmp_path)
    manifest_path = package / "references" / "scorer-calibration" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["minimum_true_positive"] = 20
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "unknown_calibration_bundle_field" in _codes(blocked)


def test_unknown_nested_judge_parameter_blocks_then_recovers(tmp_path: Path) -> None:
    package = _package(tmp_path)
    manifest_path = package / "references" / "scorer-calibration" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["parameters"]["temperatur"] = 0.5
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    blocked = assess_scorer_calibration(package, source_revision=_REVISION_1)
    assert blocked.status == "blocked"
    assert "judge_parameters_fields" in _codes(blocked)
    del manifest["parameters"]["temperatur"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    recovered = assess_scorer_calibration(package, source_revision=_REVISION_2)
    assert recovered.status == "pass"
    assert recovered.parameters is not None and recovered.parameters.temperature == 0


def _declare_judge(package: Path) -> None:
    path, payload = _read_evals(package)
    payload["scorer_quality"].update(
        scorer_type="llm_judge",
        parameters=_CALIBRATION_PARAMETERS,
        rationale_audit={"required": True, "sampled_count": 3},
    )
    _write_evals(path, payload)


def _write_calibration_parameters(package: Path, parameters: dict[str, Any]) -> None:
    path = package / "references" / "scorer-calibration" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["parameters"] = parameters
    path.write_text(json.dumps(manifest), encoding="utf-8")


def _read_examples(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _add_example(bundle: Path, rows: list[dict[str, Any]], added: dict[str, Any]) -> None:
    _write_raw_artifact(bundle / added["raw_artifact"], added)
    _write_examples(bundle / "examples.jsonl", [*rows, added])


def _observe_raw_reads(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    from skills_sdk.evaluation import calibration_artifacts

    original = calibration_artifacts.read_candidate_artifact
    raw_reads: list[dict[str, Any]] = []

    def tracked(root: Path, validation: SkillPackageValidation, path: str, **kwargs: Any) -> bytes:
        if "/raw/" in path:
            raw_reads.append(kwargs)
        return original(root, validation, path, **kwargs)

    monkeypatch.setattr(calibration_artifacts, "read_candidate_artifact", tracked)
    return raw_reads


def _write_nonstandard_json(path: Path, constant: str) -> None:
    text = path.read_text(encoding="utf-8")
    suffix = f', "supplemental": {constant}}}'
    if path.suffix == ".jsonl":
        first, rest = text.split("\n", 1)
        text = first[:-1] + suffix + "\n" + rest
    else:
        text = text[:-1] + suffix
    path.write_text(text, encoding="utf-8")


def _observe_candidate_indexes(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    from skills_sdk.evaluation import calibration_artifacts

    original_index = calibration_artifacts.index_candidate_files
    indexes: list[object] = []

    def tracked_index(validation: SkillPackageValidation) -> object:
        index = original_index(validation)
        indexes.append(index)
        return index

    monkeypatch.setattr(calibration_artifacts, "index_candidate_files", tracked_index)
    return indexes
