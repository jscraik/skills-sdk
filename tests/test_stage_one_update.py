"""Follow a verified whole-plugin update through the same quality consumer."""

import asyncio
from pathlib import Path

import pytest
from test_plugin_quality_update import _update
from test_stage_one_intake import _plugin_input, _source_context, _Verifier

from skills_sdk.evaluation.plugin_quality import check_plugin_quality
from skills_sdk.intake import stage_one
from skills_sdk.intake.stage_one import stage_one_intake
from skills_sdk.intake.stage_one_contracts import (
    StageOneBaseline,
    StageOneBlocked,
    StageOneChild,
    StageOnePluginHandoff,
    StageOneReady,
    StageOneRequest,
)
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.plugin_quality import PluginQualityRequestV4


def _update_request(tmp_path: Path, *, changed: bool = True) -> StageOneRequest:
    fixture, prior = _update(tmp_path, changed=changed)
    quality = PluginQualityRequestV4.model_validate(fixture.request)
    child = quality.children[0]
    assert isinstance(child.request.intake, SkillPackageIntakeContext)
    context = _source_context(child.request.intake, f"plugins/fixture/{child.path}")
    pin = StageOneChild(path=child.path, candidate=child.request.candidate, intake=context)
    fixture.request["children"][0]["request"]["intake"] = context
    quality = PluginQualityRequestV4.model_validate(fixture.request)
    request = _plugin_input(fixture.root, quality, pin, fixture.assessments, fixture.presentation)
    assert quality.baseline.candidate
    baseline = StageOneBaseline(root=prior, candidate=quality.baseline.candidate)
    return request.model_copy(update={"baseline": baseline})


def test_same_directory_cannot_supply_the_baseline(tmp_path: Path) -> None:
    request = _update_request(tmp_path, changed=False)
    assert request.baseline is not None
    verifier = _Verifier()
    aliased = request.baseline.model_copy(update={"root": request.root})
    result = stage_one_intake(request.model_copy(update={"baseline": aliased}), verifier=verifier)
    assert isinstance(result, StageOneBlocked)
    assert (result.gate, result.code) == ("D", "stage_one_baseline_mismatch")
    assert not verifier.calls
    assert isinstance(stage_one_intake(request, verifier=verifier), StageOneReady)


def test_unsupported_prior_plugin_stops_before_verification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _update_request(tmp_path)
    assert request.baseline
    prior = stage_one._prior_capture(request, request.baseline)
    unsupported = prior.model_copy(update={"skills": ()})
    monkeypatch.setattr(stage_one, "_prior_capture", lambda request, baseline: unsupported)
    verifier = _Verifier()
    result = stage_one_intake(request, verifier=verifier)
    assert isinstance(result, StageOneBlocked)
    assert (result.gate, result.code) == ("D", "stage_one_unsupported_profile")
    assert not verifier.calls


def test_update_recaptures_full_baseline_before_quality(tmp_path: Path) -> None:
    request = _update_request(tmp_path)
    assert request.baseline
    manifest = request.baseline.root / "plugin.json"
    original = manifest.read_bytes()
    manifest.write_bytes(original + b" ")
    verifier = _Verifier()
    blocked = stage_one_intake(request, verifier=verifier)
    assert isinstance(blocked, StageOneBlocked) and blocked.gate == "D"
    assert not verifier.calls
    manifest.write_bytes(original)
    ready = stage_one_intake(request, verifier=verifier)
    assert isinstance(ready, StageOneReady) and isinstance(ready.handoff, StageOnePluginHandoff)
    assert ready.selection.binding.baseline_mode_manifest_sha256
    assert asyncio.run(_consume(ready.handoff)) == "local_checks_passed"


async def _consume(handoff: StageOnePluginHandoff) -> str:
    result = await check_plugin_quality(
        handoff.root,
        handoff.request,
        baseline_root=handoff.baseline_root,
        presentation_request=handoff.presentation_request,
        assessments=dict(handoff.assessment_items),
    )
    return result.status
