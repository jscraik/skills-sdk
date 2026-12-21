"""Validate the installed CLI report wire format against its packaged schema."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from test_managed_plugin_report import ARGS, AUTHORING

from skills_sdk.cli.main import main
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
