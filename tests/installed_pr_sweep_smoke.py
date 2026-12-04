"""Installed-wheel smoke for both PR-sweep validators without Agent-Skills."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import skills_sdk
from skills_sdk.validation import validate_pr_sweep_dirty_closeout, validate_recurring_findings

INVARIANT = "latest head must be validated before merge"
TRACKED_FILE = "tracked.txt"
CLEAN_CONTENT = "initial\n"
DIRTY_CONTENT = "changed\n"
RECURRING_FILE = "recurring.json"


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a local fixture command and retain stdout and stderr for assertions."""
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)


def _verify_command(route: str, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Invoke the installed verifier using the robot JSON interface."""
    base = (sys.executable, "-m", "skills_sdk.cli.main", "verify", route)
    return _run(*base, *args, "--json", "--robot", cwd=cwd)


def _ledger(eligible: bool) -> dict[str, object]:
    """Create a controlled ledger with one recurring finding class."""
    return {"schema_version": 1, "classes": [_finding_class(eligible)]}


def _finding_class(eligible: bool) -> dict[str, object]:
    """Bind the stable invariant and evidence to the class's guardrail."""
    return {
        "finding_class_id": "finding_latest_head_validation",
        "fingerprint_sha256": hashlib.sha256(INVARIANT.encode()).hexdigest(),
        "normalized_invariant": INVARIANT,
        "root_cause": "stale hosted evidence",
        "occurrences": [_occurrence(number) for number in range(1, 4)],
        "guardrail": _blocked_guardrail(),
        "merge_eligible": eligible,
    }


def _occurrence(number: int) -> dict[str, object]:
    """Give one synthetic recurring occurrence a distinct PR reference."""
    return {
        "repository": "jscraik/example",
        "pull_request": number,
        "evidence_ref": f"https://github.com/jscraik/example/pull/{number}",
    }


def _blocked_guardrail() -> dict[str, object]:
    """Retain a dated blocked guardrail in the offline ledger fixture."""
    return {
        "status": "blocked",
        "owner": "fixture-owner",
        "blocker_ref": "issue:fixture",
        "expires_at": "2026-10-01T00:00:00Z",
        "next_review_at": "2026-09-30T00:00:00Z",
    }


def _write_ledger(ledger: Path, *, eligible: bool) -> None:
    """Replace the disposable ledger with the selected merge eligibility."""
    ledger.write_text(json.dumps(_ledger(eligible)), encoding="utf-8")


def _check_recurring_findings(root: Path) -> None:
    """Check the API and CLI reject a ledger that violates its guardrail."""
    ledger = root / RECURRING_FILE
    _write_ledger(ledger, eligible=False)
    assert validate_recurring_findings(ledger).status == "pass"
    _check_recurring_cli(ledger, expected_exit=0)
    _write_ledger(ledger, eligible=True)
    assert validate_recurring_findings(ledger).status == "fail"
    _check_recurring_cli(ledger, expected_exit=2)
    _write_ledger(ledger, eligible=False)
    assert validate_recurring_findings(ledger).status == "pass"


def _check_recurring_cli(ledger: Path, *, expected_exit: int) -> None:
    """Check the matching installed exit code and acceptance status."""
    command = _verify_command("recurring-findings", str(ledger), cwd=ledger.parent)
    assert command.returncode == expected_exit, command.stderr
    if expected_exit == 0:
        assert json.loads(command.stdout)["status"] == "pass"


def _create_repository(repo: Path) -> None:
    """Initialize an isolated repository with one tracked clean file."""
    repo.mkdir()
    assert _run("git", "init", cwd=repo).returncode == 0
    (repo / TRACKED_FILE).write_text(CLEAN_CONTENT, encoding="utf-8")
    assert _run("git", "add", TRACKED_FILE, cwd=repo).returncode == 0
    _commit_fixture(repo)


def _commit_fixture(repo: Path) -> None:
    """Commit the synthetic file without using the caller's Git identity or signing."""
    options = (
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.test",
        "-c",
        "commit.gpgsign=false",
    )
    result = _run("git", *options, "commit", "-m", "initial", cwd=repo)
    assert result.returncode == 0, result.stderr


def _check_dirty_closeout(root: Path) -> None:
    """Check clean, dirty and restored status through the installed wheel."""
    repo = root / "repo"
    _create_repository(repo)
    tracked = repo / TRACKED_FILE
    assert validate_pr_sweep_dirty_closeout(repo, require_clean=True).status == "pass"
    tracked.write_text(DIRTY_CONTENT, encoding="utf-8")
    assert validate_pr_sweep_dirty_closeout(repo, require_clean=True).status == "fail"
    _check_dirty_cli(repo)
    tracked.write_text(CLEAN_CONTENT, encoding="utf-8")
    assert validate_pr_sweep_dirty_closeout(repo, require_clean=True).status == "pass"


def _check_dirty_cli(repo: Path) -> None:
    """Require the CLI to fail closed on the dirty temporary checkout."""
    command = _verify_command(
        "pr-sweep-dirty-closeout",
        "--repo-root",
        str(repo),
        "--require-clean",
        cwd=repo.parent,
    )
    assert command.returncode == 2, command.stderr


def main() -> int:
    """Exercise both installed PR-sweep validators in a temporary workspace."""
    installed = str(Path(skills_sdk.__file__).resolve())
    assert "agent-skills" not in installed
    assert "site-packages" in installed
    with TemporaryDirectory(prefix="sdk-pr-sweep-smoke-") as directory:
        root = Path(directory)
        _check_recurring_findings(root)
        _check_dirty_closeout(root)
    print("installed PR-sweep API and CLI: pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
