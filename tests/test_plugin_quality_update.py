"""Prove whole-plugin update lineage through the public CLI, API and registry."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from test_plugin_quality import _capture, _PluginFixture, _tree_state
from test_plugin_quality_admission import _quality_command, _write_cli_inputs

from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.evaluation import plugin_quality as service
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.plugin_presentation import PluginPresentationCheck, PluginPresentationRequest
from skills_sdk.models.plugin_quality import PluginQualityResult


def _update(root: Path, *, changed: bool = True) -> tuple[_PluginFixture, Path]:
    fixture = _PluginFixture.create(root)
    baseline = root / "prior"
    shutil.copytree(fixture.root, baseline)
    if changed:
        (baseline / fixture.request["children"][0]["path"] / "prior.md").write_text("Previous revision.\n")
        manifest = baseline / "plugin.json"
        contents = json.loads(manifest.read_text())
        contents["version"] = "0.9.0"
        manifest.write_text(json.dumps(contents))
    prior = _capture(baseline, revision="c" * 40).model_dump(mode="json")
    fixture.request.update(schema_version="plugin-quality-request/v4", baseline=prior)
    child = fixture.request["children"][0]["request"]
    child.update(intent="update", update_baseline=prior["skills"][0]["validation"]["candidate"])
    return fixture, baseline


def _run(fixture: _PluginFixture, baseline: Path) -> PluginQualityResult:
    return asyncio.run(
        check_plugin_quality(
            fixture.root,
            fixture.request,
            assessments=fixture.assessments,
            presentation_request=fixture.presentation,
            baseline_root=baseline,
        )
    )


def test_plugin_update_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fixture, baseline = _update(tmp_path)
    request, assessments, presentation = _write_cli_inputs(tmp_path, fixture)
    args = _quality_command(fixture.root, request, assessments)
    command = [*args, "--presentation-request", str(presentation)]
    assert main(command) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    assert main([*command, "--baseline-root", str(baseline)]) == 0
    report = json.loads(capsys.readouterr().out)
    SchemaRegistry().validate("plugin-quality-request.v4", fixture.request)
    assert report["schema_version"] == "plugin-quality/v4"
    assert report["status"] == "local_checks_passed"
    assert report["release_ready"] is False
    SchemaRegistry().validate("plugin-quality.v4", report)


def test_update_rejects_same_directory_even_with_distinct_revision_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fixture, baseline = _update(tmp_path, changed=False)
    monkeypatch.chdir(fixture.root.parent)
    request, assessments, presentation = _write_cli_inputs(tmp_path, fixture)
    args = [*_quality_command(fixture.root, request, assessments), "--presentation-request", str(presentation)]
    assert main([*args, "--baseline-root", fixture.root.name]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["blocker"]["code"] == "plugin_quality_baseline_mismatch"
    SchemaRegistry().validate("plugin-quality.v4", report)
    assert _run(fixture, fixture.root).status == "blocked"
    assert _run(fixture, baseline).status == "local_checks_passed"


def test_update_requires_live_prior_tree_and_recovers(tmp_path: Path) -> None:
    fixture, baseline = _update(tmp_path)
    roots = (_tree_state(baseline), _tree_state(fixture.root))
    assert _run(fixture, fixture.root).status == "blocked"
    prior = baseline / "plugin.json"
    original = prior.read_bytes()
    prior.write_bytes(original + b" ")
    blocked = _run(fixture, baseline)
    assert blocked.blocker and blocked.blocker.code == "plugin_quality_baseline_mismatch"
    assert not blocked.children
    prior.write_bytes(original)
    passed = _run(fixture, baseline)
    assert passed.status == "local_checks_passed"
    assert roots == (_tree_state(baseline), _tree_state(fixture.root))


@pytest.mark.parametrize("field", ["source_revision", "content_sha256"])
def test_child_cannot_substitute_another_baseline(tmp_path: Path, field: str) -> None:
    fixture, baseline = _update(tmp_path)
    child = fixture.request["children"][0]["request"]
    child["update_baseline"] = {**child["update_baseline"], field: "0" * len(child["update_baseline"][field])}
    assert _run(fixture, baseline).status == "blocked"
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality-request.v4", fixture.request)


def test_update_detects_prior_root_change_during_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture, baseline = _update(tmp_path)
    original = service.check_plugin_presentation

    def change_prior(
        plugin_root: Path, *, source_revision: str, request: PluginPresentationRequest | dict[str, object]
    ) -> PluginPresentationCheck:
        (baseline / "plugin.json").write_text("{}")
        return original(plugin_root, source_revision=source_revision, request=request)

    monkeypatch.setattr(service, "check_plugin_presentation", change_prior)
    result = _run(fixture, baseline)
    assert result.blocker and result.blocker.code == "plugin_quality_baseline_changed"


def _change_current_during_final_prior_scan(monkeypatch: pytest.MonkeyPatch, baseline: Path, changed: Path) -> None:
    validate = service.validate_plugin_package
    prior_scans = 0

    def change_current(root: Path, *, source_revision: str, policy: PluginValidationPolicy) -> PluginPackageValidation:
        nonlocal prior_scans
        capture = validate(root, source_revision=source_revision, policy=policy)
        if root == baseline:
            prior_scans += 1
            if prior_scans == 2:
                changed.write_text("Changed during the final prior-tree scan.\n")
        return capture

    monkeypatch.setattr(service, "validate_plugin_package", change_current)


def test_update_detects_current_root_change_during_final_prior_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture, baseline = _update(tmp_path)
    _change_current_during_final_prior_scan(monkeypatch, baseline, fixture.root / "assets" / "concurrent.txt")
    result = _run(fixture, baseline)
    assert result.blocker and result.blocker.code == "plugin_quality_source_changed"
    assert result.initial_capture != result.final_capture


def test_unexpected_baseline_keeps_original_contract(tmp_path: Path) -> None:
    fixture = _PluginFixture.create(tmp_path)
    assert _run(fixture, fixture.root).status == "blocked"
    assert fixture.check().status == "local_checks_passed"


def test_receipt_cannot_drop_final_baseline(tmp_path: Path) -> None:
    fixture, baseline = _update(tmp_path)
    result = _run(fixture, baseline).model_dump(mode="json")
    assert result["baseline_final_capture"] == fixture.request["baseline"]
    validator = Draft202012Validator(SchemaRegistry().load("plugin-quality.v4"))
    validator.validate(result)
    del result["baseline_final_capture"]
    for altered in (result, {**result, "baseline_final_capture": None}):
        assert not validator.is_valid(altered)
        with pytest.raises(ContractError):
            SchemaRegistry().validate("plugin-quality.v4", altered)
