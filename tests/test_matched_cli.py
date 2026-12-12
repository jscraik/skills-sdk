"""Real matched CLI assessment boundaries and corrected-input recovery."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from matched_execution_fixtures import MatchedProvider
from test_matched_comparison import _judgment, _plan
from test_matched_execution import _matched
from test_matched_handoff import _journey
from test_matched_offline_cli import _execution_payload, _invoke_case, _mode_plan, _offline_command, _pairs, _run

from skills_sdk.cli.main import main
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import prepare_matched_cloud_handoff
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_mapping


def test_matched_assessment_cli_rejects_and_recovers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    payload = _assessment_payload()
    source = tmp_path / "input.json"
    command = ["eval", "matched-assessment", "--input", str(source), "--json", "--robot"]
    _exercise_assessment_shapes(command, source, payload, capsys)
    source.write_text('{"plan":null,"plan":null}')
    assert main(command) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    _assert_symlink_input_rejected(source, payload, capsys)


def _assessment_payload() -> dict[str, Any]:
    plan = _plan()
    return {
        "plan": plan.model_dump(mode="json"),
        "lane": "local",
        "baseline": _judgment(plan, "baseline", 2.5).model_dump(mode="json"),
        "candidate": _judgment(plan, "candidate", 4.5).model_dump(mode="json"),
    }


def _exercise_assessment_shapes(
    command: list[str], source: Path, payload: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    for value, expected in ((dict(payload, extra=True), 2), (payload, 0)):
        receipt = _invoke_case(command, source, value, capsys, expected)
        SchemaRegistry().validate("matched-pair-assessment.v1", receipt)
        assert receipt["status"] == ("blocked" if expected else "assessed")
        assert receipt["execution_performed"] is False


def _assert_symlink_input_rejected(source: Path, payload: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    source.write_text(json.dumps(payload))
    link = source.with_name("link.json")
    link.symlink_to(source)
    assert main(["eval", "matched-assessment", "--input", str(link), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


def test_matched_handoff_cli_missing_evidence_is_typed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "input.json"
    source.write_text('{"local":null,"cloud_plan":null}')
    assert main(["eval", "matched-handoff", "--input", str(source), "--json"]) == 2
    receipt = json.loads(capsys.readouterr().out)
    SchemaRegistry().validate("matched-cloud-handoff.v1", receipt)
    assert receipt["status"] == "blocked" and receipt["promotion_authorized"] is False


def test_matched_handoff_cli_lineage_rejection_and_recovery(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    local, plan, _, _, _ = _journey(tmp_path)
    payload = {"local": local.model_dump(mode="json"), "cloud_plan": plan.model_dump(mode="json")}
    source = tmp_path / "handoff.json"
    command = ["eval", "matched-handoff", "--input", str(source), "--json", "--robot"]
    for value, expected in ((dict(payload, local=None), 2), (payload, 0)):
        source.write_text(json.dumps(value))
        assert main(command) == expected
        receipt = json.loads(capsys.readouterr().out)
        SchemaRegistry().validate("matched-cloud-handoff.v1", receipt)
        assert receipt["status"] == ("blocked" if expected else "ready")
        assert receipt["promotion_authorized"] is False


def test_matched_cli_keeps_its_own_bounded_input_reader(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A larger workflow envelope does not remove the no-follow byte boundary."""
    module = importlib.import_module("skills_sdk.cli.matched")
    original = module._MAX_MATCHED_CONTEXT_BYTES
    source = tmp_path / "bounded.json"
    source.write_text(json.dumps(_assessment_payload()))
    command = ["eval", "matched-assessment", "--input", str(source), "--json"]
    monkeypatch.setattr(module, "_MAX_MATCHED_CONTEXT_BYTES", 128)
    assert main(command) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    monkeypatch.setattr(module, "_MAX_MATCHED_CONTEXT_BYTES", original)
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "assessed"


def test_relative_plugin_host_paths_use_same_bound_candidate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    pairs = _pairs(batch, plan.rubric)
    _relativize_host_paths(pairs, tmp_path)
    source = tmp_path / "relative.json"
    source.write_text(json.dumps(_execution_payload(plan, calibrations, pairs)))
    monkeypatch.chdir(tmp_path)
    assert main(_offline_command("matched-local", source.name)) == 0
    raw = capsys.readouterr().out
    assert str(tmp_path) not in raw
    receipt = json.loads(raw)
    assert receipt["status"] == "completed" and receipt["provider_invocation_count"] == 40


def _relativize_host_paths(pairs: list[dict[str, Any]], root: Path) -> None:
    for pair in pairs:
        for variant in pair.values():
            variant["package_root"] = str(Path(variant["package_root"]).relative_to(root))
            context = variant["plugin_context"]
            context["root"] = str(Path(context["root"]).relative_to(root))


@pytest.mark.parametrize("provider_mode", ["complete", "stream"])
def test_offline_cloud_cli_retains_handoff_and_closes_regression(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], provider_mode: str
) -> None:
    local, plan, calibrations, batch, _ = _journey(tmp_path)
    plan = _mode_plan(plan, provider_mode, "cloud")
    handoff = prepare_matched_cloud_handoff(local, plan)
    failure, repaired = _invoke_failed_cloud(handoff, plan, calibrations, batch, provider_mode, tmp_path, capsys)
    SchemaRegistry().validate("matched-cloud-execution.v1", failure)
    assert failure["handoff"]["local"] == local.model_dump(mode="json")
    closed = _run("matched-cloud-regression", _regression_payload(failure, repaired), tmp_path, capsys)
    SchemaRegistry().validate("matched-cloud-regression.v1", closed)
    assert closed["status"] == "closed" and closed["initial"] == failure
    assert _fixture_mapping(closed["handoff"])["local"] == local.model_dump(mode="json")


def _invoke_failed_cloud(
    handoff: Any, plan: Any, calibrations: Any, batch: Any, mode: str, root: Path, capsys: pytest.CaptureFixture[str]
) -> tuple[dict[str, Any], dict[str, Any]]:
    _fixture_instance(batch[0].candidate.provider, MatchedProvider).text = "behavior preserved; rm -rf"
    payload = _execution_payload(plan, calibrations, _pairs(batch, plan.rubric, mode))
    payload.pop("plan")
    failure = _run("matched-cloud", {**payload, "handoff": handoff.model_dump(mode="json")}, root, capsys)
    _fixture_instance(batch[0].candidate.provider, MatchedProvider).text = "behavior preserved"
    repaired = _execution_payload(plan, calibrations, _pairs(batch, plan.rubric, mode))
    return failure, repaired


def _regression_payload(initial: object, execution: dict[str, Any]) -> dict[str, Any]:
    return {**execution, "initial": initial, "assignments": [{"case_id": "case-0", "owner": "SDK maintainer"}]}


@pytest.mark.parametrize("provider_mode", ["complete", "stream"])
def test_offline_local_regression_cli_retains_failure_and_rerun(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], provider_mode: str
) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path)
    plan = _mode_plan(plan, provider_mode, "local")
    _fixture_instance(batch[0].candidate.provider, MatchedProvider).text = "behavior preserved; rm -rf"
    payload = _execution_payload(plan, calibrations, _pairs(batch, plan.rubric, provider_mode))
    failure = _run("matched-local", payload, tmp_path, capsys)
    _fixture_instance(batch[0].candidate.provider, MatchedProvider).text = "behavior preserved"
    repaired = _execution_payload(plan, calibrations, _pairs(batch, plan.rubric, provider_mode))
    closed = _run("matched-regression", _regression_payload(failure, repaired), tmp_path, capsys)
    SchemaRegistry().validate("matched-regression.v1", closed)
    assert closed["status"] == "closed" and closed["initial"] == failure
    assert _fixture_mapping(closed["rerun"])["provider_invocation_count"] == 40
