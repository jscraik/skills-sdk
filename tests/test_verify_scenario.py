"""Exercise the synthetic validation runner and its rejection path."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import verify_scenario as runner


def test_package_validation_from_empty_directory(tmp_path: Path) -> None:
    output = tmp_path / "proof"
    command = [sys.executable, str(Path(runner.__file__).resolve()), "package-validation", "--output", str(output)]
    subprocess.run(command, cwd=tmp_path, check=True, timeout=180)
    summary = json.loads((output / "summary.json").read_text())
    assert summary["status"] == "pass"
    assert set(summary["failed_checks"]) == {
        "valid",
        "missing-description",
        "invalid-revision",
        "name-mismatch",
        "corrected",
    }
    for name in summary["failed_checks"]:
        _check_evidence(output / name)


def _check_evidence(directory: Path) -> None:
    expected = 0 if directory.name in {"valid", "corrected"} else 2
    assert json.loads((directory / "exit-status.json").read_text()) == {"exit": expected}
    assert json.loads((directory / "filesystem-diff.json").read_text()) == {}


def test_false_success_and_write_fail_the_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "CASES", (runner.CASES[1],))
    monkeypatch.setattr(runner, "_invoke", _false_success)
    assert runner._suite(tmp_path) == 1
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert set(summary["failed_checks"]["missing-description"]) == {"exit", "schema", "unchanged"}
    diff = json.loads((tmp_path / "missing-description" / "filesystem-diff.json").read_text())
    assert "extra" in diff["after"]


def _false_success(command: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    (cwd / runner.NAME / "extra").touch()
    return subprocess.CompletedProcess(command, 0, b"{}", b"")


def test_rejects_candidate_bound_to_another_revision(tmp_path: Path) -> None:
    package = tmp_path / runner.NAME
    package.mkdir()
    case = runner.CASES[0]
    evidence = tmp_path / "proof"
    assert all(runner._run(case, evidence, package).values())
    result = json.loads((evidence / "stdout.json").read_text())
    result["candidate"]["source_revision"] = "3" * 40
    assert runner._checks(case, json.dumps(result).encode())["candidate"] is False


def test_duplicate_status_cannot_hide_a_blocker(tmp_path: Path) -> None:
    package = tmp_path / runner.NAME
    package.mkdir()
    case = runner.CASES[0]
    evidence = tmp_path / "proof"
    assert all(runner._run(case, evidence, package).values())
    original = (evidence / "stdout.json").read_bytes()
    ambiguous = original.replace(b"{", b'{"status":"blocked",', 1)
    assert json.loads(ambiguous)["status"] == "pass"
    assert runner._checks(case, ambiguous)["schema"] is False
