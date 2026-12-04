"""One candidate-bound offline intake-to-check journey through the public CLI."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_scorer_assessment import _case_for_probe, _package, _read_evals, _write_evals

from skills_sdk.cli import main as cli
from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_scorer_quality
from skills_sdk.models.local_check import LocalCheckResult

REVISION = "1" * 40


_INTAKE_CONTEXT = {
    "schema_version": "skill-package-intake-context/v1",
    "source_repository": "jscraik/skills-sdk",
    "source_revision": REVISION,
    "source_path": "tests/fixtures/synthetic-skill",
    "source_kind": "git",
    "owner": {
        "schema_version": "package-owner/v1",
        "owner": "sdk-tests",
        "maintainer": "sdk-tests",
        "ownership_state": "canonical",
        "rights": {
            "basis": "authored",
            "license": "Apache-2.0",
            "evidence_ref": "tests/fixtures/synthetic-skill/SKILL.md",
        },
    },
    "checks": {"identity": True, "provenance": True, "rights": True, "owner_unchanged": True},
}

_CASE_DETAILS = {
    "unit": "local check",
    "given": "A complete candidate is supplied.",
    "should": "Assess package-local evidence without executing a provider.",
    "realistic": True,
    "why_realistic": "Maintainers need a bounded preflight before any live evaluation.",
    "prompt": "Review this bounded candidate.",
    "reproduce": "skills-sdk check-local example",
    "eval_modes": ["release"],
    "deterministic_checks": {"forbidden_commands": ["rm -rf"]},
    "acceptance": [{"type": "expected_signal", "value": "bounded result"}],
}


def _fixture(root: Path) -> tuple[Path, Path]:
    """Write a synthetic ten-case package and intake context."""
    package = _package(root)
    _write_release_cases(package)
    context = root / "context.json"
    context.write_text(json.dumps(_INTAKE_CONTEXT), encoding="utf-8")
    return package, context


def _write_release_cases(package: Path) -> None:
    evals_path, payload = _read_evals(package)
    ids = [f"case-{index}" for index in range(10)]
    payload["release_scenario_sets"] = [
        {
            "id": "active-ten",
            "minimum_scenarios": 10,
            "target_scenarios": 10,
            "maximum_scenarios": 10,
            "groups": {"regular": ids[:8], "safety": ids[8:]},
        }
    ]
    payload["cases"] = [_release_case(index, case_id) for index, case_id in enumerate(ids)]
    evals_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def _release_case(index: int, case_id: str) -> dict[str, Any]:
    category = "pressure" if index >= 8 else "edge" if index == 7 else "happy"
    return {"id": case_id, "category": category, **deepcopy(_CASE_DETAILS)}


def _command(package: Path, context: Path) -> list[str]:
    """Build JSON CLI arguments for the fixture's explicit ten-case scenario set."""
    return ["check-local", str(package), "--context", str(context), "--scenario-set", "active-ten", "--json"]


def test_local_check_accepts_rejects_and_recovers_without_promotion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify scenario-count rejection and recovery preserve candidate binding and deny promotion."""
    package, context = _fixture(tmp_path)
    command = _command(package, context)
    _assert_passing_local_check(_run_local(command, capsys, 0))
    evals_path = package / "references" / "evals.yaml"
    original = _lower_scenario_target(evals_path)
    rejected = _run_local(command, capsys, 2)
    SchemaRegistry().validate("local-check.v1", rejected)
    assert rejected["blocked_stage"] == "scenario-quality"
    assert [stage["name"] for stage in rejected["stages"]] == ["intake", "validate", "scenario-quality"]
    evals_path.write_text(original, encoding="utf-8")
    assert _run_local(command, capsys, 0)["status"] == "local_checks_passed"


def _run_local(command: list[str], capsys: pytest.CaptureFixture[str], status: int) -> dict[str, Any]:
    assert main(command) == status
    return json.loads(capsys.readouterr().out)


def _assert_passing_local_check(accepted: dict[str, Any]) -> None:
    assert accepted["schema_version"] == "local-check/v1"
    SchemaRegistry().validate("local-check.v1", accepted)
    assert accepted["status"] == "local_checks_passed"
    assert [stage["name"] for stage in accepted["stages"]] == [
        "intake",
        "validate",
        "scenario-quality",
        "scorer-quality",
        "scorer-calibration",
    ]
    assert len({stage["receipt"]["candidate"]["content_sha256"] for stage in accepted["stages"]}) == 1
    assert accepted["promotion_authorized"] is accepted["execution_performed"] is False


def _lower_scenario_target(evals_path: Path) -> str:
    original = evals_path.read_text(encoding="utf-8")
    payload = yaml.safe_load(original)
    payload["release_scenario_sets"][0]["target_scenarios"] = 8
    _write_evals(evals_path, payload)
    return original


def test_local_check_envelope_rejects_unknown_fields_and_false_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package, context = _fixture(tmp_path)
    accepted = _run_local(_command(package, context), capsys, 0)
    registry = SchemaRegistry()
    with pytest.raises(ContractError):
        registry.validate("local-check.v1", {**accepted, "unknown": True})
    with pytest.raises(ContractError):
        registry.validate("local-check.v1", {**accepted, "stages": accepted["stages"][:-1]})
    _assert_complete_local_check_schema(Draft202012Validator(registry.load("local-check.v1")), accepted)


def _assert_complete_local_check_schema(direct: Draft202012Validator, accepted: dict[str, Any]) -> None:
    assert direct.is_valid(accepted)
    assert not direct.is_valid({"status": "local_checks_passed"})
    assert not direct.is_valid({**accepted, "stages": accepted["stages"][:-1]})
    assert not direct.is_valid({**accepted, "stages": list(reversed(accepted["stages"]))})
    assert not direct.is_valid({**accepted, "status": "blocked"})


def test_local_check_envelope_rejects_earlier_blocker_before_candidate_change(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package, context = _fixture(tmp_path)
    command = _command(package, context)
    accepted = _run_local(command, capsys, 0)
    _lower_scenario_target(package / "references" / "evals.yaml")
    blocked = _run_local(command, capsys, 2)
    later_stage = accepted["stages"][3]
    later_stage["receipt"]["candidate"]["content_sha256"] = "0" * 64
    blocked["stages"].append(later_stage)
    blocked["blocked_stage"] = "candidate_changed"
    with pytest.raises(ContractError):
        SchemaRegistry().validate("local-check.v1", blocked)


def test_local_check_revalidates_altered_stage_instances(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    package, context = _fixture(tmp_path)
    assert main(_command(package, context)) == 0
    accepted = LocalCheckResult.model_validate(json.loads(capsys.readouterr().out))
    forged = accepted.stages[1].model_copy(update={"receipt": accepted.stages[3].receipt})
    stages = (accepted.stages[0], forged, *accepted.stages[2:])
    with pytest.raises(ValidationError):
        LocalCheckResult(status="local_checks_passed", candidate=accepted.candidate, stages=stages)


def test_local_check_revalidates_altered_receipt_instances(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    package, context = _fixture(tmp_path)
    assert main(_command(package, context)) == 0
    accepted = LocalCheckResult.model_validate(json.loads(capsys.readouterr().out))
    forged_receipt = accepted.stages[3].receipt.model_copy(update={"calibration_probe_count": 0})
    forged_stage = accepted.stages[3].model_copy(update={"receipt": forged_receipt})
    stages = (*accepted.stages[:3], forged_stage, accepted.stages[4])
    with pytest.raises(ValidationError):
        LocalCheckResult(status="local_checks_passed", candidate=accepted.candidate, stages=stages)


def test_local_check_safe_context_read_unavailable_is_typed_blocker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return a typed context blocker when safe context reads are unavailable."""
    package, context = _fixture(tmp_path)
    monkeypatch.setattr(cli, "_read_intake_context", _unsupported_context_read)
    blocked = _run_local(_command(package, context), capsys, 2)
    SchemaRegistry().validate("local-check.v1", blocked)
    assert blocked["status"] == "blocked"
    assert blocked["blocked_stage"] == "context"
    assert blocked["stages"] == []
    assert blocked["blocker"]["code"] == "unsupported_context_read"


def _unsupported_context_read(_: Path) -> bytes:
    raise cli._UnsupportedContextRead("unsupported")


def test_local_check_revalidates_forged_context_blocker() -> None:
    """Reject a typed blocker carrying a non-portable evidence reference."""
    from skills_sdk.models.local_check import LocalCheckResult
    from skills_sdk.models.packaging import PackageReceiptBlocker

    blocker = PackageReceiptBlocker(code="unsupported_context_read", message="context unavailable")
    forged = blocker.model_copy(update={"evidence_refs": ((Path.cwd() / "host").as_posix(),)})
    with pytest.raises(ValidationError):
        LocalCheckResult(status="blocked", blocked_stage="context", blocker=forged)


def test_local_check_stops_before_evaluation_on_non_admit_intake(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stop after intake when an ownership change requires an owner decision."""
    package, context = _fixture(tmp_path)
    _set_owner_unchanged(context, False)
    blocked = _run_local(_command(package, context), capsys, 2)
    assert blocked["blocked_stage"] == "intake"
    assert [stage["name"] for stage in blocked["stages"]] == ["intake"]
    assert blocked["stages"][0]["receipt"]["decision"]["decision"] == "needs_owner_decision"
    assert blocked["promotion_authorized"] is False


def test_local_check_human_output_explains_blocked_intake_and_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package, context = _fixture(tmp_path)
    command = _command(package, context)[:-1]
    _set_owner_unchanged(context, False)
    assert main(command) == 2
    intake_output = capsys.readouterr().out
    assert "decision: needs_owner_decision" in intake_output and "decision_blocker:" in intake_output
    _set_owner_unchanged(context, True)
    _mutate_scorer_fixture(package / "references" / "evals.yaml", "invalid_direction")
    assert main(command) == 2
    check_output = capsys.readouterr().out
    assert "blocked_stage: scorer-quality" in check_output
    assert "calibration_expected_outcomes:" in check_output


def test_local_check_rejects_candidate_change_between_stages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Block validation when the package changes after intake."""
    package, context = _fixture(tmp_path)
    _change_candidate_during_validation(package, monkeypatch)
    blocked = _run_local(_command(package, context), capsys, 2)
    assert blocked["blocked_stage"] == "candidate_changed"
    assert [stage["name"] for stage in blocked["stages"]] == ["intake", "validate"]
    assert blocked["promotion_authorized"] is False


def _set_owner_unchanged(context: Path, unchanged: bool) -> None:
    payload = json.loads(context.read_text(encoding="utf-8"))
    payload["checks"]["owner_unchanged"] = unchanged
    context.write_text(json.dumps(payload), encoding="utf-8")


def _change_candidate_during_validation(package: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import skills_sdk.validation as validation

    original_validate = validation.validate_skill_package

    def changed_candidate(*args: Any, **kwargs: Any) -> object:
        entrypoint = package / "SKILL.md"
        entrypoint.write_text(entrypoint.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        return original_validate(*args, **kwargs)

    monkeypatch.setattr(validation, "validate_skill_package", changed_candidate)


@pytest.mark.parametrize(
    ("file_name", "mutate", "blocked_stage"),
    [
        ("references/evals.yaml", "invalid_direction", "scorer-quality"),
        ("references/scorer-calibration/manifest.json", "wrong_scorer", "scorer-calibration"),
    ],
)
def test_local_check_stops_at_scorer_stage_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], file_name: str, mutate: str, blocked_stage: str
) -> None:
    """Stop at the failing scorer stage and recover after its input is restored."""
    package, context = _fixture(tmp_path)
    path = package / file_name
    original = _mutate_scorer_fixture(path, mutate)
    command = _command(package, context)
    blocked = _run_local(command, capsys, 2)
    assert blocked["blocked_stage"] == blocked_stage
    assert blocked["stages"][-1]["receipt"]["status"] == "blocked"
    path.write_text(original, encoding="utf-8")
    assert _run_local(command, capsys, 0)["status"] == "local_checks_passed"


def _mutate_scorer_fixture(path: Path, mutation: str) -> str:
    original = path.read_text(encoding="utf-8")
    if mutation == "invalid_direction":
        replacement = original.replace("short_correct_wins", "verbose_wrong_wins")
    else:
        payload = json.loads(original)
        payload["scorer_id"] = "other-scorer"
        replacement = json.dumps(payload)
    path.write_text(replacement, encoding="utf-8")
    return original


@pytest.mark.parametrize(
    ("label", "score", "expected_status"),
    [
        ("fail", 0.2, "pass"),
        ("pass", 0.2, "blocked"),
        ("fail", 0.95, "blocked"),
        ("fail", None, "blocked"),
        (None, 0.2, "blocked"),
    ],
)
def test_directional_probe_accepts_consistent_losing_candidate_outcome(
    tmp_path: Path, label: str | None, score: float | None, expected_status: str
) -> None:
    """Accept a consistent losing-candidate outcome and reject contradictory labels or scores."""
    package = _package(tmp_path)
    evals_path, payload = _read_evals(package)
    case = _case_for_probe(payload, "short_correct_vs_verbose_wrong")
    case.update(expected_label=label, expected_score=score)
    _write_evals(evals_path, payload)
    result = assess_scorer_quality(package, source_revision=REVISION)
    assert result.status == expected_status
    assert ("calibration_expected_outcomes" in {finding.code for finding in result.findings}) is (
        expected_status == "blocked"
    )
