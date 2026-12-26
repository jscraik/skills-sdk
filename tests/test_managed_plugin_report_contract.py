"""Validate the installed CLI report wire format against its packaged schema."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_managed_plugin_report import ARGS, AUTHORING

from skills_sdk.cli.main import main
from skills_sdk.core.contract_values import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.managed_plugin_report import ManagedPluginReport


def test_passed_report_requires_mechanical_coverage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    registry = SchemaRegistry()
    registry.validate("managed-plugin-report.v1", report)
    del report["mechanical"]["4"]
    assert not Draft202012Validator(registry.load("managed-plugin-report.v1")).is_valid(report)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("format_version", True),
        ("staging_ready", 0),
        ("delivery", {"matches": 1, "missing": [], "unexpected": [], "changed": []}),
        ("reference_words", {"references/guide.md": False}),
    ],
)
def test_wire_numbers_and_booleans_are_distinct(field: str, value: object, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    report[field] = value
    with pytest.raises(ValidationError):
        ManagedPluginReport.model_validate(report)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("managed-plugin-report.v1", report)


def test_mutable_child_map_is_rechecked_even_on_a_frozen_report(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    payload = json.loads(capsys.readouterr().out)
    instance = ManagedPluginReport.model_validate(payload)
    assert ManagedPluginReport.model_validate(instance).payload() == payload
    copied = instance.model_copy(deep=True)
    assert copied.root.status == "pass"
    copied.root.mechanical.skills.clear()
    with pytest.raises(ValidationError):
        ManagedPluginReport.model_validate(copied)
    with pytest.raises(ValidationError):
        copied.payload()
    with pytest.raises(ValidationError):
        ManagedPluginReport.model_validate({**payload, "mechanical": copied.root.mechanical})
    assert instance.payload() == payload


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


@pytest.mark.parametrize(
    "case", ["other_child", "extra_child", "traversal", "non_skill", "empty_obligation", "approval"]
)
def test_report_cannot_misrepresent_coverage(case: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    _contradict(report, case)
    with pytest.raises(ValidationError):
        ManagedPluginReport.model_validate(report)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("managed-plugin-report.v1", report)


def _contradict(report: dict[str, Any], case: str) -> None:
    rows = report["mechanical"]
    if case == "other_child":
        rows["4"] = {"skills/other": []}
    elif case == "extra_child":
        rows["1"]["children"]["skills/other"] = []
    elif case in {"traversal", "non_skill"}:
        path = {"traversal": "../other", "non_skill": "assets/icon"}[case]
        rows["4"] = rows["1"]["children"] = {path: []}
    elif case == "empty_obligation":
        report["outstanding"]["11"] = " "
    else:
        report["staging_ready"] = True
