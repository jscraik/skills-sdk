"""Handoff contracts for whole-plugin workflow consumers."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from test_plugin_quality import REVISION, _passed, _plugin

from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import plugin_quality as service
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.plugin_quality import PluginQualityRequest, PluginQualityResult
from skills_sdk.models.quality_workflow import LocalCheckResultV2
from skills_sdk.validation.plugin_package import validate_plugin_package
from tests.installed_observed_calibration_smoke import _fixture_list, _fixture_mapping, _fixture_text


def _check_with_inputs(
    root: Path, request: dict[str, Any], assessments: dict[str, Any], presentation: dict[str, Any]
) -> PluginQualityResult:
    return asyncio.run(
        service.check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )


def _capture_plugin(root: Path) -> PluginPackageValidation:
    policy = PluginValidationPolicy(require_version=True, require_description=True)
    return validate_plugin_package(root, source_revision=REVISION, policy=policy)


def _bind_root_capture(request: dict[str, Any], capture: PluginPackageValidation) -> None:
    assert capture.candidate is not None
    request["candidate"] = capture.candidate.model_dump(mode="json")
    request["mode_manifest_sha256"] = capture.mode_manifest_sha256


def _bind_child_capture(child: dict[str, object], capture: PluginPackageValidation) -> None:
    candidate = capture.skills[0].validation.candidate
    assert candidate is not None
    child["candidate"] = candidate.model_dump(mode="json")
    _fixture_mapping(child["coverage_plan"])["candidate"] = child["candidate"]


def _replace_scenario_identifier(root: Path, child_path: str, marker: str) -> None:
    path = root / child_path / "references" / "evals.yaml"
    source = yaml.safe_load(path.read_text())
    source["cases"][0]["id"] = marker
    source["release_scenario_sets"][0]["groups"]["regular"][0] = marker
    path.write_text(yaml.safe_dump(source))


def _supply_child_with_unsafe_receipt(
    patch: pytest.MonkeyPatch, child: LocalCheckResultV2, stage_name: str, field: str, marker: str
) -> None:
    stages = tuple(
        stage.model_copy(update={"receipt": stage.receipt.model_copy(update={field: marker})})
        if stage.name == stage_name
        else stage
        for stage in child.stages
    )

    async def supplied_child(*_args: object, **_kwargs: object) -> object:
        return child.model_copy(update={"stages": stages})

    patch.setattr(service, "check_local_quality", supplied_child)


def _write_json(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data))
    return path


def _replace_manifest_field(path: Path, field: str, marker: str) -> dict[str, Any]:
    manifest = json.loads(path.read_text())
    manifest[field] = marker
    _write_json(path, manifest)
    return manifest


def _check_cli(root: Path, capsys: pytest.CaptureFixture[str], request_file: Path, *options: str) -> str:
    args = ["check-plugin-quality", str(root), "--request", str(request_file), *options, "--json"]
    assert main(args) == 2
    return capsys.readouterr().out


def _assert_unsafe_result_rejected(
    passed: PluginQualityResult, raw: dict[str, Any], *, match: str | None = None
) -> None:
    for value in (raw, passed.model_copy(update=raw)):
        with pytest.raises(ValidationError, match=match):
            PluginQualityResult.model_validate(value)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", raw)


def _assert_unsafe_manifest_capture_rejected(
    root: Path, passed: PluginQualityResult, field: str, metadata_field: str, marker: str
) -> dict[str, Any]:
    path = root / "plugin.json"
    original = path.read_text()
    manifest = _replace_manifest_field(path, metadata_field, marker)
    assert passed.initial_capture is not None
    capture = service.validate_plugin_package(root, source_revision=REVISION, policy=passed.initial_capture.policy)
    raw = _unsafe_capture_payload(passed, field, capture)
    _assert_unsafe_result_rejected(passed, raw, match="retained text or envelope budget")
    path.write_text(original)
    return manifest


def _unsafe_capture_payload(
    passed: PluginQualityResult, field: str, capture: PluginPackageValidation
) -> dict[str, Any]:
    raw = passed.model_dump(mode="json")
    raw.update(status="blocked", blocker={"code": "plugin_quality_source_changed", "message": "Changed."})
    if field == "initial_capture":
        raw.update(children=[], presentation=None, final_capture=None)
        raw["blocker"]["code"] = "plugin_quality_root_mismatch"
    raw[field] = capture.model_dump(mode="json")
    return raw


def _replace_manifest_during_final_capture(patch: pytest.MonkeyPatch, manifest: dict[str, Any]) -> list[Path]:
    validate = service.validate_plugin_package
    calls = []

    def change_at_final(path: Path, *, source_revision: str, policy: PluginValidationPolicy) -> PluginPackageValidation:
        calls.append(path)
        if len(calls) == 2:
            _write_json(path / "plugin.json", manifest)
        return validate(path, source_revision=source_revision, policy=policy)

    patch.setattr(service, "validate_plugin_package", change_at_final)
    return calls


def _replace_coverage_field(plan: dict[str, Any], field: str) -> str:
    if field in {"claim_id", "gap_id"}:
        marker = "sk-synthetic-fixture"
        _replace_coverage_identifier(plan, field, marker)
        return marker
    marker = "api_key=synthetic-fixture-only"
    if field == "scenario_set_id":
        plan[field] = marker
    elif field == "case_id":
        plan["mappings"][0]["case_ids"] = [marker]
    elif field == "statement":
        plan["claims"][0][field] = marker
    else:
        _new_coverage_gap(plan, "gap-fixture")[field] = marker
    return marker


def _replace_coverage_identifier(plan: dict[str, Any], field: str, marker: str) -> None:
    if field == "claim_id":
        plan["claims"][0]["id"] = marker
        plan["mappings"][0]["claim_id"] = marker
    else:
        _new_coverage_gap(plan, marker)


def _new_coverage_gap(plan: dict[str, Any], identifier: str) -> dict[str, str]:
    gap = {"id": identifier, "reason": "Deferred fixture", "owner": "Fixture owner"}
    plan["gaps"] = [gap]
    plan["mappings"][0]["gap_ids"] = [identifier]
    return gap


def _assert_unsafe_coverage_request_rejected(valid: PluginQualityRequest, request: dict[str, Any]) -> None:
    for value in (request, valid.model_copy(update=request)):
        with pytest.raises(ValidationError):
            PluginQualityRequest.model_validate(value)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality-request.v1", request)


def _assert_unsafe_presentation_rejected(passed: PluginQualityResult, kind: str, marker: str) -> None:
    raw = passed.model_dump(mode="json")
    presentation = raw["presentation"]
    retained = presentation["images"][0]["approval"] if kind == "image" else presentation["copy_approval"]
    retained["evidence_ref"] = marker
    _assert_unsafe_result_rejected(passed, raw)


def _presentation_cli_options(
    tmp_path: Path, assessments: dict[str, Any], presentation: dict[str, Any]
) -> tuple[str, str, str, str]:
    return (
        "--assessments",
        str(_write_json(tmp_path / "assessments.json", assessments)),
        "--presentation-request",
        str(_write_json(tmp_path / "presentation.json", presentation)),
    )


def test_unknown_manifest_key_is_not_retained(tmp_path: Path) -> None:
    root, request, assessments, presentation = _plugin(tmp_path)
    manifest_path = root / "plugin.json"
    manifest = json.loads(manifest_path.read_text())
    marker = "api_key=synthetic-unknown-field"
    manifest[marker] = "ignored"
    manifest_path.write_text(json.dumps(manifest))
    result = asyncio.run(
        service.check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )
    assert marker not in result.model_dump_json()
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_input_invalid"


def test_source_scenario_identifier_is_not_retained(tmp_path: Path) -> None:
    root, request, _assessments, _presentation = _plugin(tmp_path)
    marker = "api_key=synthetic-source-case"
    child = _fixture_mapping(_fixture_list(request["children"])[0])
    _replace_scenario_identifier(root, _fixture_text(child["path"]), marker)
    capture = _capture_plugin(root)
    _bind_root_capture(request, capture)
    _bind_child_capture(_fixture_mapping(child["request"]), capture)

    result = asyncio.run(service.check_plugin_quality(root, request))
    assert marker not in result.model_dump_json()
    assert result.blocker is not None and result.blocker.code == "plugin_quality_input_invalid"
    assert not result.children and result.request is None


@pytest.mark.parametrize("field", ["source_path", "rights", "policy"])
def test_request_public_text_inventory(tmp_path: Path, field: str) -> None:
    _root, request, _assessments, _presentation = _plugin(tmp_path)
    child = _fixture_mapping(_fixture_mapping(_fixture_list(request["children"])[0])["request"])
    marker = "api_key=synthetic-request-field"
    if field == "source_path":
        _fixture_mapping(child["intake"])["source_path"] = marker
    elif field == "rights":
        owner = _fixture_mapping(_fixture_mapping(child["intake"])["owner"])
        _fixture_mapping(owner["rights"])["evidence_ref"] = marker
    else:
        _fixture_mapping(child["policy"])["required_files"] = [marker]
    with pytest.raises(ValidationError):
        PluginQualityRequest.model_validate(request)


@pytest.mark.parametrize(
    "field",
    [
        "active_case_ids",
        "case_id",
        "scorer_id",
        "scorer_version_or_digest",
        "prompt_version",
        "model",
        "message",
        "evidence_refs",
    ],
)
def test_retained_receipt_text_inventory(field: str) -> None:
    from skills_sdk.models.plugin_quality import _public_envelope_is_safe

    marker = "api_key=synthetic-receipt-field"
    assert _public_envelope_is_safe({"stages": [{"receipt": {field: "portable-fixture"}}]})
    assert not _public_envelope_is_safe({"stages": [{"receipt": {field: marker}}]})
    assert not _public_envelope_is_safe({"stages": [{"receipt": {marker: "ignored"}}]})


@pytest.mark.parametrize(
    "stage_name,field",
    [
        ("scorer-quality", "scorer_id"),
        ("scorer-calibration", "prompt_version"),
        ("scorer-calibration", "scorer_version_or_digest"),
    ],
)
def test_actual_child_receipts_are_screened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage_name: str, field: str
) -> None:
    root, request, passed = _passed(tmp_path)
    marker = "api_key=synthetic-scorer-metadata"
    _supply_child_with_unsafe_receipt(monkeypatch, passed.children[0], stage_name, field, marker)

    result = asyncio.run(service.check_plugin_quality(root, request))
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_input_invalid"
    assert marker not in result.model_dump_json()
    assert not result.children and result.request is None


@pytest.mark.parametrize("field", ["description", "version"])
@pytest.mark.parametrize("marker", ["api_key=synthetic-fixture-only", str(Path("/") / "Users" / "fixture" / "private")])
def test_manifest_description_is_not_emitted(
    tmp_path: Path, field: str, marker: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unsafe captured metadata must stop without retaining it in API or CLI JSON."""
    root, request, assessments, presentation = _plugin(tmp_path)
    _replace_manifest_field(root / "plugin.json", field, marker)
    _bind_root_capture(request, _capture_plugin(root))

    result = _check_with_inputs(root, request, assessments, presentation)

    assert marker not in result.model_dump_json() and result.initial_capture is None
    assert result.blocker is not None and result.blocker.code == "plugin_quality_input_invalid"
    output = _check_cli(root, capsys, _write_json(tmp_path / "request.json", request))
    assert marker not in output
    assert json.loads(output)["blocker"]["code"] == "plugin_quality_input_invalid"


@pytest.mark.parametrize("metadata_field", ["description", "version"])
@pytest.mark.parametrize("field", ["initial_capture", "final_capture"])
def test_supplied_and_late_manifest_descriptions_fail_closed(
    tmp_path: Path, field: str, metadata_field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revalidated receipts and a late real source change cannot retain unsafe text."""
    root, request, assessments, presentation = _plugin(tmp_path)
    passed = _check_with_inputs(root, request, assessments, presentation)
    marker = "api_key=synthetic-late-fixture"
    manifest = _assert_unsafe_manifest_capture_rejected(root, passed, field, metadata_field, marker)
    calls = _replace_manifest_during_final_capture(monkeypatch, manifest)

    result = _check_with_inputs(root, request, assessments, presentation)
    assert result.blocker is not None
    assert len(calls) == 2 and result.blocker.code == "plugin_quality_input_invalid"
    assert marker not in result.model_dump_json() and result.initial_capture is None


@pytest.mark.parametrize("field", ["statement", "reason", "owner", "scenario_set_id", "case_id", "claim_id", "gap_id"])
def test_unsafe_coverage_text_never_enters_a_plugin_receipt(
    tmp_path: Path, field: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root, request, assessments, presentation = _plugin(tmp_path)
    valid = PluginQualityRequest.model_validate(request)
    child = _fixture_mapping(_fixture_list(request["children"])[0])
    coverage = _fixture_mapping(_fixture_mapping(child["request"])["coverage_plan"])
    marker = _replace_coverage_field(coverage, field)
    result = _check_with_inputs(root, request, assessments, presentation)
    assert result.blocker is not None and result.blocker.code == "plugin_quality_request_invalid"
    assert result.request is None and marker not in result.model_dump_json()
    _assert_unsafe_coverage_request_rejected(valid, request)
    output = _check_cli(root, capsys, _write_json(tmp_path / "request.json", request))
    assert marker not in output
    assert json.loads(output)["blocker"]["code"] == "plugin_quality_request_invalid"


def test_whole_plugin_models_are_publicly_exported() -> None:
    """Aggregate imports expose the same canonical new-family model classes."""
    from skills_sdk.models import PluginQualityRequest, PluginQualityResult
    from skills_sdk.models.plugin_quality import PluginQualityRequest as Request
    from skills_sdk.models.plugin_quality import PluginQualityResult as Result

    assert PluginQualityRequest is Request and PluginQualityResult is Result


def test_documented_optional_inputs_retain_actual_first_stop_codes(tmp_path: Path) -> None:
    """Omitted assessments stop at the child; omitted presentation stops after passing children."""
    root, request, assessments, _presentation = _plugin(tmp_path)
    no_assessments = asyncio.run(service.check_plugin_quality(root, request))
    assert no_assessments.blocker is not None
    assert no_assessments.blocker.code == "plugin_quality_child_blocked"
    assert len(no_assessments.children) == 1 and no_assessments.children[0].status == "blocked"
    no_presentation = asyncio.run(service.check_plugin_quality(root, request, assessments=assessments))
    assert no_presentation.blocker is not None
    assert no_presentation.blocker.code == "plugin_quality_presentation_missing"


@pytest.mark.parametrize("kind", ["image", "copy"])
def test_presentation_references_are_public_safe(tmp_path: Path, kind: str, capsys: pytest.CaptureFixture[str]) -> None:
    """An otherwise passing supplied presentation must not echo credential-shaped references."""
    root, request, assessments, presentation = _plugin(tmp_path)
    passed = _check_with_inputs(root, request, assessments, presentation)
    marker = "sk-synthetic-review-reference"
    approval = _fixture_list(presentation["image_approvals"])[0] if kind == "image" else presentation["copy_approval"]
    _fixture_mapping(approval)["evidence_ref"] = marker

    result = _check_with_inputs(root, request, assessments, presentation)

    assert marker not in result.model_dump_json()
    assert result.blocker is not None and result.blocker.code == "plugin_quality_input_invalid"
    _assert_unsafe_presentation_rejected(passed, kind, marker)
    options = _presentation_cli_options(tmp_path, assessments, presentation)
    assert marker not in _check_cli(root, capsys, _write_json(tmp_path / "request.json", request), *options)


def test_child_version_is_not_retained(tmp_path: Path) -> None:
    """A source child version cannot escape through a retained root mismatch capture."""
    root, request, _assessments, _presentation = _plugin(tmp_path)
    child = root / _fixture_text(_fixture_mapping(_fixture_list(request["children"])[0])["path"]) / "SKILL.md"
    source = child.read_text()
    marker = "api_key=synthetic-child-version"
    child.write_text(source.replace("---\n", "---\nversion: " + marker + "\n", 1))
    result = asyncio.run(service.check_plugin_quality(root, request))
    assert marker not in result.model_dump_json()
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_input_invalid"


@pytest.mark.parametrize("where", ["initial_capture", "final_capture", "child_stage"])
def test_supplied_child_versions_are_screened(tmp_path: Path, where: str) -> None:
    """Root and child-stage retained identities share the same composition privacy boundary."""
    _root, _request, passed = _passed(tmp_path)
    raw = passed.model_dump(mode="json")
    if where == "child_stage":
        target = raw["children"][0]["stages"][0]["receipt"]["validation"]["identity"]
    else:
        target = raw[where]["skills"][0]["validation"]["identity"]
    target["version"] = "api_key=synthetic-retained-child"

    _assert_unsafe_result_rejected(passed, raw)
