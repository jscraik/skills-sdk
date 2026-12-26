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


def test_structure_block_requires_a_blocker(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    structure = report["mechanical"]["1"]
    report["status"] = structure["status"] = "blocked"
    registry = SchemaRegistry()
    with pytest.raises(ValidationError):
        ManagedPluginReport.model_validate(report)
    with pytest.raises(ContractError):
        registry.validate("managed-plugin-report.v1", report)
    assert not Draft202012Validator(registry.load("managed-plugin-report.v1")).is_valid(report)
    structure["findings"].append({"code": "stop", "severity": "blocker", "message": "stop", "evidence_refs": []})
    registry.validate("managed-plugin-report.v1", report)


@pytest.mark.parametrize("row", [1, 2, 8, 9, 10, 11])
def test_finding_row_must_match_its_container(row: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    report["status"] = "blocked"
    rows = report["mechanical"]
    item = {"row": row, "code": "blocked", "path": "example"}
    rows[str(row)] = {"validation": rows["1"], "errors": [item]} if row == 1 else [item]
    registry = SchemaRegistry()
    registry.validate("managed-plugin-report.v1", report)
    item["row"] = 9 if row != 9 else 8
    with pytest.raises(ValidationError):
        ManagedPluginReport.model_validate(report)
    with pytest.raises(ContractError):
        registry.validate("managed-plugin-report.v1", report)
    assert not Draft202012Validator(registry.load("managed-plugin-report.v1")).is_valid(report)


@pytest.mark.parametrize("target", ["key", "value"])
def test_public_report_rejects_sensitive_keys_and_values(target: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
    report = json.loads(capsys.readouterr().out)
    marker = "api_key=synthetic-marker"
    if target == "key":
        report["reference_words"][marker] = 1
    else:
        report["outstanding"]["5"] = marker
    with pytest.raises(ValidationError) as invalid:
        ManagedPluginReport.model_validate(report)
    assert marker not in str(invalid.value)
    _assert_redacted_diagnostic(report, marker)


def test_structural_error_hides_rejected_report() -> None:
    marker = "api_key=synthetic-marker"
    with pytest.raises(ValidationError) as invalid:
        ManagedPluginReport.model_validate({marker: 1})
    assert marker not in str(invalid.value)
    _assert_redacted_diagnostic({marker: 1}, marker)


def _assert_redacted_diagnostic(report: dict[str, Any], marker: str) -> None:
    with pytest.raises(ContractError) as rejected:
        SchemaRegistry().validate("managed-plugin-report.v1", report)
    assert rejected.value.code == "contract_validation_failed"
    assert rejected.value.details
    assert marker not in repr(rejected.value)
