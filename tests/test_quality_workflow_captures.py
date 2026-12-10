"""Check repeated, final, baseline, and blocked package capture contracts."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_quality_workflow import _assessment, _changing_review, _copied_update_baseline
from test_quality_workflow_receipts import _passing_quality, _reject_receipt, _verify_registry_receipt

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import quality_workflow as workflow
from skills_sdk.models.quality_workflow import LocalCheckResultV2


@pytest.mark.parametrize("target", ["final_capture", "baseline_final_capture", "baseline", "validate"])
def test_quality_capture_rejects_manifest_digest_contradictions_and_recovers(tmp_path: Path, target: str) -> None:
    result = _passing_quality(tmp_path, "update")
    forged = result.model_dump(mode="json")
    _capture(forged, target)["files"][0]["sha256"] = "0" * 64
    _reject_receipt(forged, "digest must match")
    _verify_registry_receipt(result)
    if target.endswith("capture"):
        _reject_typed_capture_edit(result, target)


def _reject_typed_capture_edit(result: LocalCheckResultV2, target: str) -> None:
    original = getattr(result, target)
    files = (original.files[0].model_copy(update={"sha256": "0" * 64}), *original.files[1:])
    forged = original.model_copy(update={"files": files})
    with pytest.raises(ValidationError, match="digest must match"):
        LocalCheckResultV2.model_validate(result.model_copy(update={target: forged}))


@pytest.mark.parametrize("target", ["baseline", "validate", "final_capture", "baseline_final_capture"])
def test_blocked_quality_capture_binds_manifest_and_recovers(tmp_path: Path, target: str) -> None:
    result = _passing_quality(tmp_path, "update")
    raw = result.model_dump(mode="json")
    capture = _make_blocked_capture(raw, target)
    valid = LocalCheckResultV2.model_validate(raw)
    capture["files"][0]["sha256"] = "0" * 64
    _reject_receipt(raw, "digest must match")
    _verify_registry_receipt(valid)


def _make_blocked_capture(raw: dict[str, Any], target: str) -> dict[str, Any]:
    code = "quality_final_capture_changed" if target.endswith("capture") else "quality_stage_incomplete"
    raw.update(status="blocked", blocker={"code": code, "message": "Fixture blocker."})
    if target.endswith("capture"):
        raw["blocked_stage"] = "final-capture"
        capture = raw[target]
    else:
        capture = _stop_at_capture(raw, target)
    capture.update(
        status="blocked", findings=[{"code": "fixture_blocked", "severity": "blocker", "message": "Fixture."}]
    )
    return capture


def _stop_at_capture(raw: dict[str, Any], name: str) -> dict[str, Any]:
    raw.update(blocked_stage=name, final_capture=None, baseline_final_capture=None)
    index = next(index for index, stage in enumerate(raw["stages"]) if stage["name"] == name)
    raw["stages"] = raw["stages"][: index + 1]
    if name == "baseline":
        raw["applied_policy"] = None
    return raw["stages"][-1]["receipt"]


def _capture(result: dict[str, Any], location: str) -> dict[str, Any]:
    """Select a serialized validation observation without altering sibling evidence."""
    if location in {"final_capture", "baseline_final_capture"}:
        return result[location]
    stage = next(item for item in result["stages"] if item["name"] == location)
    return stage["receipt"]


def _reject_and_recover(forged: dict[str, object], original: LocalCheckResultV2, message: str) -> None:
    """Reject raw, copied typed and registry inputs, then accept the actual receipt."""
    with pytest.raises(ValidationError, match=message):
        LocalCheckResultV2.model_validate(forged)
    with pytest.raises(ValidationError, match=message):
        LocalCheckResultV2.model_validate(LocalCheckResultV2.model_construct(None, **forged))
    with pytest.raises(ContractError):
        SchemaRegistry().validate("local-check.v2", forged)
    LocalCheckResultV2.model_validate(original)
    SchemaRegistry().validate("local-check.v2", original.model_dump(mode="json"))


@pytest.mark.parametrize(
    ("location", "field"),
    [("baseline", "package")]
    + [
        (location, field)
        for location in ("final_capture", "baseline_final_capture")
        for field in ("package", "version", "role", "size")
    ],
)
def test_blocked_capture_identity_binds_candidate_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, location: str, field: str
) -> None:
    """Retain actual symlink blockers while rejecting a contradictory package identity."""
    request, package, baseline = _copied_update_baseline(tmp_path)
    fixture = _ObservedUpdate(request, package, baseline)
    target = package if location == "final_capture" else baseline
    unsafe = target / "unsafe-link"
    blocked = _capture_with_symlink(fixture, location, unsafe, monkeypatch)
    _reject_blocked_identity(blocked, location, field)
    unsafe.unlink()
    assert fixture.run().status == "local_checks_passed"


@dataclass(frozen=True, slots=True)
class _ObservedUpdate:
    request: dict[str, object]
    package: Path
    baseline: Path

    def run(self) -> LocalCheckResultV2:
        return asyncio.run(
            workflow.check_local_quality(
                self.package, self.request, baseline_root=self.baseline, assessment=_assessment(self.package)
            )
        )


def _capture_with_symlink(
    fixture: _ObservedUpdate, location: str, unsafe: Path, monkeypatch: pytest.MonkeyPatch
) -> LocalCheckResultV2:
    add_link = partial(unsafe.symlink_to, unsafe.parent / "SKILL.md")
    if location == "baseline":
        add_link()
        blocked = fixture.run()
        assert blocked.blocked_stage == "baseline"
        return blocked
    with monkeypatch.context() as scoped:
        scoped.setattr(workflow, "assess_content_review", _changing_review(add_link))
        blocked = fixture.run()
    assert blocked.blocked_stage == "final-capture"
    return blocked


def _reject_blocked_identity(blocked: LocalCheckResultV2, location: str, field: str) -> None:
    forged = blocked.model_dump(mode="json")
    capture = _capture(forged, location)
    assert capture["status"] == "blocked" and capture["candidate"] is not None and capture["identity"] is not None
    _edit_validation_capture(capture, field)
    message = {
        "package": "capture identity",
        "role": "package manifest file role must match its path",
    }.get(field, "repeated validation")
    _reject_and_recover(forged, blocked, message)


def _edit_validation_capture(capture: dict[str, Any], field: str) -> None:
    if field == "package":
        capture["identity"].update(package_id="other-package", name="other-package")
    elif field == "version":
        capture["identity"]["version"] = "changed-version"
    elif field == "role":
        capture["files"][0]["role"] = "asset"
    elif field == "size":
        capture["files"][0]["size_bytes"] += 1
    else:
        capture["findings"].append(
            {"code": "invented_warning", "severity": "warning", "message": "Invented warning.", "evidence_refs": []}
        )


@pytest.mark.parametrize("location", ["validate", "final_capture", "baseline", "baseline_final_capture"])
@pytest.mark.parametrize("field", ["version", "role", "size", "findings"])
def test_unchanged_repeated_validations_agree_and_recover(tmp_path: Path, location: str, field: str) -> None:
    """Reject metadata differences omitted from candidate content identity hashing."""
    passed = _passing_quality(tmp_path, "update")
    forged = json.loads(passed.model_dump_json())
    _edit_validation_capture(_capture(forged, location), field)
    message = "package manifest file role must match its path" if field == "role" else "repeated validation"
    _reject_and_recover(forged, passed, message)
