"""Keep final source-drift evidence under the capture policy used by the service."""

from __future__ import annotations

import asyncio
import json
from functools import partial
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_plugin_quality import REVISION, _passed, _plugin

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import plugin_quality as service
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.plugin_presentation import PluginPresentationCheck
from skills_sdk.models.plugin_quality import PluginQualityResult
from skills_sdk.models.quality_workflow import LocalCheckResultV2
from skills_sdk.validation.plugin_package import validate_plugin_package
from tests.installed_observed_calibration_smoke import _fixture_list, _fixture_mapping, _fixture_text


@pytest.mark.parametrize("defect", ["revision", "require_version", "require_description"])
def test_root_mismatch_retains_selected_invocation(tmp_path: Path, defect: str) -> None:
    """Foreign invocation parameters cannot masquerade as source-root mismatch."""
    root, request, passed = _passed(tmp_path)
    (root / "assets" / "late.txt").write_text("changed source")
    assert passed.initial_capture is not None
    legitimate = validate_plugin_package(root, source_revision=REVISION, policy=passed.initial_capture.policy)
    _assert_valid_result(_root_mismatch(request, legitimate))
    capture = _capture_different_invocation(root, defect)
    raw = _root_mismatch(request, capture)
    typed = passed.model_copy(
        update={**raw, "initial_capture": capture, "children": (), "presentation": None, "final_capture": None}
    )
    _assert_invalid_results(raw, typed)


def _root_mismatch(request: dict[str, object], capture: PluginPackageValidation) -> dict[str, object]:
    """Report a blocked root mismatch carrying the supplied capture."""
    return {
        "status": "blocked",
        "request": request,
        "initial_capture": capture.model_dump(mode="json"),
        "blocker": {"code": "plugin_quality_root_mismatch", "message": "Root mismatch."},
    }


def _capture_different_invocation(root: Path, defect: str) -> PluginPackageValidation:
    """Capture the source under a different revision or metadata policy."""
    fields = {"require_version": True, "require_description": True}
    if defect != "revision":
        fields[defect] = False
    return validate_plugin_package(
        root,
        source_revision="2" * 40 if defect == "revision" else REVISION,
        policy=PluginValidationPolicy(**fields),
    )


def _assert_valid_result(payload: dict[str, object]) -> PluginQualityResult:
    """Check the typed model and registered schema agree on valid evidence."""
    result = PluginQualityResult.model_validate(payload)
    SchemaRegistry().validate("plugin-quality.v1", payload)
    return result


def _assert_invalid_results(raw: dict[str, object], typed: PluginQualityResult) -> None:
    """Require raw and copied model ingress and the registry to reject the result."""
    for supplied in (raw, typed):
        with pytest.raises(ValidationError):
            PluginQualityResult.model_validate(supplied)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", raw)


def test_identity_drift_returns_an_unbound_blocker_and_restoration_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A renamed root cannot leak a foreign capture or raise instead of blocking."""
    root, request, assessments, presentation = _plugin(tmp_path)
    check = partial(
        service.check_plugin_quality, root, request, assessments=assessments, presentation_request=presentation
    )
    drift = _ManifestIdentityDrift(root / "plugin.json")
    with monkeypatch.context() as patch:
        patch.setattr(service, "validate_plugin_package", drift.observe)
        result = asyncio.run(check())
    _assert_unbound_source_changed(result, drift.calls)
    drift.restore()
    assert asyncio.run(check()).status == "local_checks_passed"


class _ManifestIdentityDrift:
    """Rename the synthetic manifest immediately before the second source capture."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.original = path.read_text()
        self.capture = service.validate_plugin_package
        self.calls = 0

    def observe(self, path: Path, *, source_revision: str, policy: PluginValidationPolicy | None) -> object:
        self.calls += 1
        if self.calls == 2:
            manifest = json.loads(self.original)
            manifest["name"] = "renamed-plugin"
            self.path.write_text(json.dumps(manifest))
        return self.capture(path, source_revision=source_revision, policy=policy)

    def restore(self) -> None:
        """Restore the original synthetic manifest before checking recovery."""
        self.path.write_text(self.original)


def _assert_unbound_source_changed(result: PluginQualityResult, calls: int) -> None:
    """Keep earlier stage proof without exposing a renamed source's candidate."""
    assert result.blocker is not None
    assert calls == 2 and result.blocker.code == "plugin_quality_source_changed"
    assert result.final_capture is not None
    assert result.final_capture.status == "blocked" and result.final_capture.candidate is None
    assert result.final_capture is not None
    assert result.initial_capture is not None
    assert result.final_capture.policy == result.initial_capture.policy
    assert result.presentation is not None
    assert result.children and result.presentation.status == "pass"
    SchemaRegistry().validate("plugin-quality.v1", result.model_dump(mode="json"))
    assert result.release_ready is result.execution_authorized is result.mutation_performed is False


@pytest.mark.parametrize("field", ["require_version", "require_description"])
@pytest.mark.parametrize("source_changed", [False, True])
def test_source_drift_cannot_change_capture_policy(tmp_path: Path, field: str, source_changed: bool) -> None:
    """Reject policy-only and mixed drift while accepting same-policy source changes."""
    root, _request, passed = _passed(tmp_path)
    final = _recapture(root, passed, source_changed)
    blocker = {"code": "plugin_quality_source_changed", "message": "changed"}
    raw = {**passed.model_dump(mode="json"), "status": "blocked", "blocker": blocker}
    if source_changed:
        legitimate = {**raw, "final_capture": final.model_dump(mode="json")}
        assert _assert_valid_result(legitimate).blocker is not None
    altered = final.model_copy(update={"policy": final.policy.model_copy(update={field: False})})
    forged = {**raw, "final_capture": altered.model_dump(mode="json")}
    typed = passed.model_copy(update={"status": "blocked", "blocker": blocker, "final_capture": altered})
    _assert_invalid_results(forged, typed)


def _recapture(root: Path, passed: PluginQualityResult, source_changed: bool) -> PluginPackageValidation:
    """Recapture source while preserving the original selected policy."""
    initial = passed.initial_capture
    assert initial is not None
    if source_changed:
        (root / "assets" / "late.txt").write_text("changed source")
    return validate_plugin_package(root, source_revision=REVISION, policy=initial.policy)


@pytest.mark.parametrize("field", ["sha256", "code"])
def test_bare_digest_and_blocker_code_padding_is_rejected(tmp_path: Path, field: str) -> None:
    """Keep raw and copied result validation aligned with packaged schema rejection."""
    _root, _request, passed = _passed(tmp_path)
    raw = passed.model_dump(mode="json")
    target = _padding_target(raw, field)
    valid = _assert_valid_result(raw)
    target[field] = _fixture_text(target[field]) + " "
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", raw)
    for supplied in (raw, valid.model_copy(update=raw)):
        with pytest.raises(ValidationError):
            PluginQualityResult.model_validate(supplied)


def _padding_target(raw: dict[str, object], field: str) -> dict[str, object]:
    """Locate a retained digest or supply a legitimate public blocker code."""
    if field == "sha256":
        child = _fixture_mapping(_fixture_list(raw["children"])[0])
        stages = map(_fixture_mapping, _fixture_list(child["stages"]))
        receipt = _fixture_mapping(next(stage["receipt"] for stage in stages if stage["name"] == "content-review"))
        assessment = _fixture_mapping(receipt["assessment"])
        return _fixture_mapping(_fixture_list(assessment["evidence"])[0])
    raw.update(status="blocked", presentation=None, final_capture=None)
    raw["blocker"] = {"code": "plugin_quality_presentation_missing", "message": "Missing supplied evidence."}
    return _fixture_mapping(raw["blocker"])


@pytest.mark.parametrize("kind", ["presentation", "child"])
def test_blocked_stage_evidence_retains_selected_revision(tmp_path: Path, kind: str) -> None:
    """A valid foreign receipt cannot justify a current invocation's typed first stop."""
    _root, _request, passed = _passed(tmp_path)
    raw = passed.model_dump(mode="json")
    raw.update(status="blocked", final_capture=None)
    if kind == "presentation":
        _forge_presentation_revision(raw)
    else:
        _forge_child_revision(raw)
    _assert_invalid_results(raw, passed.model_copy(update=raw))


def _forge_presentation_revision(raw: dict[str, object]) -> None:
    """Bind an individually valid presentation receipt from a foreign revision."""
    raw["presentation"] = _foreign_revision(raw["presentation"])
    PluginPresentationCheck.model_validate(raw["presentation"])
    raw["blocker"] = {"code": "plugin_quality_presentation_blocked", "message": "Changed."}


def _forge_child_revision(raw: dict[str, object]) -> None:
    """Bind an individually valid blocked child receipt from a foreign revision."""
    child = _fixture_mapping(_fixture_list(raw["children"])[0])
    child.update(status="blocked", blocked_stage="candidate_changed", final_capture=None)
    child["blocker"] = {"code": "quality_candidate_changed", "message": "Changed."}
    stages = _fixture_list(child["stages"])[:2]
    child["stages"] = stages
    stage = _fixture_mapping(stages[-1])
    assert stage["name"] == "validate"
    stage["receipt"] = _foreign_revision(stage["receipt"])
    LocalCheckResultV2.model_validate(child)
    raw.update(presentation=None)
    raw["blocker"] = {"code": "plugin_quality_child_blocked", "message": "Changed."}


def _foreign_revision(payload: object) -> object:
    """Update both the validation manifest and candidate to the foreign revision."""
    return json.loads(json.dumps(payload).replace(REVISION, "2" * 40))
