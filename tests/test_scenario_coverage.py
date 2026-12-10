"""Declared coverage audits through public model, schema, service and CLI seams."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_scenario_coverage
from skills_sdk.evaluation import quality as quality_module
from skills_sdk.models.coverage import ScenarioCoveragePlan, ScenarioCoverageResult
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.validation import validate_skill_package
from skills_sdk.validation.skill_package import SkillValidationPolicy

REVISION = "1" * 40


def package_and_plan(directory: Path) -> tuple[Path, dict[str, object]]:
    root = directory / "coverage-fixture"
    root.mkdir()
    (root / "SKILL.md").write_text("---\nname: coverage-fixture\ndescription: Audit fixtures.\n---\n")
    (root / "references").mkdir()
    (root / "references/evals.yaml").write_text(yaml.safe_dump(_eval_payload(root.name)))
    return root, _coverage_plan(_capture_candidate(root))


def _capture_candidate(root: Path) -> dict[str, object]:
    candidate = validate_skill_package(root, source_revision=REVISION).candidate
    assert candidate is not None
    return candidate.model_dump(mode="json")


def _coverage_case(index: int, category: str) -> dict[str, object]:
    return {
        "id": f"case-{index}",
        "category": category,
        "unit": "coverage",
        "given": "A checked candidate has declared claims.",
        "should": "Retain all cases and gaps.",
        "realistic": True,
        "why_realistic": "Maintainers audit coverage before execution.",
        "prompt": "Audit the supplied example.",
        "reproduce": "skills-sdk eval scenario-coverage",
        "eval_modes": ["release"],
        "deterministic_checks": {"forbidden_commands": ["rm -rf"]},
        "acceptance": [{"type": "expected_signal", "value": "coverage"}],
    }


def _eval_payload(name: str) -> dict[str, object]:
    categories = ("regression", "edge", *("happy",) * 8)
    cases = [_coverage_case(index, category) for index, category in enumerate(categories)]
    active = {
        "id": "active",
        "minimum_scenarios": 10,
        "target_scenarios": 10,
        "maximum_scenarios": 10,
        "cases": [case["id"] for case in cases],
    }
    return {"schema_version": "2.0", "skill_name": name, "cases": cases, "release_scenario_sets": [active]}


def _coverage_plan(candidate: dict[str, object]) -> dict[str, object]:
    return {
        "schema_version": "scenario-coverage-plan/v1",
        "candidate": candidate,
        "scenario_set_id": "active",
        "claims": [{"id": "claim-one", "statement": "Preserve the supplied candidate."}],
        "mappings": [{"claim_id": "claim-one", "case_ids": ["case-0"]}],
    }


def _audit(root: Path, plan: object) -> ScenarioCoverageResult:
    return assess_scenario_coverage(root, source_revision=REVISION, scenario_set_id="active", coverage_plan=plan)


def test_public_audit_rejection_and_recovery(tmp_path: Path) -> None:
    root, plan = package_and_plan(tmp_path)
    source = (root / "references/evals.yaml").read_bytes()
    bad = {**plan, "mappings": []}
    _verify_unmapped_plan_contract(bad)
    blocked = _audit(root, bad)
    assert blocked.status == "blocked"
    assert "unmapped_claim" in {item.code for item in blocked.findings}
    accepted = _audit(root, plan)
    assert accepted.status == "pass" and accepted.coverage_complete
    assert len(accepted.active_case_ids) == 10
    assert accepted.candidate == blocked.candidate
    assert not accepted.execution_performed and not accepted.promotion_authorized
    assert (root / "references/evals.yaml").read_bytes() == source
    _validate_coverage_results(blocked, accepted)


def _verify_unmapped_plan_contract(plan: object) -> None:
    ScenarioCoveragePlan.model_validate(plan)
    SchemaRegistry().validate("scenario-coverage-plan.v1", plan)


def _valid_coverage_plan(plan: object) -> ScenarioCoveragePlan:
    parsed = ScenarioCoveragePlan.model_validate(plan)
    SchemaRegistry().validate("scenario-coverage-plan.v1", parsed.model_dump(mode="json"))
    return parsed


def _validate_coverage_results(*results: ScenarioCoverageResult) -> None:
    for result in results:
        SchemaRegistry().validate("scenario-coverage.v1", result.model_dump(mode="json"))


def test_named_owned_gap_is_retained_not_promoted(tmp_path: Path) -> None:
    root, plan = package_and_plan(tmp_path)
    plan["gaps"] = [{"id": "missing-edge", "reason": "No current boundary case.", "owner": "maintainer"}]
    plan["mappings"] = [{"claim_id": "claim-one", "gap_ids": ["missing-edge"]}]
    result = _audit(root, plan)
    assert result.status == "pass"
    assert result.open_gap_ids == ("missing-edge",)
    assert not result.coverage_complete
    with pytest.raises(ValidationError):
        ScenarioCoverageResult.model_validate({**result.model_dump(mode="json"), "coverage_complete": True})


@pytest.mark.parametrize(
    "change",
    [
        {"claims": [{"id": "claim-one", "statement": "Preserve source."}] * 2},
        {
            "gaps": [{"id": "gap-one", "reason": "Missing case.", "owner": "maintainer"}] * 2,
            "mappings": [{"claim_id": "claim-one", "gap_ids": ["gap-one"]}],
        },
        {"mappings": [{"claim_id": "claim-one", "case_ids": ["case-0"]}] * 2},
        {"gaps": [{"id": "gap-one", "reason": "Missing case.", "owner": "maintainer"}]},
        {"mappings": [{"claim_id": "unknown", "case_ids": ["case-0"]}]},
        {"mappings": [{"claim_id": "claim-one", "case_ids": ["case-0", "case-0"]}]},
        {"mappings": [{"claim_id": "claim-one", "gap_ids": ["unknown-gap"]}]},
        {
            "gaps": [{"id": "gap-one", "reason": "Missing case.", "owner": "maintainer"}],
            "mappings": [{"claim_id": "claim-one", "gap_ids": ["gap-one", "gap-one"]}],
        },
        {"mappings": [{"claim_id": "claim-one"}]},
    ],
)
def test_contradictory_declarations_fail_contract_validation(tmp_path: Path, change: dict[str, object]) -> None:
    root, plan = package_and_plan(tmp_path)
    malformed = {**plan, **change}
    _assert_invalid_declaration(malformed)
    blocked = _audit(root, malformed)
    assert blocked.status == "blocked"
    assert "invalid_coverage_plan" in {finding.code for finding in blocked.findings}
    assert _audit(root, _valid_coverage_plan(plan)).status == "pass"


def _assert_invalid_declaration(plan: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ScenarioCoveragePlan.model_validate(plan)
    with pytest.raises(ValidationError):
        ScenarioCoveragePlan.model_validate_json(json.dumps(plan))
    with pytest.raises(ContractError):
        SchemaRegistry().validate("scenario-coverage-plan.v1", plan)


def test_forged_duplicate_declarations_are_revalidated(tmp_path: Path) -> None:
    root, plan = package_and_plan(tmp_path)
    forged = ScenarioCoveragePlan.model_validate(plan)
    object.__setattr__(forged, "claims", forged.claims * 2)
    with pytest.raises(ValidationError):
        ScenarioCoveragePlan.model_validate(forged)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("scenario-coverage-plan.v1", forged.model_dump(mode="json"))
    result = _audit(root, forged)
    assert result.status == "blocked"
    assert "invalid_coverage_plan" in {finding.code for finding in result.findings}


@pytest.mark.parametrize("paired_ids", [False, True])
def test_exact_active_case_identifiers_preserve_whitespace(tmp_path: Path, paired_ids: bool) -> None:
    root, plan = package_and_plan(tmp_path)
    path = _write_case_identifier(root, 1 if paired_ids else 0)
    source = path.read_bytes()
    plan["candidate"] = _capture_candidate(root)
    plan["mappings"] = [{"claim_id": "claim-one", "case_ids": [" case-0 "]}]
    result = _audit(root, plan)
    assert result.status == "pass"
    assert " case-0 " in result.active_case_ids
    assert result.plan is not None and result.plan.mappings[0].case_ids == (" case-0 ",)
    if paired_ids:
        assert "case-0" in result.active_case_ids
    SchemaRegistry().validate("scenario-coverage.v1", result.model_dump(mode="json"))
    assert path.read_bytes() == source


def _write_case_identifier(root: Path, index: int) -> Path:
    path = root / "references/evals.yaml"
    payload = yaml.safe_load(path.read_text())
    payload["cases"][index]["id"] = " case-0 "
    payload["release_scenario_sets"][0]["cases"][index] = " case-0 "
    path.write_text(yaml.safe_dump(payload))
    return path


@pytest.mark.parametrize("case_id", ["", " \t\n", 1])
def test_exact_case_identifier_rejects_empty_or_wrong_type(tmp_path: Path, case_id: object) -> None:
    _, plan = package_and_plan(tmp_path)
    plan["mappings"] = [{"claim_id": "claim-one", "case_ids": [case_id]}]
    with pytest.raises(ValidationError):
        ScenarioCoveragePlan.model_validate(plan)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("scenario-coverage-plan.v1", plan)


@pytest.mark.parametrize(
    "mapping",
    [
        {"claim_id": "unknown", "case_ids": ["case-0"]},
        {"claim_id": "claim-one", "case_ids": ["held-out-probe"]},
        {"claim_id": "claim-one", "case_ids": ["case-0", "case-0"]},
        {"claim_id": "claim-one", "gap_ids": ["undeclared"]},
        {"claim_id": "claim-one"},
    ],
)
def test_invalid_mapping_blocks(tmp_path: Path, mapping: dict[str, object]) -> None:
    root, plan = package_and_plan(tmp_path)
    plan["mappings"] = [mapping]
    result = _audit(root, plan)
    assert result.status == "blocked"
    with pytest.raises(ValidationError):
        ScenarioCoverageResult.model_validate({**result.model_dump(mode="json"), "status": "pass", "findings": []})


def test_stale_candidate_and_forged_plan_block(tmp_path: Path) -> None:
    root, plan = package_and_plan(tmp_path)
    typed = ScenarioCoveragePlan.model_validate(plan)
    object.__setattr__(typed.claims[0], "statement", [])
    invalid = _audit(root, typed)
    assert invalid.status == "blocked"
    assert "invalid_coverage_plan" in {item.code for item in invalid.findings}
    (root / "SKILL.md").write_text((root / "SKILL.md").read_text() + "Changed source.\n")
    stale = _audit(root, plan)
    assert stale.status == "blocked"
    assert "coverage_identity_mismatch" in {item.code for item in stale.findings}


@pytest.mark.parametrize(
    "change",
    [
        {"unexpected": True},
        {"claims": []},
        {"scenario_set_id": "other"},
        {"gaps": [{"id": "unused", "reason": "Needs proof.", "owner": "maintainer"}]},
        {"gaps": [{"id": "unowned", "reason": "Needs proof."}]},
        {"mappings": [{"claim_id": "claim-one", "case_ids": ["case-0"]}] * 2},
    ],
)
def test_malformed_or_contradictory_plan_blocks(tmp_path: Path, change: dict[str, object]) -> None:
    root, plan = package_and_plan(tmp_path)
    result = assess_scenario_coverage(
        root, source_revision=REVISION, scenario_set_id="active", coverage_plan={**plan, **change}
    )
    assert result.status == "blocked"
    assert not result.coverage_complete


def test_candidate_change_during_audit_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, plan = package_and_plan(tmp_path)
    _change_during_final_capture(root, monkeypatch)
    result = _audit(root, plan)
    assert result.status == "blocked"
    assert ("candidate_changed", "candidate changed during coverage assessment") in {
        (item.code, item.message) for item in result.findings
    }


def _change_during_final_capture(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = quality_module.validate_skill_package
    calls = 0

    def changing_validation(
        package_root: Path, *, source_revision: str, policy: SkillValidationPolicy | None = None
    ) -> SkillPackageValidation:
        nonlocal calls
        calls += 1
        if calls == 3:
            skill = root / "SKILL.md"
            skill.write_text(skill.read_text() + "Changed during audit.\n")
        return original(package_root, source_revision=source_revision, policy=policy)

    monkeypatch.setattr(quality_module, "validate_skill_package", changing_validation)


@pytest.mark.parametrize("json_output", [False, True])
def test_cli_safe_plan_read_and_corrected_input(tmp_path: Path, json_output: bool) -> None:
    root, plan = package_and_plan(tmp_path)
    path = tmp_path / "plan.json"
    args = _coverage_command(root, path, json_output)
    for data, expected in [("{", 2), (json.dumps(plan), 0)]:
        path.write_text(data)
        _assert_cli_outcome(args, expected, json_output)
    saved = tmp_path / "saved.json"
    path.rename(saved)
    path.symlink_to(saved)
    _assert_cli_outcome(args, 2, json_output)


def _coverage_command(root: Path, plan: Path, json_output: bool) -> list[str]:
    args = [sys.executable, "-m", "skills_sdk.cli.main", "eval", "scenario-coverage", str(root)]
    args.extend(["--source-revision", REVISION, "--scenario-set", "active", "--coverage-plan", str(plan)])
    if json_output:
        args.append("--json")
    return args


def _assert_cli_outcome(args: list[str], expected: int, json_output: bool) -> None:
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    assert result.returncode == expected, result.stderr
    status = "pass" if expected == 0 else "blocked"
    if json_output:
        assert json.loads(result.stdout)["status"] == status
    else:
        assert result.stdout.startswith(f"scenario-coverage: {status} (")
        assert "Traceback" not in result.stderr
