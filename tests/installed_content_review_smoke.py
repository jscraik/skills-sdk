"""Wheel-only content-review evidence and controlled offline callback proof."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from installed_content_review_contracts import (
    _assert_byte_text,
    _assert_contract_boundaries,
    _assert_contract_rejects,
    _assert_host_boundary_recovery,
    _assert_mapping_and_finding_recovery,
)
from installed_content_review_workers import (
    FixtureReviewer,
    _assert_callback_deadline,
    _assert_daemon_recovery,
    _assert_delayed_observation,
    _assert_recovered,
    _assert_startup_deadline_recovery,
    _assert_wire_boundary_recovery,
)

import skills_sdk
from skills_sdk.cli.main import _UnsupportedContextRead
from skills_sdk.cli.main import main as cli_main
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import execute_content_review
from skills_sdk.models import ContentReviewAssessment
from skills_sdk.validation import assess_content_review


def _review_command(root: Path, path: Path) -> list[str]:
    return ["review-content", str(root), "--source-revision", "1" * 40, "--assessment", str(path)]


def _run_cli(command: list[str], json_output: bool, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    arguments = [sys.executable, "-m", "skills_sdk.cli.main", *command]
    if json_output:
        arguments.append("--json")
    return subprocess.run(arguments, cwd=cwd, capture_output=True, text=True, check=False)


def _assert_assessment_size_recovery(root: Path, assessment: ContentReviewAssessment) -> None:
    path = root.parent / "large-review.json"
    data = assessment.model_dump(mode="json")
    command = _review_command(root, path)
    for repetitions, expected, code in ((90_000, 0, None), (650_000, 2, "content_review_input_limit"), (1, 0, None)):
        data["items"][0]["rationale"] = "Known review. " * repetitions
        path.write_text(json.dumps(data))
        _assert_size_outcome(_run_cli(command, True), expected, code)
    assert assess_content_review(root, source_revision="1" * 40, assessment=assessment).status == "pass"


def _assert_size_outcome(result: subprocess.CompletedProcess[str], expected: int, code: str | None) -> None:
    assert result.returncode == expected and "Traceback" not in result.stderr
    payload = json.loads(result.stdout)
    if code:
        assert payload["code"] == code
    else:
        assert payload["status"] == "pass"


def _assert_reference_binding(root: Path, cwd: Path, assessment: ContentReviewAssessment) -> None:
    malformed = assessment.model_dump(mode="json")
    malformed["evidence"] = [item for item in malformed["evidence"] if item["ref"] == "SKILL.md"]
    malformed["items"][-1]["evidence_ids"] = ["entry"]
    _assert_contract_rejects(ContentReviewAssessment, "content-review-assessment.v1", malformed)
    result = assess_content_review(root, source_revision="1" * 40, assessment=malformed)
    assert result.status == "blocked" and result.findings[0].code == "invalid_content_review"
    path = cwd / "borrowed-evidence.json"
    path.write_text(json.dumps(malformed))
    command = _review_command(root, path)
    for json_output in (False, True):
        process = _run_cli(command, json_output, cwd)
        _assert_reference_cli_rejected(process)


def _assert_reference_cli_rejected(process: subprocess.CompletedProcess[str]) -> None:
    assert process.returncode == 2, process.stderr
    assert "invalid_content_review" in process.stdout and "Traceback" not in process.stderr


def main() -> int:
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    with TemporaryDirectory(prefix="sdk-content-review-") as directory:
        cwd = Path(directory).resolve()
        root = _create_fixture(cwd)
        for description, expected in (("Deletes production", "blocked"), ("Reads supplied examples", "pass")):
            _exercise_review(root, cwd, description, expected)
    print("installed content-review API, offline adapter and supplied CLI: pass")
    return 0


def _create_fixture(cwd: Path) -> Path:
    root = cwd / "review-smoke"
    root.mkdir()
    (root / "references").mkdir()
    (root / "references/guide.md").write_text("# Supplied fixture guide\nRead examples only.\n")
    return root


def _exercise_review(root: Path, cwd: Path, description: str, expected: str) -> None:
    skill = root / "SKILL.md"
    template = (
        "---\nname: review-smoke\ndescription: {description}\n---\n# Read examples\nOnly read supplied examples.\n"
    )
    skill.write_text(template.format(description=description))
    original = skill.read_bytes()
    assessment = _exercise_api(root, expected)
    _assert_reference_binding(root, cwd, assessment)
    path = cwd / "assessment.json"
    path.write_text(assessment.model_dump_json())
    if expected == "pass":
        _exercise_pass_boundaries(root, path, assessment)
    _assert_supplied_cli(root, cwd, path, expected, original)


def _exercise_api(root: Path, expected: str) -> ContentReviewAssessment:
    result = asyncio.run(execute_content_review(root, source_revision="1" * 40, adapter=FixtureReviewer()))
    assert result.status == expected and result.adapter_invoked is True
    assert result.review is not None and result.review.assessment is not None
    return result.review.assessment


def _exercise_pass_boundaries(root: Path, path: Path, assessment: ContentReviewAssessment) -> None:
    _assert_byte_text(root, assessment)
    _assert_callback_deadline(root)
    assert assess_content_review(root, source_revision="1" * 40, assessment=assessment).status == "pass"
    _assert_recovered(root)
    _assert_delayed_observation(root)
    _assert_unsupported_read_recovery(root, path)
    _assert_contract_boundaries(root, assessment)
    _assert_host_boundary_recovery(root, assessment)
    _assert_assessment_size_recovery(root, assessment)
    _assert_wire_boundary_recovery(root)
    _assert_startup_deadline_recovery(root)
    _assert_mapping_and_finding_recovery(root, assessment)
    _assert_daemon_recovery(root)


def _assert_supplied_cli(root: Path, cwd: Path, path: Path, expected: str, original: bytes) -> None:
    command = _review_command(root, path)
    for json_output in (False, True):
        process = _run_cli(command, json_output, cwd)
        assert process.returncode == (0 if expected == "pass" else 2), process.stderr
        assert "Traceback" not in process.stderr
        if json_output:
            assert json.loads(process.stdout)["status"] == expected
        else:
            assert process.stdout.startswith(f"review-content: {expected} (")
        assert (root / "SKILL.md").read_bytes() == original


def _assert_unsupported_read_recovery(root: Path, assessment: Path) -> None:
    command = _review_command(root, assessment)
    for json_output in (False, True):
        arguments = [*command, "--json"] if json_output else command
        _assert_rejected_context_read(arguments, json_output)
        _assert_recovered_context_read(arguments, json_output)


def _assert_rejected_context_read(arguments: list[str], json_output: bool) -> None:
    captured = io.StringIO()
    with (
        patch("skills_sdk.cli.main._read_intake_context", side_effect=_UnsupportedContextRead("unavailable")),
        contextlib.redirect_stdout(captured),
    ):
        assert cli_main(arguments) == 2
    if json_output:
        blocker = json.loads(captured.getvalue())
        assert blocker["code"] == "unsupported_context_read"
        SchemaRegistry().validate("blocker.v1", blocker)
    else:
        assert "unsupported_context_read" in captured.getvalue()


def _assert_recovered_context_read(arguments: list[str], json_output: bool) -> None:
    recovered = io.StringIO()
    with contextlib.redirect_stdout(recovered):
        assert cli_main(arguments) == 0
    if json_output:
        assert json.loads(recovered.getvalue())["status"] == "pass"
    else:
        assert recovered.getvalue().startswith("review-content: pass (")


if __name__ == "__main__":
    raise SystemExit(main())
