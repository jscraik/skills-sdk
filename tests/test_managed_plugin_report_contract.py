"""Validate the installed CLI report wire format against its packaged schema."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from test_managed_plugin_report import ARGS, AUTHORING

from skills_sdk.cli.main import main
from skills_sdk.core.contract_values import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry


def test_passed_report_requires_mechanical_coverage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    registry = SchemaRegistry()
    registry.validate("managed-plugin-report.v1", report)
    del report["mechanical"]["4"]
    assert not Draft202012Validator(registry.load("managed-plugin-report.v1")).is_valid(report)


def test_capture_error_report_is_valid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(tmp_path / "missing"), *ARGS]) == 2
    report = json.loads(capsys.readouterr().out)
    SchemaRegistry().validate("managed-plugin-report.v1", report)
    assert report["error"] == "invalid_profile_or_unsafe_capture"


@pytest.mark.parametrize("case", ["structure", "child", "delivery", "checklist_path", "metadata_path"])
def test_report_rejects_contradictory_or_unsafe_evidence(case: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    _make_invalid(report, case)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("managed-plugin-report.v1", report)


def _make_invalid(report: dict[str, Any], case: str) -> None:
    rows = report["mechanical"]
    finding = {"code": "blocked", "severity": "blocker", "message": "blocked", "evidence_refs": []}
    if case == "structure":
        rows["1"]["findings"].append(finding)
    elif case == "child":
        next(iter(rows["1"]["children"].values())).append(finding)
    else:
        report["status"] = "blocked"
        if case == "delivery":
            report["delivery"] = {"matches": False, "missing": [], "unexpected": [], "changed": []}
        elif case == "checklist_path":
            rows["8"] = [{"row": 8, "code": "blocked", "path": "../outside"}]
        else:
            rows["3"] = [{"file": "/outside", "field": "author", "code": "mismatch"}]
