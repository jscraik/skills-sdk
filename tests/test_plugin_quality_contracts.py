"""Quality request, receipt and schema bindings for whole plugins."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping, _fixture_present
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_plugin_presentation import _request as presentation_request
from test_plugin_quality import REVISION, _bind_request, _capture, _passed, _plugin, _PluginFixture

from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.plugin_quality import (
    PluginQualityRequest,
    PluginQualityResult,
)
from skills_sdk.validation.plugin_package import validate_plugin_package


def test_request_schema_and_forged_nested_child_are_revalidated(tmp_path: Path) -> None:
    """Unknown fields, traversal and forged nested intent cannot select unsupported operations."""
    _root, payload, _assessments, _presentation = _plugin(tmp_path)
    request = PluginQualityRequest.model_validate(payload)
    SchemaRegistry().validate("plugin-quality-request.v1", request.model_dump(mode="json"))
    child = request.children[0]
    for forged in (
        child.model_copy(update={"path": "../escape"}),
        child.model_copy(update={"request": child.request.model_copy(update={"intent": "update"})}),
    ):
        with pytest.raises(ValidationError):
            PluginQualityRequest.model_validate(request.model_copy(update={"children": (forged,)}))


@pytest.mark.parametrize("field", ["image", "settings"])
def test_passing_presentation_cannot_describe_foreign_bytes(tmp_path: Path, field: str) -> None:
    """Self-consistent presentation assertions still need the root's actual digests."""
    _, _, result = _passed(tmp_path)
    payload = result.model_dump(mode="json")
    _change_presentation_digest(payload["presentation"], field)
    _assert_invalid_capture(payload)


def _change_presentation_digest(presentation: dict[str, Any], field: str) -> None:
    if field == "image":
        image = presentation["images"][0]
        image["sha256"] = image["approval"]["image_sha256"] = "f" * 64
    else:
        presentation["openai_settings_sha256"] = "f" * 64
        presentation["copy_approval"]["openai_settings_sha256"] = "f" * 64


def _assert_invalid_capture(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="captured"):
        PluginQualityResult.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", payload)


def test_result_cannot_bypass_skill_only_profile(tmp_path: Path) -> None:
    """Direct result and schema-registry validation retain the service's MCP boundary."""
    root, _, passed = _passed(tmp_path)
    result = passed.model_dump(mode="json")
    _supply_capture_with_mcp(root, result)
    with pytest.raises(ValidationError, match="skill-only"):
        PluginQualityResult.model_validate(result)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", result)


def _supply_capture_with_mcp(root: Path, result: dict[str, Any]) -> None:
    from skills_sdk.validation.plugin_presentation import check_plugin_presentation

    (root / "mcp.json").write_text("{}")
    capture = _capture(root)
    _bind_request(result["request"], capture)
    result["initial_capture"] = result["final_capture"] = capture.model_dump(mode="json")
    result["presentation"] = check_plugin_presentation(
        root, source_revision=REVISION, request=presentation_request(root)
    ).model_dump(mode="json")
    assert result["presentation"]["status"] == "pass"


@pytest.mark.parametrize("defect", ["unknown", "duplicate", "reordered", "wrong-revision"])
def test_raw_requests_with_unbound_children_are_rejected_at_the_boundary(tmp_path: Path, defect: str) -> None:
    """Raw mappings cannot add, repeat, reorder or re-version child evidence."""
    fixture = _PluginFixture.create(tmp_path)
    selected = _unbound_child_request(fixture.request, defect)
    _assert_invalid_request(selected)
    result = asyncio.run(check_plugin_quality(fixture.root, selected, assessments=fixture.assessments))
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_request_invalid"
    assert result.children == () and result.initial_capture is None


def _unbound_child_request(request: dict[str, Any], defect: str) -> dict[str, Any]:
    child = request["children"][0]
    selected = json.loads(json.dumps(request))
    if defect == "unknown":
        selected["unsupported"] = True
    elif defect == "duplicate":
        selected["children"] = [child, child]
    elif defect == "reordered":
        selected["children"] = [{**child, "path": "skills/zz"}, child]
    else:
        selected["children"][0]["request"]["candidate"]["source_revision"] = "2" * 40
    return selected


def _assert_invalid_request(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PluginQualityRequest.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality-request.v1", payload)


@pytest.mark.parametrize("flag", ["mutation_performed", "evaluation_executed", "execution_authorized", "release_ready"])
def test_authority_flags_require_literal_false_for_raw_and_copied_results(tmp_path: Path, flag: str) -> None:
    """Model boundaries must reject numeric substitutes that the packaged schema rejects."""
    root, request, assessments, presentation = _plugin(tmp_path)
    result = asyncio.run(
        check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )
    assert PluginQualityResult.model_validate(result) == result
    raw = {**result.model_dump(mode="json"), flag: 0}
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", raw)
    for forged in (raw, result.model_copy(update={flag: 0})):
        with pytest.raises(ValidationError):
            PluginQualityResult.model_validate(forged)


def test_success_schema_requires_evidence_while_neighbours_validate(tmp_path: Path) -> None:
    """The packaged schema rejects evidence-free success and keeps real results valid."""
    schema = json.loads(Path("src/skills_sdk/schemas/plugin-quality.v1.schema.json").read_text())
    validator = Draft202012Validator(schema)
    root, request, assessments, presentation = _plugin(tmp_path)
    passed = asyncio.run(
        check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )
    blocked = asyncio.run(check_plugin_quality(root, request, assessments=assessments))
    for result in (passed, blocked):
        assert not list(validator.iter_errors(result.model_dump(mode="json")))
    assert list(validator.iter_errors({"schema_version": "plugin-quality/v1", "status": "local_checks_passed"}))
    partial = {**passed.model_dump(mode="json"), "final_capture": None}
    assert list(validator.iter_errors(partial))
    assert list(validator.iter_errors({"schema_version": "plugin-quality/v1", "status": "blocked"}))


def test_blocker_codes_must_match_retained_stage_evidence(tmp_path: Path) -> None:
    """Success cannot be relabelled, and source drift requires a changed capture."""
    fixture = _PluginFixture.create(tmp_path)
    raw = fixture.check().model_dump(mode="json")
    _assert_forged_blockers_rejected(raw)
    live = fixture.check(presentation=False)
    assert live.blocker is not None
    assert live.blocker.code == "plugin_quality_presentation_missing"
    assert PluginQualityResult.model_validate(live.model_dump(mode="json")) == live


def _assert_forged_blockers_rejected(raw: dict[str, Any]) -> None:
    raw = {**raw, "status": "blocked"}
    for code in ("plugin_quality_root_mismatch", "plugin_quality_source_changed", "plugin_quality_unknown"):
        forged = {**raw, "blocker": {"code": code, "message": "forged"}}
        with pytest.raises(ValidationError):
            PluginQualityResult.model_validate(forged)
        if code == "plugin_quality_root_mismatch":
            with pytest.raises(ContractError):
                SchemaRegistry().validate("plugin-quality.v1", forged)


def _padded(request: dict[str, object], defect: str) -> dict[str, object]:
    """Return a copy of a raw request with one identity or digest padded."""
    forged = json.loads(json.dumps(request))
    child = forged["children"][0]["request"]["candidate"]
    if defect == "mode":
        forged["mode_manifest_sha256"] = " " + forged["mode_manifest_sha256"]
    elif defect.startswith("child."):
        child[defect.split(".")[1]] += " "
    else:
        forged["candidate"][defect] += " "
    return forged


@pytest.mark.parametrize(
    "defect",
    [
        "package_id",
        "source_revision",
        "content_sha256",
        "mode",
        "child.package_id",
        "child.source_revision",
        "child.content_sha256",
    ],
)
def test_padded_request_identity_is_rejected_by_every_boundary(
    tmp_path: Path, defect: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Padding fails the model, schema, copied typed request and fresh service alike."""
    fixture = _PluginFixture.create(tmp_path)
    forged = _padded(fixture.request, defect)
    _assert_invalid_request(forged)
    blocked = fixture.check(request=forged)
    assert blocked.blocker is not None
    assert blocked.blocker.code == "plugin_quality_request_invalid" and blocked.children == ()
    assert blocked.blocker is not None
    assert str(fixture.root) not in blocked.blocker.message
    _assert_padded_typed_requests(fixture.request, forged, defect)
    _assert_padded_cli_request(fixture.root, forged, capsys)
    assert fixture.check().status == "local_checks_passed"


def _assert_padded_typed_requests(request: dict[str, Any], forged: dict[str, Any], defect: str) -> None:
    typed = PluginQualityRequest.model_validate(request)
    copied = _copy_padded_request(typed, forged, defect)
    for invalid in (copied, PluginQualityRequest.model_construct(**forged)):
        with pytest.raises(ValidationError):
            PluginQualityRequest.model_validate(invalid)


def _copy_padded_request(typed: PluginQualityRequest, forged: dict[str, Any], defect: str) -> PluginQualityRequest:
    if defect == "mode":
        return typed.model_copy(update={"mode_manifest_sha256": forged["mode_manifest_sha256"]})
    if defect.startswith("child."):
        key = defect.split(".")[1]
        child = typed.children[0]
        candidate = child.request.candidate.model_copy(update={key: forged["children"][0]["request"]["candidate"][key]})
        changed = child.model_copy(update={"request": child.request.model_copy(update={"candidate": candidate})})
        return typed.model_copy(update={"children": (changed,)})
    candidate = typed.candidate.model_copy(update={defect: forged["candidate"][defect]})
    return typed.model_copy(update={"candidate": candidate})


def _assert_padded_cli_request(root: Path, forged: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    request_path = root.parent / "padded-request.json"
    request_path.write_text(json.dumps(forged))
    assert main(["check-plugin-quality", str(root), "--request", str(request_path), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["blocker"]["code"] == "plugin_quality_request_invalid"


def test_padded_result_identity_is_rejected(tmp_path: Path) -> None:
    """A retained envelope cannot smuggle padded identity past the stripping model config."""
    _root, _request, passed = _passed(tmp_path)
    raw = passed.model_dump(mode="json")
    raw["request"]["mode_manifest_sha256"] = raw["request"]["mode_manifest_sha256"] + " "
    with pytest.raises(ValidationError):
        PluginQualityResult.model_validate(raw)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", raw)


def _foreign(root: Path, defect: str) -> dict[str, object]:
    """Capture a genuinely valid tree for another plugin name or source revision."""
    policy = PluginValidationPolicy(require_version=True, require_description=True)
    revision = "2" * 40 if defect == "revision" else REVISION
    if defect == "package":
        other = root.parent / "other-plugin"
        shutil.copytree(root, other)
        manifest = json.loads((other / "plugin.json").read_text())
        manifest["name"] = "other-plugin"
        (other / "plugin.json").write_text(json.dumps(manifest))
        root = other
    capture = validate_plugin_package(root, source_revision=revision, policy=policy)
    assert capture.status == "pass" and capture.candidate is not None
    return capture.model_dump(mode="json")


@pytest.mark.parametrize("defect", ["package", "revision"])
def test_source_changed_requires_the_selected_package_and_revision(tmp_path: Path, defect: str) -> None:
    """Foreign valid recaptures are rejected while actual changes stay valid."""
    root, _, passed = _passed(tmp_path)
    (root / "assets" / "late.txt").write_text("late")
    valid = _source_changed_receipt(passed, _capture(root), "changed")
    typed = PluginQualityResult.model_validate(valid)
    assert typed.blocker is not None
    assert typed.blocker.code == "plugin_quality_source_changed"
    SchemaRegistry().validate("plugin-quality.v1", valid)
    _reject_foreign_capture(valid, typed, _foreign(root, defect))
    _assert_unresolved_capture(root, valid)


def _source_changed_receipt(
    passed: PluginQualityResult, changed: PluginPackageValidation, message: str
) -> dict[str, Any]:
    raw = passed.model_dump(mode="json")
    raw.update(status="blocked", final_capture=changed.model_dump(mode="json"))
    raw["blocker"] = {"code": "plugin_quality_source_changed", "message": message}
    return raw


def _reject_foreign_capture(valid: dict[str, Any], typed: PluginQualityResult, capture: dict[str, Any]) -> None:
    assert capture["candidate"] != valid["final_capture"]["candidate"]
    foreign = {**valid, "final_capture": capture}
    for forged in (foreign, typed.model_copy(update={"final_capture": capture})):
        with pytest.raises(ValidationError):
            PluginQualityResult.model_validate(forged)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", foreign)


def _assert_unresolved_capture(root: Path, valid: dict[str, Any]) -> None:
    (root / "linked").symlink_to(root / "plugin.json")
    capture = _capture(root)
    assert capture.status == "blocked" and capture.candidate is None
    unresolved = {**valid, "final_capture": capture.model_dump(mode="json")}
    assert _fixture_present(PluginQualityResult.model_validate(unresolved).final_capture).candidate is None


@pytest.mark.parametrize("field", ["settings", "image"])
def test_source_changed_retains_presentation_bound_to_initial_capture(tmp_path: Path, field: str) -> None:
    """A passed presentation remains consistent with the initial capture after later drift."""
    root, _, passed = _passed(tmp_path)
    (root / "assets" / "icon.png").chmod(0o755)
    raw = _source_changed_receipt(passed, _capture(root), "mode drift")
    valid = PluginQualityResult.model_validate(raw)
    SchemaRegistry().validate("plugin-quality.v1", raw)
    selected = raw["presentation"]
    _change_presentation_digest(selected, field)
    with pytest.raises(ValidationError, match="captured"):
        PluginQualityResult.model_validate(valid.model_copy(update={"presentation": selected}))
    _assert_invalid_capture(raw)


def _child_errors(name: str, child: object) -> list[object]:
    schema = SchemaRegistry().load(name)
    node = schema["$defs"]["PluginQualityChild"] | {"$defs": schema["$defs"]}
    return list(Draft202012Validator(node).iter_errors(child))


@pytest.mark.parametrize("path", ["", " ", "../escape", "skills/a/b", "/skills/a", "skills\\a", "skills/a\nb", "a/b"])
def test_child_selector_rejects_invalid_and_accepts_direct_paths(tmp_path: Path, path: str) -> None:
    """Model, packaged schemas, registry and public service require a direct skills/<name>."""
    root, payload, found, shown = _plugin(tmp_path)
    child = {**_fixture_mapping(_fixture_list(payload["children"])[0]), "path": path}
    forged = {**payload, "children": [child]}
    with pytest.raises(ValidationError):
        PluginQualityRequest.model_validate(forged)
    assert all(_child_errors(n, child) for n in ("plugin-quality-request.v1", "plugin-quality.v1"))
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality-request.v1", forged)
    blocked = asyncio.run(check_plugin_quality(root, forged, assessments=found, presentation_request=shown))
    assert blocked.blocker is not None and blocked.blocker.code == "plugin_quality_request_invalid"
    for direct in ("skills/ordinary", "skills/café-技能"):
        for n in ("plugin-quality-request.v1", "plugin-quality.v1"):
            assert not _child_errors(n, {**child, "path": direct})
