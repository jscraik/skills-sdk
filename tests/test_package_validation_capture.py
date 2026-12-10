"""Exercise diagnostic persistence through the maintainer caller and the SDK CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REVISION = "1" * 40
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "capture_package_validation.py"


def _validate(package: Path, log: Path, name: str) -> subprocess.CompletedProcess[str]:
    package.mkdir()
    (package / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Capture fixture.\n---\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(package), "--source-revision", REVISION, "--diagnostic-file", str(log)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_success_leaves_no_failure_record(tmp_path: Path) -> None:
    log = tmp_path / "success.jsonl"
    result = _validate(tmp_path / "example", log, "example")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == "pass"
    assert not log.exists()


def test_blocked_validation_records_only_safe_metadata(tmp_path: Path) -> None:
    root = tmp_path / "example"
    log = tmp_path / "failure.jsonl"
    result = _validate(root, log, "other")
    assert result.returncode == 2
    assert json.loads(result.stdout)["findings"][0]["code"] == "name_mismatch"
    lines = log.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [{"operation": "validate", "outcome": "blocked", "exit_status": 2}]
    assert log.stat().st_mode & 0o777 == 0o600
    assert list(root.iterdir()) == [root / "SKILL.md"]


@pytest.mark.parametrize("destination", ["missing/record.jsonl", "example/record.jsonl", "existing.jsonl"])
def test_capture_failure_preserves_cli_blocker(tmp_path: Path, destination: str) -> None:
    log = tmp_path / destination
    existing = tmp_path / "existing.jsonl"
    existing.write_text("prior event\n", encoding="utf-8")
    result = _validate(tmp_path / "example", log, "other")
    assert result.returncode == 2
    assert json.loads(result.stdout)["findings"][0]["code"] == "name_mismatch"
    assert "diagnostic could not be saved" in result.stderr
    assert existing.read_text(encoding="utf-8") == "prior event\n"
    if log != existing:
        assert not log.exists()
