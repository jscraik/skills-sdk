"""Check that the quality CLI retains the service's decision and evidence."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from test_quality_workflow import _assessment, _package_path, _request

from skills_sdk.cli.main import main
from skills_sdk.core.schema_registry import SchemaRegistry


@dataclass(frozen=True, slots=True)
class _QualityCommand:
    package: Path
    request: Path
    assessment: Path

    def argv(self, *, include_assessment: bool = False, json_output: bool = False) -> list[str]:
        arguments = ["check-quality", str(self.package), "--request", str(self.request)]
        if include_assessment:
            arguments.extend(("--assessment", str(self.assessment)))
        if json_output:
            arguments.extend(("--json", "--robot"))
        return arguments


def _command_paths(root: Path) -> _QualityCommand:
    return _QualityCommand(_package_path(root), root / "request.json", root / "assessment.json")


def _write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload))


def test_quality_cli_accepts_rejects_recovers_and_emits_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify receipt equality after correcting invalid supplied evidence."""
    payload = _request(tmp_path)
    command = _command_paths(tmp_path)
    _write_json(command.request, payload)
    _write_json(command.assessment, _assessment(command.package))
    args = command.argv(include_assessment=True, json_output=True)
    accepted = _quality_json(args, capsys, 0)
    SchemaRegistry().validate("local-check.v2", accepted)
    command.assessment.write_text("{}")
    assert _quality_json(args, capsys, 2)["blocked_stage"] == "content-review"
    _assert_cli_recovery(command, capsys, accepted)


def _assert_cli_recovery(
    command: _QualityCommand, capsys: pytest.CaptureFixture[str], accepted: dict[str, Any]
) -> None:
    _write_json(command.assessment, _assessment(command.package))
    args = command.argv(include_assessment=True, json_output=True)
    assert _quality_json(args, capsys, 0) == accepted
    assert main(command.argv(include_assessment=True)) == 0
    assert "local_checks_passed" in capsys.readouterr().out


def _quality_json(arguments: list[str], capsys: pytest.CaptureFixture[str], status: int) -> dict[str, Any]:
    assert main(arguments) == status
    return json.loads(capsys.readouterr().out)


def test_quality_cli_rejects_duplicate_members_and_symlinks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reject request files with duplicate JSON members or a symbolic-link input path."""
    payload = _request(tmp_path)
    command = _command_paths(tmp_path)
    command.request.write_text('{"intent":"create","intent":"update"}')
    arguments = _request_only_json_command(command.package, command.request)
    assert _quality_json(arguments, capsys, 2)["blocked_stage"] == "request"
    _write_json(command.request, payload)
    link = tmp_path / "request-link.json"
    link.symlink_to(command.request)
    assert _quality_json(_request_only_json_command(command.package, link), capsys, 2)["request"] is None


def _request_only_json_command(package: Path, request: Path) -> list[str]:
    """Exercise the JSON route without an assessment or robot flag."""
    return ["check-quality", str(package), "--request", str(request), "--json"]


@pytest.mark.parametrize("stop", ["owner", "policy", "review"])
def test_quality_cli_text_explains_stage_receipt(tmp_path: Path, capsys: pytest.CaptureFixture[str], stop: str) -> None:
    """Include the stopping receipt's owner decision, policy finding, or review blocker in text."""
    payload = _request(tmp_path)
    accepted_payload = json.loads(json.dumps(payload))
    expected = _set_stopping_receipt(payload, stop)
    command = _command_paths(tmp_path)
    _write_json(command.request, payload)
    assert main(command.argv()) == 2
    _assert_stage_details(capsys.readouterr().out, expected, stop)
    _write_json(command.request, accepted_payload)
    _write_json(command.assessment, _assessment(command.package))
    assert main(command.argv(include_assessment=True)) == 0
    assert capsys.readouterr().out == "check-quality: local_checks_passed\n"


def _set_stopping_receipt(payload: dict[str, Any], stop: str) -> tuple[str, ...]:
    if stop == "owner":
        payload["intake"]["checks"]["owner_unchanged"] = False
        return "decision: needs_owner_decision", "decision_blocker: owner_decision_required"
    if stop == "policy":
        payload["policy"] = {"required_files": ["agents/openai.yaml"]}
        return (
            "decision_blocker: required_file_missing",
            "required_file_missing: selected policy requires a readable regular file",
        )
    return ("invalid_content_review: supplied review must match the closed assessment contract",)


def _assert_stage_details(output: str, expected: tuple[str, ...], stop: str) -> None:
    assert "quality_stage_incomplete:" in output
    for detail in expected:
        assert f"  {detail}\n" in output
    if stop == "policy":
        assert output.count(f"  {expected[1]}\n") == 2  # Validation finding and receipt blocker.


@pytest.mark.parametrize("stop", ["request", "baseline", "candidate_changed", "content-review"])
def test_quality_cli_text_excludes_unrelated_receipts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], stop: str
) -> None:
    """Keep text limited to the workflow blocker when it has no matching receipt."""
    payload = _request_for_blocker(_request(tmp_path), stop)
    command = _command_paths(tmp_path)
    _write_json(command.request, payload)
    assert main(command.argv()) == 2
    output = capsys.readouterr().out.splitlines()
    assert output[0] == "check-quality: blocked"
    assert output[1].startswith(f"  {stop}: ")
    assert len(output) == 2


def _request_for_blocker(payload: dict[str, Any], stop: str) -> dict[str, Any]:
    if stop == "request":
        return {}
    if stop == "baseline":
        payload.update(intent="update", update_baseline=payload["candidate"])
    elif stop == "candidate_changed":
        candidate = {**payload["candidate"], "content_sha256": "0" * 64}
        payload["candidate"] = payload["coverage_plan"]["candidate"] = candidate
    else:
        payload["content_review_mode"] = "observed"
    return payload
