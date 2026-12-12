"""Retained evidence must describe a reachable first-stop quality workflow."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_quality_workflow import _assessment, _package_path, _request

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_local_quality
from skills_sdk.evaluation import quality_workflow as workflow
from skills_sdk.models import LocalCheckResultV2
from tests.installed_observed_calibration_smoke import _fixture_mapping


def _assert_receipt_rejected(payload: dict[str, object], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        LocalCheckResultV2.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("local-check.v2", payload)


def _missing_input_stop(passed: LocalCheckResultV2, stage: str) -> dict[str, Any]:
    forged = passed.model_dump(mode="json")
    index = next(index for index, item in enumerate(forged["stages"]) if item["name"] == stage)
    forged["stages"] = forged["stages"][:index]
    forged.update(
        status="blocked",
        blocked_stage=stage,
        blocker={"code": "quality_input_missing", "message": "Missing input."},
        final_capture=None,
        baseline_final_capture=None,
    )
    if not forged["stages"]:
        forged["applied_policy"] = None
    return forged


def _assert_recoverable_request_codes(invalid: LocalCheckResultV2) -> None:
    for allowed in ("invalid_quality_request", "unexpected_quality_baseline", "invalid_quality_input"):
        corrected = invalid.model_dump(mode="json")
        corrected["blocker"]["code"] = allowed
        SchemaRegistry().validate("local-check.v2", corrected)


def _update_fixture(root: Path) -> tuple[Path, Path, dict[str, object]]:
    request = _request(root, "update")
    package = _package_path(root)
    baseline = root / "baseline" / package.name
    shutil.copytree(package, baseline)
    request["update_baseline"] = dict(_fixture_mapping(request["candidate"]))
    return package, baseline, request


def _patch_review_drift(monkeypatch: pytest.MonkeyPatch, entrypoint: Path, original_bytes: bytes) -> None:
    original = workflow.assess_content_review

    def change_after_review(root: Path, *, source_revision: str, assessment: object) -> object:
        receipt = original(root, source_revision=source_revision, assessment=assessment)
        entrypoint.write_bytes(original_bytes + b"\nChanged after review.\n")
        return receipt

    monkeypatch.setattr(workflow, "assess_content_review", change_after_review)


def _check_update(package: Path, baseline: Path, request: dict[str, object]) -> LocalCheckResultV2:
    return asyncio.run(
        workflow.check_local_quality(package, request, baseline_root=baseline, assessment=_assessment(package))
    )


def _assert_bound_baseline(blocked: LocalCheckResultV2, capture: str, defect: str) -> None:
    assert blocked.blocked_stage == "final-capture"
    assert blocked.baseline_final_capture is not None
    forged = blocked.model_dump(mode="json")
    _change_final_capture(forged, capture, defect)
    _assert_receipt_rejected(forged, f"final {capture} capture")
    SchemaRegistry().validate("local-check.v2", blocked.model_dump(mode="json"))


def _change_final_capture(forged: dict[str, Any], capture: str, defect: str) -> None:
    key = "baseline_final_capture" if capture == "baseline" else "final_capture"
    if defect == "missing":
        forged[key] = None
    elif defect == "package":
        forged[key]["candidate"]["package_id"] = "other-package"
        forged[key]["identity"].update(package_id="other-package", name="other-package")
    else:
        forged[key]["candidate"]["source_revision"] = "2" * 40


def _passing_candidate_receipt(root: Path, intent: str) -> LocalCheckResultV2:
    request = _request(root, intent)
    package = _package_path(root)
    if intent == "update":
        request["update_baseline"] = dict(_fixture_mapping(request["candidate"]))
    return asyncio.run(
        check_local_quality(
            package, request, baseline_root=package if intent == "update" else None, assessment=_assessment(package)
        )
    )


def _candidate_change_stop(passed: LocalCheckResultV2) -> dict[str, Any]:
    valid = passed.model_dump(mode="json")
    receipt = valid["stages"][-1]["receipt"]
    receipt["candidate"]["content_sha256"] = "1" * 64
    receipt["assessment"]["candidate"] = dict(receipt["candidate"])
    receipt["assessment"]["evidence"][0]["sha256"] = "1" * 64
    valid.update(
        status="blocked",
        blocked_stage="candidate_changed",
        blocker={"code": "quality_candidate_changed", "message": "Candidate changed."},
        final_capture=None,
        baseline_final_capture=None,
    )
    return valid


@pytest.mark.parametrize("stage", ["intake", "validate", "scenario-coverage", "scorer-quality", "scorer-calibration"])
def test_missing_input_cannot_stop_input_independent_stage(tmp_path: Path, stage: str) -> None:
    """Reject impossible missing-input stops, retaining genuine missing-content recovery."""
    request = _request(tmp_path)
    package = _package_path(tmp_path)
    passed = asyncio.run(check_local_quality(package, request, assessment=_assessment(package)))
    forged = _missing_input_stop(passed, stage)
    _assert_receipt_rejected(forged, "input-dependent")

    missing = asyncio.run(check_local_quality(package, {**request, "content_review_mode": "observed"}))
    assert missing.blocked_stage == "content-review"
    assert missing.blocker is not None and missing.blocker.code == "quality_input_missing"
    SchemaRegistry().validate("local-check.v2", missing.model_dump(mode="json"))
    SchemaRegistry().validate("local-check.v2", passed.model_dump(mode="json"))


@pytest.mark.parametrize(
    "code", ["quality_final_capture_changed", "quality_candidate_changed", "quality_input_missing", "unrelated_failure"]
)
def test_request_failure_requires_request_blocker_code(tmp_path: Path, code: str) -> None:
    """Reject unrelated recovery codes in an otherwise valid pre-request blocker."""
    request = _request(tmp_path)
    package = _package_path(tmp_path)
    invalid = asyncio.run(check_local_quality(package, {}))
    forged = invalid.model_dump(mode="json")
    forged["blocker"]["code"] = code
    _assert_receipt_rejected(forged, "request blocker code")
    _assert_recoverable_request_codes(invalid)

    recovered = asyncio.run(check_local_quality(package, request, assessment=_assessment(package)))
    assert recovered.status == "local_checks_passed"


@pytest.mark.parametrize(
    ("capture", "defect"),
    [
        ("baseline", "missing"),
        ("baseline", "package"),
        ("baseline", "revision"),
        ("current", "package"),
        ("current", "revision"),
    ],
)
def test_failed_update_final_capture_retains_bound_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capture: str, defect: str
) -> None:
    """Even a failed current capture must retain the selected baseline observation."""
    package, baseline, request = _update_fixture(tmp_path)
    entrypoint = package / "SKILL.md"
    original_bytes = entrypoint.read_bytes()
    with monkeypatch.context() as patch:
        _patch_review_drift(patch, entrypoint, original_bytes)
        blocked = _check_update(package, baseline, request)
    _assert_bound_baseline(blocked, capture, defect)

    entrypoint.write_bytes(original_bytes)
    assert _check_update(package, baseline, request).status == "local_checks_passed"


@pytest.mark.parametrize(
    ("intent", "capture"),
    [("create", "final_capture"), ("update", "final_capture"), ("update", "baseline_final_capture")],
)
def test_candidate_change_forbids_downstream_captures(tmp_path: Path, intent: str, capture: str) -> None:
    """Reject captures after a last-stage candidate mismatch and accept capture-free recovery."""
    passed = _passing_candidate_receipt(tmp_path, intent)
    valid = _candidate_change_stop(passed)
    SchemaRegistry().validate("local-check.v2", valid)
    forged = json.loads(json.dumps(valid))
    assert passed.final_capture is not None
    forged[capture] = passed.final_capture.model_dump(mode="json")

    _assert_receipt_rejected(forged, "final captures")
    SchemaRegistry().validate("local-check.v2", valid)
    SchemaRegistry().validate("local-check.v2", passed.model_dump(mode="json"))
