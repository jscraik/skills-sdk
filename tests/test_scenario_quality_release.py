from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_scenario_quality import REVISION, _assert_safe_messages, _case, _finding_by_code, _release_set, _skill

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import ScenarioQualityPolicy, assess_scenario_quality
from skills_sdk.models.scenario_quality import (
    ScenarioQualityAppliedPolicyV2,
    ScenarioQualityFinding,
    ScenarioQualityReceipt,
    ScenarioQualityReceiptV2,
)


def _varied_cases(count: int = 8, *, pressure: int = 6) -> list[dict[str, object]]:
    cases = [_case(f"case-{index}") for index in range(count)]
    cases[pressure]["category"] = "pressure"
    cases[pressure + 1]["category"] = "edge"
    return cases


def _case_ids(cases: list[dict[str, object]]) -> list[object]:
    return [case["id"] for case in cases]


def _release_payload(cases: list[dict[str, object]], *selectors: dict[str, object]) -> dict[str, object]:
    return {"schema_version": "2.0", "skill_name": "example", "release_scenario_sets": list(selectors), "cases": cases}


def _assess_release(
    tmp_path: Path, payload: dict[str, object], *, selector: str | None = "release", version: Literal["v1", "v2"] = "v1"
) -> ScenarioQualityReceipt | ScenarioQualityReceiptV2:
    root = _skill(tmp_path / "example", payload)
    return assess_scenario_quality(root, source_revision=REVISION, scenario_set_id=selector, contract_version=version)


def test_release_policy_is_explicit_and_selector_scoped(tmp_path: Path) -> None:
    cases = _varied_cases()
    payload = _release_payload(cases, _release_set(_case_ids(cases)))
    root = _skill(tmp_path / "example", payload)
    assert assess_scenario_quality(root, source_revision=REVISION, scenario_set_id="release").status == "pass"
    with pytest.raises(ValueError, match="fixed portable 5/8/10 and 1/1"):
        ScenarioQualityPolicy(minimum_release_cases=9)
    assert assess_scenario_quality(root, source_revision=REVISION, scenario_set_id="missing").status == "blocked"


@pytest.mark.parametrize(
    "mutation",
    [
        lambda selector: selector.pop("minimum_scenarios"),
        lambda selector: selector.update({"minimum_scenarios": True}),
        lambda selector: selector.update({"target_scenarios": 7}),
        lambda selector: selector.update({"maximum_scenarios": "10"}),
    ],
)
def test_release_policy_declarations_are_required_and_exact(
    tmp_path: Path, mutation: Callable[[dict[str, object]], object]
) -> None:
    cases = _varied_cases()
    selector = _release_set(_case_ids(cases))
    mutation(selector)
    payload = _release_payload(cases, selector)

    result = _assess_release(tmp_path, payload)

    assert result.status == "blocked"
    assert "invalid_scenario_set" in {finding.code for finding in result.findings}


def test_release_selector_accepts_canonical_flat_cases_shape(tmp_path: Path) -> None:
    cases = _varied_cases()
    payload = _release_payload(cases, _release_set(_case_ids(cases), flat=True))

    result = _assess_release(tmp_path, payload)

    assert result.status == "pass"


@pytest.mark.parametrize(
    ("scenario_set_id", "expected_status"), [(None, "pass"), ("historical", "pass"), ("release", "blocked")]
)
def test_v1_budget_is_scoped_to_selected_set(tmp_path: Path, scenario_set_id: str | None, expected_status: str) -> None:
    cases = _varied_cases(10)
    historical = _release_set(_case_ids(cases[:8]), set_id="historical")
    current = _release_set(_case_ids(cases), budget=(10, 10, 10))
    payload = _release_payload(cases, historical, current)

    result = _assess_release(tmp_path, payload, selector=scenario_set_id)

    assert result.status == expected_status
    if expected_status == "blocked":
        assert any(map(_reports_v1_budget, result.findings))
    else:
        assert result.scenario_count == (8 if scenario_set_id else 10)
        SchemaRegistry().validate("scenario-quality.v1", result.model_dump(mode="json"))


def _reports_v1_budget(finding: ScenarioQualityFinding) -> bool:
    return finding.code == "invalid_scenario_set" and finding.message.endswith("5/8/10")


def test_v2_selects_exactly_ten_from_larger_yaml_history(tmp_path: Path) -> None:
    root = _historical_skill(tmp_path)
    result = assess_scenario_quality(root, source_revision=REVISION, scenario_set_id="release", contract_version="v2")
    assert result.status == "pass"
    assert result.schema_version == "scenario-quality/v2"
    assert result.scenario_count == 10
    assert result.effective_policy.target_release_cases == 10
    SchemaRegistry().validate("scenario-quality.v2", result.model_dump(mode="json"))
    for invalid_payload in _invalid_v2_receipts(result.model_dump(mode="json")):
        _reject_v2_receipt(invalid_payload)
    assert assess_scenario_quality(root, source_revision=REVISION, contract_version="v2").status == "blocked"
    assert assess_scenario_quality(root, source_revision=REVISION, scenario_set_id="release").status == "blocked"


def _historical_skill(tmp_path: Path) -> Path:
    cases = _varied_cases(12, pressure=8)
    historical_set = _release_set(_case_ids(cases[:8]), set_id="historical")
    active_set = _release_set(_case_ids(cases[:10]), budget=(10, 10, 10))
    root = _skill(tmp_path / "example", _release_payload(cases, historical_set, active_set))
    history = root / "references/evals"
    history.mkdir()
    (history / "old-case.md").write_text("# Retained historical fixture\n", encoding="utf-8")
    return root


def _invalid_v2_receipts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    invalid = [{**payload, "scenario_count": 9}, {**payload, "effective_policy": {}}]
    for field in ("effective_policy", "pressure_or_regression_count", "negative_or_edge_count"):
        missing = dict(payload)
        del missing[field]
        invalid.append(missing)
    return invalid


def _reject_v2_receipt(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ScenarioQualityReceiptV2.model_validate(payload)
    assert list(Draft202012Validator(SchemaRegistry().load("scenario-quality.v2")).iter_errors(payload))


@pytest.mark.parametrize("selected_count", [9, 11])
def test_v2_rejects_non_ten_active_populations(tmp_path: Path, selected_count: int) -> None:
    cases = _varied_cases(selected_count, pressure=selected_count - 2)
    selector = _release_set(_case_ids(cases), budget=(10, 10, 10))
    result = _assess_release(tmp_path, _release_payload(cases, selector), version="v2")
    assert result.status == "blocked"
    assert result.scenario_count == selected_count
    assert "active_case_count" in {finding.code for finding in result.findings}


def test_v2_duplicate_selection_blocks_and_correction_retries_through_cli(tmp_path: Path) -> None:
    cases = _varied_cases(10, pressure=8)
    selected_ids = _case_ids(cases)
    duplicate = _release_set([*selected_ids[:9], selected_ids[8]], budget=(10, 10, 10))
    payload = _release_payload(cases, duplicate)
    root = _skill(tmp_path / "example", payload)
    blocked = _run_v2_quality(root)
    assert blocked.returncode == 2
    assert "duplicate_scenario_id" in {item["code"] for item in json.loads(blocked.stdout)["findings"]}
    payload["release_scenario_sets"] = [_release_set(selected_ids, budget=(10, 10, 10))]
    (root / "references/evals.yaml").write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    passed = _run_v2_quality(root)
    assert passed.returncode == 0, passed.stdout
    assert json.loads(passed.stdout)["scenario_count"] == 10


def _run_v2_quality(root: Path) -> subprocess.CompletedProcess[str]:
    command = ["skills-sdk", "eval", "scenario-quality", str(root), "--source-revision", REVISION]
    command.extend(["--scenario-set", "release", "--contract-version", "v2", "--json", "--robot"])
    return subprocess.run(command, check=False, capture_output=True, text=True, timeout=30)


def test_release_selection_rejects_smoke_only_cases(tmp_path: Path) -> None:
    cases = _varied_cases()
    for case in cases:
        case["eval_modes"] = ["smoke"]
    payload = _release_payload(cases, _release_set(_case_ids(cases)))
    result = _assess_release(tmp_path, payload)
    assert {finding.code for finding in result.findings} == {"release_case_not_eligible"}


@pytest.mark.parametrize("groups", [{"all": "case-0"}, {"all": [1]}, ["case-0"]])
def test_release_selector_rejects_malformed_groups_and_ids(tmp_path: Path, groups: object) -> None:
    selector = {**_release_set(["case-0"]), "groups": groups}
    payload = _release_payload([_case("case-0")], selector)
    result = _assess_release(tmp_path, payload)

    assert "invalid_scenario_set" in {finding.code for finding in result.findings}


def test_release_selection_reports_duplicate_source_and_selector_ids(tmp_path: Path) -> None:
    first = _case("duplicate", category="pressure")
    second = _case("duplicate", category="edge")
    payload = _release_payload([first, second], _release_set(["duplicate", "duplicate"]))
    result = _assess_release(tmp_path, payload)

    assert [finding.code for finding in result.findings].count("duplicate_scenario_id") == 2


def test_duplicate_release_set_identifiers_are_rejected(tmp_path: Path) -> None:
    cases = _varied_cases()
    selector = _release_set(_case_ids(cases))
    payload = _release_payload(cases, selector, _release_set(_case_ids(cases)))
    result = _assess_release(tmp_path, payload)
    assert "invalid_scenario_set" in {finding.code for finding in result.findings}


def test_duplicate_unselected_release_set_identifiers_are_rejected(tmp_path: Path) -> None:
    cases = _varied_cases()
    selected = _release_set(_case_ids(cases))
    duplicate = _release_set(_case_ids(cases), set_id="other")
    repeated = _release_set(_case_ids(cases), set_id="other")
    payload = _release_payload(cases, selected, duplicate, repeated)
    result = _assess_release(tmp_path, payload)
    assert "invalid_scenario_set" in {finding.code for finding in result.findings}


@pytest.mark.parametrize("scenario_set_id", [None, "release"])
def test_explicit_empty_release_sets_are_rejected(tmp_path: Path, scenario_set_id: str | None) -> None:
    payload = _release_payload([_case()])
    result = _assess_release(tmp_path, payload, selector=scenario_set_id)
    assert "invalid_scenario_set" in {finding.code for finding in result.findings}


def test_release_identifiers_are_canonical_and_schema_rejects_whitespace(tmp_path: Path) -> None:
    cases = _varied_cases()
    payload = _release_payload(cases, _release_set(_case_ids(cases), set_id=" release "))
    root = _skill(tmp_path / "example", payload)
    assert assess_scenario_quality(root, source_revision=REVISION, scenario_set_id=" release ").status == "blocked"

    valid_payload = assess_scenario_quality(root, source_revision=REVISION).model_dump(mode="json")
    valid_payload.update({"scope": "release", "scenario_set_id": "   ", "status": "blocked"})
    assert list(Draft202012Validator(SchemaRegistry().load("scenario-quality.v1")).iter_errors(valid_payload))


def test_release_policy_evidence_is_enforced_by_model_and_schema(tmp_path: Path) -> None:
    cases = _varied_cases()
    payload = _release_payload(cases, _release_set(_case_ids(cases)))
    receipt = _assess_release(tmp_path, payload).model_dump(mode="json")
    assert receipt["pressure_or_regression_count"] == 1
    assert receipt["negative_or_edge_count"] == 1
    for count in (1, 11):
        forged = {**receipt, "scenario_count": count}
        with pytest.raises(ValidationError):
            ScenarioQualityReceipt.model_validate(forged)
        assert list(Draft202012Validator(SchemaRegistry().load("scenario-quality.v1")).iter_errors(forged))


def test_release_selection_diagnostic_does_not_retain_unsafe_ids(tmp_path: Path) -> None:
    cases = _varied_cases()
    selected_ids = [*_case_ids(cases), "missing\ncase", "api_key=private-value"]
    payload = _release_payload(cases, _release_set(selected_ids))
    result = _assess_release(tmp_path, payload)
    finding = _finding_by_code(result, "unknown_scenario_id")
    _assert_safe_messages(finding.message, ("\n", "private-value"))
    assert json.dumps(r"missing\x0acase") in finding.message
    assert json.dumps("<redacted identifier>") in finding.message


@pytest.mark.parametrize("unsafe_identifier", ["release\x1b]52;c;payload\x07", "api_key=private-value"])
def test_unsafe_release_set_identifiers_are_rejected_without_retention(tmp_path: Path, unsafe_identifier: str) -> None:
    payload = _release_payload([_case()], _release_set(["happy"], set_id=unsafe_identifier))
    result = _assess_release(tmp_path, payload, selector=unsafe_identifier)
    assert result.status == "blocked" and result.scenario_set_id is None
    assert unsafe_identifier not in "\n".join(item.message for item in result.findings)
    assert "invalid_scenario_set" in {item.code for item in result.findings}


@pytest.mark.parametrize("identifier", ["case\nforged", "api_key=private-value", "ordinary-case"])
def test_release_ineligible_case_attribution_is_safe(tmp_path: Path, identifier: str) -> None:
    case = _case(identifier)
    case["eval_modes"] = ["smoke"]
    payload = _release_payload([case], _release_set([identifier]))
    result = _assess_release(tmp_path, payload)
    finding = _finding_by_code(result, "release_case_not_eligible")
    assert finding.case_id == ("ordinary-case" if identifier == "ordinary-case" else None)
    assert "private-value" not in result.model_dump_json()


def test_v2_policy_requires_every_field_on_wire() -> None:
    policy = {
        "minimum_release_cases": 10,
        "target_release_cases": 10,
        "maximum_release_cases": 10,
        "minimum_pressure_or_regression": 1,
        "minimum_negative_or_edge": 1,
    }
    receipt = _v2_receipt(policy)
    SchemaRegistry().validate("scenario-quality.v2", receipt)
    for omitted_field in (None, *policy):
        invalid_policy = {key: value for key, value in policy.items() if omitted_field and key != omitted_field}
        _reject_invalid_v2_policy(receipt, invalid_policy)


def _v2_receipt(policy: dict[str, int]) -> dict[str, Any]:
    return ScenarioQualityReceiptV2(
        scope="all",
        status="blocked",
        scenario_count=0,
        effective_policy=ScenarioQualityAppliedPolicyV2.model_validate(policy),
        findings=(ScenarioQualityFinding(code="missing_evals_yaml", message="No evaluation file."),),
    ).model_dump(mode="json")


def _reject_invalid_v2_policy(receipt: dict[str, Any], policy: dict[str, int]) -> None:
    invalid = {**receipt, "effective_policy": policy}
    with pytest.raises(ValidationError):
        ScenarioQualityAppliedPolicyV2.model_validate(policy)
    _reject_v2_receipt(invalid)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("scenario-quality.v2", invalid)
