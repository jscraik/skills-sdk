"""Whole-plugin ten-case coverage joins without provider or runtime operations."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_matched_pair
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_plugin_scope import MatchedPluginCaseScope, MatchedPluginScope
from skills_sdk.models.plugin import PLUGIN_SCHEMA_URI
from skills_sdk.validation import validate_plugin_package


def _capture(root: Path, count: int, revision: str) -> dict[str, object]:
    """Use the accepted capture producer rather than constructing a fake file ledger."""
    root.mkdir()
    (root / "README.md").write_text("# Public matched fixture guidance\n", encoding="utf-8")
    _write_manifest(root)
    for index in range(count):
        _write_child(root, index)
    capture = validate_plugin_package(root, source_revision=revision)
    assert capture.status == "pass"
    return capture.model_dump(mode="json")


def _write_manifest(root: Path) -> None:
    manifest = {
        "$schema": PLUGIN_SCHEMA_URI,
        "name": "fixture-plugin",
        "version": "1.0.0",
        "description": "Synthetic matched fixture.",
    }
    (root / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")


def _write_child(root: Path, index: int) -> None:
    child = root / "skills" / f"skill-{index}"
    child.mkdir(parents=True)
    (child / "SKILL.md").write_text(
        f"---\nname: skill-{index}\ndescription: Synthetic fixture.\n---\n# Fixture\n", encoding="utf-8"
    )


def _scorer(candidate: object) -> dict[str, object]:
    """Retain child-bound declaration; this does not claim executed calibration."""
    return {
        "candidate": candidate,
        "scorer_id": "fixture-scorer",
        "scorer_type": "llm_judge",
        "version_or_digest": "v1",
        "pass_threshold": 0.5,
        "deterministic_checks_first": True,
        "calibration_required": True,
        "calibration_probe_ids": ["held-out-0"],
    }


def _fixture(tmp_path: Path, count: int = 2) -> dict[str, object]:
    """Freeze two captures and ten cases with explicit joins to existing coverage claims."""
    baseline = _capture(tmp_path / "baseline", count, "1" * 40)
    candidate = _capture(tmp_path / "candidate", count, "2" * 40)
    cases = [_scope_case(index, count, baseline, candidate) for index in range(10)]
    return {
        "baseline": baseline,
        "candidate": candidate,
        "cases": cases,
        "baseline_coverage": _coverage(baseline["candidate"]),
        "candidate_coverage": _coverage(candidate["candidate"]),
    }


def _scope_case(index: int, count: int, baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    driver = index % max(count, 1)
    path = f"skills/skill-{driver}"
    cross = count > 1 and index == 9
    return {
        "case_id": f"case-{index}",
        "scope": "cross_skill" if cross else "per_skill",
        "driver_skill_path": path,
        "selected_skill_paths": [f"skills/skill-{n}" for n in range(count)] if cross else [path],
        "baseline_scorer": _scorer(_driver_candidate(baseline, driver)),
        "candidate_scorer": _scorer(_driver_candidate(candidate, driver)),
        "claim_ids": [f"claim-{index}"],
    }


def _driver_candidate(capture: dict[str, Any], driver: int) -> dict[str, Any]:
    return capture["skills"][driver]["validation"]["candidate"] if capture["skills"] else capture["candidate"]


def _coverage(candidate: object) -> dict[str, Any]:
    return {
        "candidate": candidate,
        "scenario_set_id": "managed-ten",
        "claims": [{"id": f"claim-{index}", "statement": "Synthetic declared behaviour."} for index in range(10)],
        "mappings": [{"claim_id": f"claim-{index}", "case_ids": [f"case-{index}"]} for index in range(10)],
    }


@pytest.mark.parametrize("count", [1, 2, 9])
def test_complete_plugin_scope_accepts_bound_one_two_nine_children(tmp_path: Path, count: int) -> None:
    raw = _fixture(tmp_path, count)
    good = MatchedPluginScope.model_validate(raw)
    assert len(good.cases) == 10 and len(good.baseline.skills) == count
    assert MatchedPluginScope.model_validate(good) == good
    Draft202012Validator(MatchedPluginScope.model_json_schema()).validate(raw)
    assert good.baseline.candidate != good.candidate.candidate


@pytest.mark.parametrize("count", [0, 10])
def test_capacity_limitation_is_named_not_complete_coverage(tmp_path: Path, count: int) -> None:
    raw = _fixture(tmp_path, count)
    if count == 10:
        _fixture_mapping(_fixture_list(raw["cases"])[-1])["selected_skill_paths"] = ["skills/skill-0", "skills/skill-9"]
    with pytest.raises(ValidationError, match="matched_plugin_capacity") as rejected:
        MatchedPluginScope.model_validate(raw)
    assert rejected.value.errors()[0]["type"] == "matched_plugin_capacity"


@pytest.mark.parametrize(
    "kind",
    [
        "omission",
        "unknown",
        "duplicate",
        "cross",
        "wrong_child",
        "contract",
        "mode",
        "claim",
        "unmapped",
        "objective",
        "coverage_candidate",
        "gap",
        "padding",
    ],
)
@pytest.mark.parametrize("form", ["raw", "copy", "construct"])
def test_forged_scope_rejects_and_original_recovers(tmp_path: Path, kind: str, form: str) -> None:
    raw = _fixture(tmp_path)
    good = MatchedPluginScope.model_validate(raw)
    bad = deepcopy(raw)
    _forge_scope(bad, kind)
    forged = _forged_model(good, bad, form)
    with pytest.raises(ValueError):
        MatchedPluginScope.model_validate(forged)
    assert MatchedPluginScope.model_validate(good) == good


def _forge_scope(raw: dict[str, Any], kind: str) -> None:
    if kind == "omission":
        _omit_second_driver(raw)
    elif kind == "gap":
        _add_scope_gap(raw)
    elif kind in {"wrong_child", "contract", "mode", "unmapped", "objective", "coverage_candidate"}:
        _change_scoped_evidence(raw, kind)
    else:
        _change_case_coverage(raw["cases"], kind)


def _omit_second_driver(raw: dict[str, Any]) -> None:
    for case in raw["cases"]:
        if case["scope"] == "per_skill" and case["driver_skill_path"] == "skills/skill-1":
            case.update(
                driver_skill_path="skills/skill-0",
                selected_skill_paths=["skills/skill-0"],
                baseline_scorer=_scorer(_driver_candidate(raw["baseline"], 0)),
                candidate_scorer=_scorer(_driver_candidate(raw["candidate"], 0)),
            )


def _add_scope_gap(raw: dict[str, Any]) -> None:
    for name in ("baseline_coverage", "candidate_coverage"):
        raw[name]["gaps"] = [{"id": "open-gap", "reason": "Absent evidence.", "owner": "maintainer"}]
        raw[name]["mappings"][0].update(case_ids=[], gap_ids=["open-gap"])


def _change_scoped_evidence(raw: dict[str, Any], kind: str) -> None:
    first = raw["cases"][0]
    edits = {
        "wrong_child": (first["baseline_scorer"], "candidate", raw["baseline"]["candidate"]),
        "contract": (first["candidate_scorer"], "scorer_id", "other"),
        "mode": (raw["baseline"]["files"][0], "permission_mode", True),
        "unmapped": (raw["baseline_coverage"], "mappings", []),
        "objective": (raw["candidate_coverage"]["claims"][0], "statement", "Changed declared objective."),
        "coverage_candidate": (raw["baseline_coverage"], "candidate", raw["candidate"]["candidate"]),
    }
    target, key, value = edits[kind]
    target[key] = value


def _change_case_coverage(cases: list[dict[str, Any]], kind: str) -> None:
    if kind == "cross":
        last = cases[-1]
        last.update(scope="per_skill", selected_skill_paths=[last["driver_skill_path"]])
        return
    edits = {
        "unknown": (cases[-1], "selected_skill_paths", ["skills/skill-0", "skills/unknown"]),
        "duplicate": (cases[1], "case_id", cases[0]["case_id"]),
        "claim": (cases[0], "claim_ids", ["claim-1"]),
        "padding": (cases[0], "claim_ids", [" claim-0 "]),
    }
    target, key, value = edits[kind]
    target[key] = value


def _forged_model(good: BaseModel, bad: dict[str, Any], form: str) -> object:
    if form == "copy":
        return good.model_copy(update=bad)
    if form == "construct":
        return type(good).model_construct(**bad)
    return bad


def test_case_order_is_retained_for_plan_join_not_silently_sorted(tmp_path: Path) -> None:
    raw = _fixture(tmp_path)
    raw["cases"] = list(reversed(_fixture_list(raw["cases"])))
    scope = MatchedPluginScope.model_validate(raw)
    assert scope.cases[0].case_id == "case-9"
    _fixture_list(raw["cases"]).pop()
    with pytest.raises(ValueError):
        MatchedPluginScope.model_validate(raw)


def test_schema_rejects_malformed_mode_and_missing_cases(tmp_path: Path) -> None:
    raw = _fixture(tmp_path)
    validator = Draft202012Validator(MatchedPluginScope.model_json_schema())
    _fixture_mapping(_fixture_list(_fixture_mapping(raw["baseline"])["files"])[0])["permission_mode"] = True
    assert list(validator.iter_errors(raw))


@pytest.mark.parametrize("field", ["driver_skill_path", "selected_skill_paths"])
def test_raw_paths_cannot_be_trimmed_before_binding(tmp_path: Path, field: str) -> None:
    raw = _fixture(tmp_path)
    _fixture_mapping(_fixture_list(raw["cases"])[0])[field] = (
        " skills/skill-0 " if field == "driver_skill_path" else [" skills/skill-0 "]
    )
    with pytest.raises(ValueError):
        MatchedPluginScope.model_validate(raw)


def test_actual_nested_copied_capture_mode_forgery_rejects(tmp_path: Path) -> None:
    good = MatchedPluginScope.model_validate(_fixture(tmp_path))
    files = list(good.baseline.files)
    files[0] = files[0].model_copy(update={"permission_mode": True})
    forged_capture = good.baseline.model_copy(update={"files": tuple(files)})
    forged = good.model_copy(update={"baseline": forged_capture})
    with pytest.raises(ValueError):
        MatchedPluginScope.model_validate(forged)
    assert MatchedPluginScope.model_validate(good) == good


@pytest.mark.parametrize("reference", ["skills/skill-1/SKILL.md", "skills/skill-1/references/guide.md"])
@pytest.mark.parametrize("form", ["raw", "json", "copy", "construct"])
def test_case_references_cannot_select_an_unselected_child(tmp_path: Path, reference: str, form: str) -> None:
    scope = MatchedPluginScope.model_validate(_fixture(tmp_path))
    good = scope.cases[0]
    raw = good.model_dump(mode="json")
    raw["reference_paths"] = [reference]
    if form == "copy":
        forged: object = good.model_copy(update={"reference_paths": (reference,)})
    else:
        forged = _forged_model(good, raw, form)
    with pytest.raises(ValueError, match="selected child"):
        _validate_input_form(MatchedPluginCaseScope, raw, forged, form)
    Draft202012Validator(MatchedPluginCaseScope.model_json_schema()).validate(raw)
    _assert_valid_reference_neighbours(scope, reference)


def _assert_valid_reference_neighbours(scope: MatchedPluginScope, reference: str) -> None:
    good = scope.cases[0]
    safe = good.model_copy(update={"reference_paths": ("references/shared.md", "skills/skill-0/references/guide.MD")})
    assert MatchedPluginCaseScope.model_validate(safe) == safe
    cross = scope.cases[-1].model_copy(update={"reference_paths": (reference,)})
    if reference.endswith("SKILL.md"):
        with pytest.raises(ValueError, match="automatic selected entrypoints"):
            MatchedPluginCaseScope.model_validate(cross)
    else:
        assert MatchedPluginCaseScope.model_validate(cross) == cross


def test_registry_rejects_unselected_child_reference_and_recovers() -> None:
    good = _comparison_plan().model_dump(mode="json")
    forged = deepcopy(good)
    case = forged["plugin_scope"]["cases"][0]
    unselected = next(
        child
        for child in forged["plugin_scope"]["baseline"]["skills"]
        if child["path"] not in case["selected_skill_paths"]
    )
    case["reference_paths"] = [f"{unselected['path']}/SKILL.md"]
    with pytest.raises(ContractError):
        SchemaRegistry().validate("matched-comparison-plan.v1", forged)
    SchemaRegistry().validate("matched-comparison-plan.v1", good)


def _identical_scope(raw: dict[str, object]) -> dict[str, object]:
    """Bind every candidate-side field to the baseline, not an inconsistent forgery."""
    changed = deepcopy(raw)
    changed["candidate"] = deepcopy(changed["baseline"])
    changed["candidate_coverage"] = deepcopy(changed["baseline_coverage"])
    for item in _fixture_list(changed["cases"]):
        case = _fixture_mapping(item)
        case["candidate_scorer"] = deepcopy(case["baseline_scorer"])
    return changed


@pytest.mark.parametrize("form", ["raw", "json", "copy", "construct"])
def test_identical_complete_scope_rejects_and_distinct_original_recovers(form: str) -> None:
    good = _comparison_plan().plugin_scope
    raw = _identical_scope(good.model_dump(mode="json"))
    with pytest.raises(ValidationError, match="distinct complete candidate identities"):
        _validate_input_form(MatchedPluginScope, raw, _forged_model(good, raw, form), form)
    assert MatchedPluginScope.model_validate(good) == good


@pytest.mark.parametrize("form", ["raw", "json", "copy", "construct", "nested_copy"])
def test_identical_plan_cannot_report_improvement_and_corrected_plan_recovers(form: str) -> None:
    good = _comparison_plan()
    raw = good.model_dump(mode="json")
    raw["plugin_scope"] = _identical_scope(raw["plugin_scope"])
    raw["candidate_scenarios"] = deepcopy(raw["baseline_scenarios"])
    candidate = _forged_plan(good, raw, form)
    rejected = _assess_with_supplied_judgments(candidate, good, "baseline")
    assert rejected.status == "blocked" and rejected.plan is None
    assert rejected.blocker.code == "invalid_matched_judgments"
    with pytest.raises(ValidationError, match="distinct complete candidate identities"):
        _validate_input_form(MatchedComparisonPlan, raw, candidate, form)
    recovered = _assess_with_supplied_judgments(good, good, "candidate")
    assert recovered.status == "assessed" and recovered.decision == "candidate"


def test_packaged_schema_semantics_reject_identical_identities_and_recover() -> None:
    good = _comparison_plan().model_dump(mode="json")
    raw = deepcopy(good)
    raw["plugin_scope"] = _identical_scope(raw["plugin_scope"])
    raw["candidate_scenarios"] = deepcopy(raw["baseline_scenarios"])
    registry = SchemaRegistry()
    # Structural JSON Schema cannot express inequality between these nested identities.
    Draft202012Validator(registry.load("matched-comparison-plan.v1")).validate(raw)
    with pytest.raises(ContractError, match=r"^contract_validation_failed:"):
        registry.validate("matched-comparison-plan.v1", raw)
    registry.validate("matched-comparison-plan.v1", good)


@pytest.mark.parametrize("difference", ["revision", "content", "revision_and_content"])
def test_same_package_distinct_revision_or_content_remains_accepted(tmp_path: Path, difference: str) -> None:
    raw = _fixture(tmp_path)
    if difference != "revision":
        _recapture_modified_variant(tmp_path, raw, difference)
    good = MatchedPluginScope.model_validate(raw)
    left, right = good.baseline.candidate, good.candidate.candidate
    assert left is not None
    assert right is not None
    assert left.package_id == right.package_id and left != right
    assert left is not None
    assert right is not None
    assert (left.source_revision != right.source_revision) is (difference != "content")
    assert left is not None
    assert (left.content_sha256 != right.content_sha256) is (difference != "revision")
    assert MatchedPluginScope.model_validate_json(good.model_dump_json()) == good


def _recapture_modified_variant(tmp_path: Path, raw: dict[str, Any], difference: str) -> None:
    (tmp_path / "candidate" / "README.md").write_text("Candidate documentation.\n", encoding="utf-8")
    revision = raw["baseline"]["candidate"]["source_revision"] if difference == "content" else "2" * 40
    capture = validate_plugin_package(tmp_path / "candidate", source_revision=revision)
    assert capture.status == "pass"
    raw["candidate"] = capture.model_dump(mode="json")
    raw["candidate_coverage"]["candidate"] = raw["candidate"]["candidate"]
    children = {child["path"]: child["validation"]["candidate"] for child in raw["candidate"]["skills"]}
    for case in raw["cases"]:
        case["candidate_scorer"]["candidate"] = children[case["driver_skill_path"]]


def _forged_plan(good: MatchedComparisonPlan, raw: dict[str, Any], form: str) -> object:
    if form != "nested_copy":
        return _forged_model(good, raw, form)
    return good.model_copy(
        update={
            "plugin_scope": good.plugin_scope.model_copy(update=raw["plugin_scope"]),
            "candidate_scenarios": good.baseline_scenarios,
        }
    )


def _validate_input_form(model: type[BaseModel], raw: dict[str, Any], value: object, form: str) -> BaseModel:
    if form == "json":
        return model.model_validate_json(json.dumps(raw))
    return model.model_validate(value)


def _comparison_plan() -> MatchedComparisonPlan:
    from test_matched_comparison import _plan

    return _plan()


def _assess_with_supplied_judgments(supplied: object, original: MatchedComparisonPlan, right: str) -> Any:
    from test_matched_comparison import _judgment

    return assess_matched_pair(supplied, "local", _judgment(original, "baseline", 2.5), _judgment(original, right, 4.0))
