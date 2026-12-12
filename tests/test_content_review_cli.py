"""Review-content command ingress and receipt verification."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import UserDict
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from pydantic import ValidationError
from test_content_review import REVISION, _assess, _fixture

from skills_sdk.cli import main as main_module
from skills_sdk.cli.main import main
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.content_review import (
    ContentReviewAssessment,
    ContentReviewExecutionResult,
    ContentReviewResult,
)
from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity
from skills_sdk.validation.content_review import assess_content_review
from tests.installed_observed_calibration_smoke import _fixture_list, _fixture_mapping


def test_large_valid_assessment_cli_matches_public_api(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, data = _fixture(tmp_path)
    _fixture_mapping(_fixture_list(data["items"])[0])["rationale"] = "Known review. " * 90_000
    review = ContentReviewAssessment.model_validate(data)
    SchemaRegistry().validate("content-review-assessment.v1", review.model_dump(mode="json"))
    assert assess_content_review(root, source_revision=REVISION, assessment=data).status == "pass"
    assessment = tmp_path / "large-assessment.json"
    assessment.write_text(json.dumps(data))
    assert (
        main(["review-content", str(root), "--source-revision", REVISION, "--assessment", str(assessment), "--json"])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "pass"


def test_assessment_size_budget_rejects_and_recovers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, data = _fixture(tmp_path)
    malformed = deepcopy(data)
    _fixture_mapping(_fixture_list(malformed["items"])[0])["rationale"] = "Known review. " * 650_000
    _assert_oversized_assessment_rejected(root, malformed)
    assessment = tmp_path / "oversized-assessment.json"
    assessment.write_text(json.dumps(malformed))
    command = _review_command(root, assessment, True)
    assert main(command) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "content_review_input_limit"
    assessment.write_text(json.dumps(data))
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"


@pytest.mark.parametrize("json_output", [False, True])
def test_cli_rejection_and_corrected_input(tmp_path: Path, json_output: bool) -> None:
    root, data = _fixture(tmp_path)
    assessment = tmp_path / "assessment.json"
    assessment.write_text("{}")
    command = [sys.executable, "-m", "skills_sdk.cli.main", *_review_command(root, assessment, json_output)]
    rejected = subprocess.run(command, capture_output=True, text=True, check=False)
    assert rejected.returncode == 2
    assert "Traceback" not in rejected.stderr
    _assert_cli_result_rejected(rejected.stdout, json_output)
    assessment.write_text(json.dumps(data))
    accepted = subprocess.run(command, capture_output=True, text=True, check=False)
    assert accepted.returncode == 0
    assert "Traceback" not in accepted.stderr
    _assert_review_accepted(accepted.stdout, json_output)


@pytest.mark.parametrize("json_output", [False, True])
@pytest.mark.parametrize("capability", ["O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK", "supports_dir_fd"])
def test_cli_unsupported_assessment_read_is_a_typed_blocker(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    json_output: bool,
    capability: str,
) -> None:
    root, data = _fixture(tmp_path)
    assessment = tmp_path / "assessment.json"
    assessment.write_text(json.dumps(data))
    command = _review_command(root, assessment, json_output)
    _reject_unsupported_read(monkeypatch, capability, command)
    _assert_unavailable_read(capsys, json_output)
    assert main(command) == 0
    _assert_read_recovery(capsys, json_output)


@pytest.mark.parametrize("payload", [None, b"{", b"\xff", b'{"items": [], "items": []}', b"[" * 10_000 + b"]" * 10_000])
def test_cli_other_assessment_read_errors_remain_invalid_reviews(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], payload: bytes | None
) -> None:
    root, _data = _fixture(tmp_path)
    assessment = tmp_path / "assessment.json"
    if payload is not None:
        assessment.write_bytes(payload)
    command = ["review-content", str(root), "--source-revision", REVISION, "--assessment", str(assessment), "--json"]
    assert main(command) == 2
    captured = capsys.readouterr()
    assert captured.err == ""
    result = json.loads(captured.out)
    assert result["status"] == "blocked"
    assert result["findings"][0]["code"] == "invalid_content_review"
    SchemaRegistry().validate("content-review.v1", result)


def _blocked_payload() -> dict[str, object]:
    finding = SkillPackageFinding(
        code="fixture_blocked", severity=ValidationSeverity.BLOCKER, message="Blocked fixture"
    )
    return {"candidate": None, "status": "blocked", "findings": [finding.model_dump(mode="json")]}


@pytest.mark.parametrize("value", [0, 1, "false", "true", b"false", None])
@pytest.mark.parametrize(
    ("model", "schema", "field"),
    [
        (ContentReviewResult, "content-review.v1", "semantic_review_executed"),
        (ContentReviewResult, "content-review.v1", "promotion_authorized"),
        (ContentReviewResult, "content-review.v1", "network_used"),
        (ContentReviewResult, "content-review.v1", "mutation_performed"),
        (ContentReviewExecutionResult, "content-review-execution.v1", "promotion_authorized"),
        (ContentReviewExecutionResult, "content-review-execution.v1", "adapter_invoked"),
    ],
)
def test_proof_flags_require_exact_booleans(
    value: object, model: type[ContentReviewResult] | type[ContentReviewExecutionResult], schema: str, field: str
) -> None:
    payload = {**_blocked_payload(), field: value}
    with pytest.raises(ValidationError):
        model.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate(schema, payload)
    corrected = {**payload, field: False}
    model.model_validate(corrected)
    SchemaRegistry().validate(schema, corrected)


@pytest.mark.parametrize("missing", ["candidate", "reviewer", "both"])
def test_invocation_claim_requires_candidate_and_reviewer(tmp_path: Path, missing: str) -> None:
    _root, data = _fixture(tmp_path)
    payload = {
        **_blocked_payload(),
        "adapter_invoked": True,
        "candidate": data["candidate"],
        "reviewer": data["reviewer"],
    }
    corrected = dict(payload)
    for field in ("candidate", "reviewer") if missing == "both" else (missing,):
        payload[field] = None
    _require_execution_receipt_correction(payload, corrected)


def test_returned_review_requires_observed_invocation(tmp_path: Path) -> None:
    root, data = _fixture(tmp_path)
    review = _assess(root, data)
    assert review.assessment is not None
    payload = {
        **_blocked_payload(),
        "candidate": data["candidate"],
        "reviewer": data["reviewer"],
        "review": review.model_dump(mode="json"),
        "assessment_sha256": canonical_json_sha256(review.assessment.model_dump(mode="json")),
        "adapter_invoked": False,
    }
    _require_execution_receipt_correction(payload, {**payload, "adapter_invoked": True})


@pytest.mark.parametrize(
    "model,schema",
    [(ContentReviewResult, "content-review.v1"), (ContentReviewExecutionResult, "content-review-execution.v1")],
)
def test_warning_only_blocked_result_requires_actual_blocker(
    model: type[ContentReviewResult] | type[ContentReviewExecutionResult], schema: str
) -> None:
    payload = _blocked_payload()
    _fixture_mapping(_fixture_list(payload["findings"])[0])["severity"] = "warning"
    with pytest.raises(ValidationError):
        model.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate(schema, payload)
    _fixture_mapping(_fixture_list(payload["findings"])[0])["severity"] = "blocker"
    model.model_validate(payload)
    SchemaRegistry().validate(schema, payload)


def _assert_oversized_assessment_rejected(root: Path, malformed: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="exceeds eight MiB"):
        ContentReviewAssessment.model_validate(malformed)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("content-review-assessment.v1", malformed)
    rejected = _assess(root, malformed)
    assert rejected.findings[0].code == "invalid_content_review"


def _review_command(root: Path, assessment: Path, json_output: bool) -> list[str]:
    command = ["review-content", str(root), "--source-revision", REVISION, "--assessment", str(assessment)]
    if json_output:
        command.append("--json")
    return command


def _assert_cli_result_rejected(output: str, json_output: bool) -> None:
    if json_output:
        assert json.loads(output)["findings"][0]["code"] == "invalid_content_review"
    else:
        assert output.startswith("review-content: blocked (")
        assert "invalid_content_review" in output


def _assert_review_accepted(output: str, json_output: bool) -> None:
    if json_output:
        assert json.loads(output)["status"] == "pass"
    else:
        assert output.startswith("review-content: pass (")


def _reject_unsupported_read(monkeypatch: pytest.MonkeyPatch, capability: str, command: list[str]) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(main_module.os, capability, set() if capability == "supports_dir_fd" else 0)
        assert main(command) == 2


def _assert_unavailable_read(capsys: pytest.CaptureFixture[str], json_output: bool) -> None:
    captured = capsys.readouterr()
    assert captured.err == ""
    if json_output:
        blocker = json.loads(captured.out)
        assert blocker["code"] == "unsupported_context_read"
        assert blocker["evidence_refs"] == ["docs/compatibility.md"]
        SchemaRegistry().validate("blocker.v1", blocker)
    else:
        assert captured.out.startswith("review-content: blocked\n")
        assert "unsupported_context_read" in captured.out


def _assert_read_recovery(capsys: pytest.CaptureFixture[str], json_output: bool) -> None:
    captured = capsys.readouterr()
    assert captured.err == ""
    _assert_review_accepted(captured.out, json_output)
    if json_output:
        SchemaRegistry().validate("content-review.v1", json.loads(captured.out))


def _require_execution_receipt_correction(payload: dict[str, Any], corrected: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ContentReviewExecutionResult.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("content-review-execution.v1", payload)
    ContentReviewExecutionResult.model_validate(corrected)
    SchemaRegistry().validate("content-review-execution.v1", corrected)


def test_streaming_findings_and_evidence_ids_are_not_consumed(tmp_path: Path) -> None:
    _root, data = _fixture(tmp_path)
    item = ContentReviewAssessment.model_validate(data).items[0]
    evidence_ids = iter(item.evidence_ids)
    with pytest.raises(ValidationError):
        type(item).model_validate({**item.model_dump(mode="json"), "evidence_ids": evidence_ids})
    assert tuple(evidence_ids) == item.evidence_ids
    findings = _fixture_list(_blocked_payload()["findings"])
    iterator = iter(findings)
    with pytest.raises(ValidationError):
        ContentReviewResult.model_validate({**_blocked_payload(), "findings": iterator})
    assert list(iterator) == findings


@pytest.mark.parametrize("container", [dict, UserDict, MappingProxyType])
@pytest.mark.parametrize("reference", ["docs/a.md", b"docs/a.md"])
@pytest.mark.parametrize(
    "model,schema",
    [(ContentReviewResult, "content-review.v1"), (ContentReviewExecutionResult, "content-review-execution.v1")],
)
def test_nested_finding_refs_reject_without_consumption_and_recover(
    container: Callable, reference: str | bytes, model: type[ContentReviewResult], schema: str
) -> None:
    finding = _fixture_mapping(_fixture_list(_blocked_payload()["findings"])[0])
    references = (value for value in (reference,))
    payload = {**_blocked_payload(), "findings": [container({**finding, "evidence_refs": references})]}
    with pytest.raises(ValidationError):
        model.model_validate(payload)
    with pytest.raises(ContractError):
        SchemaRegistry().validate(schema, payload)
    assert list(references) == [reference]
    for corrected_refs in (["docs/a.md"], ("docs/a.md",)):
        corrected = {**_blocked_payload(), "findings": [{**finding, "evidence_refs": corrected_refs}]}
        assert model.model_validate(corrected).findings[0].evidence_refs == ("docs/a.md",)
        SchemaRegistry().validate(schema, corrected)
