"""Whole-plugin composition, first-stop behavior and source recovery."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from installed_observed_calibration_smoke import _fixture_instance, _fixture_present
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_plugin_presentation import _image, _manifest
from test_plugin_presentation import _request as presentation_request
from test_quality_workflow import _assessment, _package_path, _request

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.evaluation import plugin_quality as service_module
from skills_sdk.models.content_review import ContentReviewResult
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.plugin_quality import (
    PluginQualityResult,
    bounded_json_size,
)
from skills_sdk.models.quality_workflow import LocalCheckResultV2
from skills_sdk.validation.plugin_package import validate_plugin_package

REVISION = "1" * 40

_POLICY = PluginValidationPolicy(require_version=True, require_description=True)


def _capture(root: Path, *, revision: str = REVISION) -> PluginPackageValidation:
    return validate_plugin_package(root, source_revision=revision, policy=_POLICY)


def _bind_request(request: dict[str, Any], capture: PluginPackageValidation) -> None:
    assert capture.candidate is not None
    request.update(
        candidate=capture.candidate.model_dump(mode="json"),
        mode_manifest_sha256=capture.mode_manifest_sha256,
    )


def _move_child(root: Path, plugin: Path) -> Path:
    source = _package_path(root)
    child = plugin / "skills" / source.name
    child.parent.mkdir(parents=True)
    shutil.move(source, child)
    return child


def _write_manifest(plugin: Path) -> None:
    _image(plugin / "assets" / "icon.png")
    _manifest(plugin, {"logo": "./assets/icon.png", "composerIcon": "./assets/icon.png", "description": "Fixture"})
    manifest = json.loads((plugin / "plugin.json").read_text())
    manifest.update(version="1.0.0", description="Synthetic fixture.")
    (plugin / "plugin.json").write_text(json.dumps(manifest))


@dataclass(slots=True)
class _PluginFixture:
    root: Path
    request: dict[str, Any]
    assessments: dict[str, object]
    presentation: dict[str, Any]

    @classmethod
    def create(cls, path: Path) -> _PluginFixture:
        return cls(*_plugin(path))

    def check(
        self,
        *,
        request: dict[str, Any] | None = None,
        presentation: bool = True,
    ) -> PluginQualityResult:
        return asyncio.run(
            check_plugin_quality(
                self.root,
                self.request if request is None else request,
                assessments=self.assessments,
                presentation_request=self.presentation if presentation else None,
            )
        )


def _plugin(root: Path) -> tuple[Path, dict[str, object], dict[str, object], dict[str, object]]:
    """Compose real synthetic child quality and image services without external adapters."""
    request = _request(root)
    plugin = root / "plugin"
    child = _move_child(root, plugin)
    _write_manifest(plugin)
    path = child.relative_to(plugin).as_posix()
    payload: dict[str, object] = {"children": [{"path": path, "request": request}]}
    _bind_request(payload, _capture(plugin))
    return plugin, payload, {path: _assessment(child)}, presentation_request(plugin)


def test_plugin_quality_accepts_missing_approval_blocks_and_corrected_input_recovers(tmp_path: Path) -> None:
    """All child checks alone cannot clear whole-plugin presentation or release."""
    fixture = _PluginFixture.create(tmp_path)
    blocked = fixture.check(presentation=False)
    assert blocked.blocker is not None
    assert blocked.blocker.code == "plugin_quality_presentation_missing"
    assert blocked.children[0].status == "local_checks_passed"
    passed = fixture.check()
    assert passed.status == "local_checks_passed"
    assert passed.final_capture == passed.initial_capture
    assert passed.release_ready is passed.evaluation_executed is passed.mutation_performed is False
    _assert_required_passing_evidence(passed.model_dump(mode="json"))


@pytest.mark.parametrize("defect", ["mode", "child", "extra-child", "mcp", "symlink"])
def test_root_drift_or_uncovered_components_stop_before_child_checks(tmp_path: Path, defect: str) -> None:
    """Whole-plugin binding includes mode-only drift, complete membership and unsafe source."""
    fixture = _PluginFixture.create(tmp_path)
    _change_plugin_source(fixture, defect)
    result = fixture.check()
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_root_mismatch"
    assert result.children == ()


@pytest.mark.parametrize("defect", ["omitted", "mismatched"])
def test_quality_rejects_wrong_child_pins_with_matching_root(tmp_path: Path, defect: str) -> None:
    fixture = _PluginFixture.create(tmp_path)
    _add_extra_child(fixture)
    _change_quality_child_pins(fixture.request, defect)
    result = fixture.check(presentation=False)
    assert result.blocker is not None and result.blocker.code == "plugin_quality_root_mismatch"
    capture = _capture(fixture.root)
    assert (capture.status, result.initial_capture) == ("pass", capture)
    assert result.request is not None
    assert result.request.candidate == capture.candidate
    assert result.request is not None
    assert result.request.mode_manifest_sha256 == capture.mode_manifest_sha256
    assert (result.children, result.presentation, result.final_capture) == ((), None, None)


def test_quality_rejects_reordered_child_pins_before_capture(tmp_path: Path) -> None:
    fixture = _PluginFixture.create(tmp_path)
    _add_extra_child(fixture)
    fixture.request["children"].reverse()
    result = fixture.check(presentation=False)
    assert result.blocker is not None and result.blocker.code == "plugin_quality_request_invalid"
    assert (result.request, result.initial_capture, result.children) == (None, None, ())


def _change_quality_child_pins(request: dict[str, Any], defect: str) -> None:
    if defect == "omitted":
        request["children"].pop()
    else:
        child = request["children"][-1]["request"]
        child["candidate"]["content_sha256"] = "0" * 64
        child["coverage_plan"]["candidate"]["content_sha256"] = "0" * 64


def test_child_blocker_retains_actual_stage_and_rejects_false_success(tmp_path: Path) -> None:
    """Missing review stops at content review without a presentation success claim."""
    root, request, _assessments, presentation = _plugin(tmp_path)
    result = asyncio.run(check_plugin_quality(root, request, presentation_request=presentation))
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_child_blocked"
    assert result.children[0].blocked_stage == "content-review"
    assert result.presentation is None
    with pytest.raises(ValidationError):
        PluginQualityResult.model_validate(result.model_copy(update={"status": "local_checks_passed", "blocker": None}))


@pytest.mark.parametrize("supplied_first", [False, True])
def test_multiple_children_stop_before_second_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, supplied_first: bool
) -> None:
    """The first blocked child preserves the bounded passing prefix."""
    fixture = _PluginFixture.create(tmp_path)
    _add_extra_child(fixture)
    calls = _observe_child_checks(monkeypatch)
    assessments = fixture.assessments if supplied_first else None
    result = asyncio.run(check_plugin_quality(fixture.root, fixture.request, assessments=assessments))
    assert len(result.children) == len(calls) == (2 if supplied_first else 1)
    assert result.children[-1].blocked_stage == ("scenario-coverage" if supplied_first else "content-review")
    if supplied_first:
        _assert_retained_prefix_budget(result, fixture.request["children"][0]["path"], monkeypatch)


def _tree_state(root: Path) -> dict[str, tuple[int, bytes]]:
    """Capture every regular file's mode and bytes to prove read-only composition."""
    return {
        str(path.relative_to(root)): (path.stat().st_mode, path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_composition_never_writes_into_the_plugin_source(tmp_path: Path) -> None:
    """Passing and blocked runs leave source bytes, modes and entries unchanged."""
    root, request, assessments, presentation = _plugin(tmp_path)
    before = _tree_state(root)
    asyncio.run(check_plugin_quality(root, request, assessments=assessments))
    asyncio.run(check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation))
    assert _tree_state(root) == before


def test_source_drift_before_initial_capture_is_rejected_and_restoration_recovers(tmp_path: Path) -> None:
    """Drift before the initial capture blocks; restoring original source recovers."""
    root, request, assessments, presentation = _plugin(tmp_path)
    (root / "assets" / "extra.txt").write_text("late")
    stale = asyncio.run(check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation))
    assert stale.blocker is not None
    assert stale.blocker.code == "plugin_quality_root_mismatch"
    assert stale.children == ()
    (root / "assets" / "extra.txt").unlink()
    fresh = asyncio.run(check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation))
    assert fresh.status == "local_checks_passed"


def test_change_at_final_capture_is_rejected_and_restoration_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concurrent source edit cannot turn completed child evidence into plugin success."""
    fixture = _PluginFixture.create(tmp_path)
    changed = fixture.root / "assets" / "concurrent.txt"
    with monkeypatch.context() as patch:
        calls = _change_at_recapture(patch, changed)
        result = fixture.check()
    assert result.blocker is not None
    assert len(calls) == 2 and result.blocker.code == "plugin_quality_source_changed"
    assert result.initial_capture != result.final_capture
    assert result.release_ready is result.execution_authorized is False
    changed.unlink()
    assert fixture.check().status == "local_checks_passed"


def _passed(tmp_path: Path) -> tuple[Path, dict[str, object], PluginQualityResult]:
    """Run the real passing composition once for supplied receipt fixtures."""
    fixture = _PluginFixture.create(tmp_path)
    result = fixture.check()
    assert result.status == "local_checks_passed"
    return fixture.root, fixture.request, result


def test_service_blocks_approvals_that_omit_a_declared_image_and_recovers(tmp_path: Path) -> None:
    fixture = _PluginFixture.create(tmp_path)
    _declare_dark_logo(fixture)
    assert len(fixture.presentation["image_approvals"]) == 1
    blocked = fixture.check()
    assert blocked.blocker is not None and blocked.blocker.code == "plugin_quality_presentation_blocked"
    assert blocked.presentation is not None
    assert blocked.presentation.status == "blocked" and blocked.presentation.images == ()
    assert str(fixture.root) not in blocked.model_dump_json()
    _approve_dark_logo(fixture)
    passed = fixture.check()
    assert passed.status == "local_checks_passed"
    images = _fixture_present(passed.presentation).images
    assert {image.path for image in images} == {"assets/icon.png", "assets/dark.png"}


def _assert_required_passing_evidence(payload: dict[str, Any]) -> None:
    registry = SchemaRegistry()
    registry.validate("plugin-quality.v1", payload)
    assert Draft202012Validator(registry.load("plugin-quality.v1")).is_valid(payload)
    for field, value in (("children", []), ("final_capture", None), ("presentation", None)):
        with pytest.raises(ContractError):
            registry.validate("plugin-quality.v1", {**payload, field: value})


def _change_plugin_source(fixture: _PluginFixture, defect: str) -> None:
    root = fixture.root
    if defect == "mode":
        (root / "assets" / "icon.png").chmod(0o755)
    elif defect == "child":
        (root / fixture.request["children"][0]["path"] / "SKILL.md").write_text("changed")
    elif defect == "extra-child":
        extra = root / "skills" / "extra"
        extra.mkdir()
        (extra / "SKILL.md").write_text("---\nname: extra\ndescription: Review examples.\n---\n# Extra\n")
    elif defect == "mcp":
        (root / "mcp.json").write_text("{}")
    else:
        (root / "linked").symlink_to(root / "plugin.json")


def _add_extra_child(fixture: _PluginFixture) -> None:
    root, request = fixture.root, fixture.request
    source = root / request["children"][0]["path"]
    extra = root / "skills" / "zz-extra"
    shutil.copytree(source, extra)
    text = (extra / "SKILL.md").read_text().replace("name: " + source.name, "name: zz-extra")
    (extra / "SKILL.md").write_text(text)
    capture = _capture(root)
    assert capture.status == "pass"
    extra_request = json.loads(json.dumps(request["children"][0]["request"]))
    candidate = _fixture_present(capture.skills[1].validation.candidate).model_dump(mode="json")
    extra_request["candidate"] = extra_request["coverage_plan"]["candidate"] = candidate
    request["children"].append({"path": "skills/zz-extra", "request": extra_request})
    _bind_request(request, capture)


def _observe_child_checks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    calls: list[Path] = []
    actual = service_module.check_local_quality

    async def observe(path: Path, selected: object, **kwargs: Any) -> LocalCheckResultV2:
        calls.append(path)
        return await actual(path, selected, **kwargs)

    monkeypatch.setattr(service_module, "check_local_quality", observe)
    return calls


def _assert_retained_prefix_budget(result: PluginQualityResult, path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.models import plugin_quality as model

    assessment = _fixture_present(
        _fixture_instance(result.children[0].stages[-1].receipt, ContentReviewResult).assessment
    ).model_dump(mode="json")
    size = bounded_json_size({path: assessment}, 10**9)
    monkeypatch.setattr(model, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", size - 1)
    with pytest.raises(ValidationError, match="aggregate"):
        PluginQualityResult.model_validate(result)
    monkeypatch.setattr(model, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", size)
    assert PluginQualityResult.model_validate(result) == result


def _change_at_recapture(monkeypatch: pytest.MonkeyPatch, changed: Path) -> list[Path]:
    capture = service_module.validate_plugin_package
    calls: list[Path] = []

    def observe(path: Path, *, source_revision: str, policy: PluginValidationPolicy) -> object:
        calls.append(path)
        if len(calls) == 2:
            changed.write_text("concurrent edit", encoding="utf-8")
        return capture(path, source_revision=source_revision, policy=policy)

    monkeypatch.setattr(service_module, "validate_plugin_package", observe)
    return calls


def _declare_dark_logo(fixture: _PluginFixture) -> None:
    root = fixture.root
    _image(root / "assets" / "dark.png")
    manifest = json.loads((root / "plugin.json").read_text())
    manifest["extensions"]["com.openai"]["interface"]["logoDark"] = "./assets/dark.png"
    (root / "plugin.json").write_text(json.dumps(manifest))
    _bind_request(fixture.request, _capture(root))
    fixture.presentation = presentation_request(root)


def _approve_dark_logo(fixture: _PluginFixture) -> None:
    approvals = fixture.presentation["image_approvals"]
    image_path = "assets/dark.png"
    image_sha256 = hashlib.sha256((fixture.root / image_path).read_bytes()).hexdigest()
    approvals.append({**approvals[0], "image_path": image_path, "image_sha256": image_sha256})
