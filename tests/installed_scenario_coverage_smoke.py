"""Audit the installed wheel without importing a sibling project or pytest."""

from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from installed_observed_calibration_smoke import _fixture_list
from pydantic import ValidationError

import skills_sdk
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_scenario_coverage
from skills_sdk.models.coverage import ScenarioCoveragePlan
from skills_sdk.validation import validate_skill_package

REVISION = "1" * 40
SCENARIO_SET = "active"
PLAN_SCHEMA = "scenario-coverage-plan.v1"
SKILL = b"---\nname: coverage-fixture\ndescription: Audit fixtures.\n---\n"

SCENARIO_DETAILS = {
    "unit": "coverage",
    "given": "A supplied candidate has claims.",
    "should": "Retain all cases and gaps.",
    "realistic": True,
    "why_realistic": "Maintainers audit coverage before execution.",
    "prompt": "Audit the fixture.",
    "reproduce": "skills-sdk eval scenario-coverage",
    "eval_modes": ["release"],
    "deterministic_checks": {"forbidden_commands": ["rm -rf"]},
    "acceptance": [{"type": "expected_signal", "value": "coverage"}],
}


def check_plan_contract(plan: dict[str, object]) -> None:
    """Prove installed direct/registry contradiction rejection and recovery."""
    corrected = {**plan, "mappings": [_mapping("case-0")]}
    typed = ScenarioCoveragePlan.model_validate(corrected)
    registry = SchemaRegistry()
    registry.validate(PLAN_SCHEMA, typed.model_dump(mode="json"))
    malformed = {**corrected, "claims": typed.model_dump(mode="json")["claims"] * 2}
    _reject_duplicate_claims(registry, malformed)
    registry.validate(PLAN_SCHEMA, corrected)


def _reject_duplicate_claims(registry: SchemaRegistry, malformed: dict[str, object]) -> None:
    """Require both installed validation entrances to reject duplicate claims."""
    try:
        ScenarioCoveragePlan.model_validate(malformed)
    except ValidationError:
        _reject_duplicate_claims_in_registry(registry, malformed)
        return
    raise AssertionError("duplicate claims passed installed model validation")


def _reject_duplicate_claims_in_registry(registry: SchemaRegistry, malformed: dict[str, object]) -> None:
    try:
        registry.validate(PLAN_SCHEMA, malformed)
    except ContractError:
        return
    raise AssertionError("duplicate claims passed installed registry validation")


def _mapping(case_id: str) -> dict[str, object]:
    """Map the fixture claim to precisely the supplied case ID."""
    return {"claim_id": "preserve", "case_ids": [case_id]}


def _write_fixture(root: Path) -> None:
    """Create the controlled skill and cases for installed coverage assessment."""
    root.mkdir()
    (root / "SKILL.md").write_bytes(SKILL)
    (root / "references").mkdir()
    cases = [_scenario_case(index) for index in range(10)]
    payload = {
        "schema_version": "2.0",
        "skill_name": root.name,
        "cases": cases,
        "release_scenario_sets": [_scenario_set(cases)],
    }
    (root / "references/evals.yaml").write_text(yaml.safe_dump(payload))


def _scenario_case(index: int) -> dict[str, object]:
    """Provide a release case and preserve intentional whitespace in the edge case ID."""
    categories = {0: "regression", 1: "edge"}
    return {
        "id": " case-0 " if index == 1 else f"case-{index}",
        "category": categories.get(index, "happy"),
        **deepcopy(SCENARIO_DETAILS),
    }


def _scenario_set(cases: list[dict[str, object]]) -> dict[str, object]:
    """Bind the release set to all ten exact case IDs."""
    return {
        "id": SCENARIO_SET,
        "minimum_scenarios": 10,
        "target_scenarios": 10,
        "maximum_scenarios": 10,
        "cases": [case["id"] for case in cases],
    }


def _coverage_plan(root: Path) -> dict[str, object]:
    """Capture the fixture and declare one claim to exercise coverage mappings."""
    candidate = validate_skill_package(root, source_revision=REVISION).candidate
    assert candidate is not None
    return {
        "schema_version": "scenario-coverage-plan/v1",
        "candidate": candidate.model_dump(mode="json"),
        "scenario_set_id": SCENARIO_SET,
        "claims": [{"id": "preserve", "statement": "Preserve candidate bytes."}],
        "mappings": [],
    }


def _check_installed_routes(root: Path, plan: dict[str, object]) -> None:
    """Check missing and contradictory coverage, exact case IDs, and source immutability."""
    plan_path = root.parent / "plan.json"
    for change, expected in (
        ({"mappings": []}, "blocked"),
        ({"claims": _fixture_list(plan["claims"]) * 2}, "blocked"),
        ({"mappings": [_mapping("case-1")]}, "blocked"),
        ({"mappings": [_mapping(" case-0 ")]}, "pass"),
        ({"mappings": [_mapping("case-0")]}, "pass"),
    ):
        supplied = {**plan, **change}
        plan_path.write_text(json.dumps(supplied))
        _check_coverage_api(root, supplied, expected)
        _check_coverage_cli(root, plan_path, expected)
        assert (root / "SKILL.md").read_bytes() == SKILL


def _check_coverage_api(root: Path, supplied: dict[str, object], expected: str) -> None:
    """Verify installed API coverage preserves whitespace-sensitive case identities."""
    result = assess_scenario_coverage(
        root, source_revision=REVISION, scenario_set_id=SCENARIO_SET, coverage_plan=supplied
    )
    assert result.status == expected, result.model_dump(mode="json")
    assert {"case-0", " case-0 "}.issubset(result.active_case_ids)


def _check_coverage_cli(root: Path, plan: Path, expected: str) -> None:
    """Check installed JSON and human-readable decisions agree."""
    command = _coverage_command(root, plan)
    exit_code = 0 if expected == "pass" else 2
    parsed = subprocess.run([*command, "--json"], cwd=root.parent, capture_output=True, text=True, check=False)
    assert parsed.returncode == exit_code, parsed.stderr
    assert json.loads(parsed.stdout)["status"] == expected
    human = subprocess.run(command, cwd=root.parent, capture_output=True, text=True, check=False)
    assert human.returncode == exit_code, human.stderr
    assert human.stdout.startswith(f"scenario-coverage: {expected} (")
    assert "Traceback" not in human.stderr


def _coverage_command(root: Path, plan: Path) -> list[str]:
    """Build the installed scenario coverage invocation."""
    base = [sys.executable, "-m", "skills_sdk.cli.main", "eval", "scenario-coverage", str(root)]
    return [*base, "--source-revision", REVISION, "--scenario-set", SCENARIO_SET, "--coverage-plan", str(plan)]


def main() -> int:
    """Run the contract and coverage checks in isolation with the installed wheel."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    with TemporaryDirectory(prefix="sdk-coverage-") as directory:
        root = Path(directory).resolve() / "coverage-fixture"
        _write_fixture(root)
        plan = _coverage_plan(root)
        check_plan_contract(plan)
        _check_installed_routes(root, plan)
    print("installed scenario-coverage API and CLI: pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
