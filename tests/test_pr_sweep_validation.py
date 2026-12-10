"""Portable PR-sweep validators: accepted, rejected, and corrected input."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.pr_sweep import PrSweepDirtyState, PrSweepValidationResult
from skills_sdk.validation import pr_sweep as pr_sweep_validation
from skills_sdk.validation import validate_pr_sweep_dirty_closeout, validate_recurring_findings
from tests.installed_observed_calibration_smoke import _fixture_list, _fixture_mapping


def _ledger(*, count: int = 3, validated: bool = True, eligible: bool = True) -> dict[str, object]:
    invariant = "latest head must be validated before merge"
    row = {
        "finding_class_id": "finding_latest_head_validation",
        "fingerprint_sha256": hashlib.sha256(invariant.encode()).hexdigest(),
        "normalized_invariant": invariant,
        "root_cause": "stale hosted evidence",
        "occurrences": [_occurrence(number) for number in range(1, count + 1)],
        "guardrail": _guardrail(validated),
        "merge_eligible": eligible,
    }
    return {"schema_version": 1, "classes": [row]}


def _occurrence(number: int) -> dict[str, object]:
    return {
        "repository": "jscraik/example",
        "pull_request": number,
        "evidence_ref": f"https://github.com/jscraik/example/pull/{number}",
    }


def _guardrail(validated: bool) -> dict[str, Any]:
    if validated:
        return {
            "status": "validated",
            "artifact_ref": "validator:latest-head",
            "validation_commands": [{"command": "pytest -q", "status": "pass"}],
        }
    return {
        "status": "blocked",
        "owner": "fixture-owner",
        "blocker_ref": "issue:fixture",
        "expires_at": "2026-10-01T00:00:00Z",
        "next_review_at": "2026-09-30T00:00:00Z",
    }


def _write_ledger(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _fixture_git_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=_fixture_git_environment())


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    (repo / "tracked.txt").write_text("initial\n", encoding="utf-8")
    _git(repo, "add", "tracked.txt")
    _commit(repo, "initial")
    return repo


def _commit(repo: Path, message: str) -> None:
    _git(
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.test",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        message,
    )


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "skills_sdk.cli.main", "verify", *args, "--json", "--robot"],
        capture_output=True,
        text=True,
        check=False,
    )


def test_recurring_ledger_threshold_and_recovery(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    _write_ledger(path, _ledger(count=2, validated=False))
    _assert_accepted_ledger(validate_recurring_findings(path))
    _write_ledger(path, _ledger(validated=False))
    rejected = validate_recurring_findings(path)
    assert rejected.status == "fail"
    assert "merge_eligible must be false" in rejected.findings[0].message
    assert _cli("recurring-findings", str(path)).returncode == 2

    _write_ledger(path, _ledger(validated=False, eligible=False))
    _assert_accepted_ledger(validate_recurring_findings(path))
    command = _cli("recurring-findings", str(path))
    assert command.returncode == 0
    SchemaRegistry().validate("pr-sweep-validation.v1", json.loads(command.stdout))


def _assert_accepted_ledger(result: PrSweepValidationResult) -> None:
    assert result.status == "pass"
    SchemaRegistry().validate("pr-sweep-validation.v1", result.model_dump(mode="json"))


@pytest.mark.parametrize(
    "defect", ["fingerprint", "duplicate_class", "duplicate_occurrence", "date_format", "unknown_field"]
)
def test_recurring_ledger_rejects_defects_then_recovers(tmp_path: Path, defect: str) -> None:
    path = tmp_path / "ledger.json"
    payload = _ledger()
    _damage_ledger(payload, defect)
    _write_ledger(path, payload)
    assert validate_recurring_findings(path).status == "fail"
    _write_ledger(path, _ledger())
    assert validate_recurring_findings(path).status == "pass"


def _damage_ledger(payload: dict[str, Any], defect: str) -> None:
    row = payload["classes"][0]
    if defect == "fingerprint":
        row["fingerprint_sha256"] = "0" * 64
    elif defect == "duplicate_class":
        payload["classes"].append(dict(row))
    elif defect == "duplicate_occurrence":
        row["occurrences"].append(dict(row["occurrences"][0]))
    elif defect == "date_format":
        row["guardrail"] = _guardrail(False)
        row["guardrail"]["expires_at"] = "not-a-date"
    else:
        row["unknown"] = True


def test_dirty_closeout_accounting_never_waives_clean_requirement(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert validate_pr_sweep_dirty_closeout(repo, require_clean=True).status == "pass"
    (repo / "tracked.txt").write_text("modified\n", encoding="utf-8")
    (repo / "file with space.txt").write_text("new\n", encoding="utf-8")
    _git(repo, "add", "tracked.txt")
    _assert_missing_dirty_ledger(repo)
    ledger = tmp_path / "dirty.json"
    _write_ledger(ledger, {"dirty_worktree_ledger": [{"path": "tracked.txt"}, {"path": "file with space.txt"}]})
    _assert_accounted_dirty_worktree(repo, ledger)
    _assert_clean_requirement_preserved(repo, ledger)


def _assert_missing_dirty_ledger(repo: Path) -> None:
    missing = validate_pr_sweep_dirty_closeout(repo)
    assert missing.status == "fail"
    assert {finding.code for finding in missing.findings} == {"dirty_worktree_ledger_required"}
    assert missing.dirty_state is not None
    assert missing.dirty_state.staged_paths == ("tracked.txt",)
    assert missing.dirty_state.untracked_paths == ("file with space.txt",)


def _assert_accounted_dirty_worktree(repo: Path, ledger: Path) -> None:
    accounted = validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger)
    assert accounted.status == "pass"
    assert accounted.unledgered_paths == ()
    SchemaRegistry().validate("pr-sweep-validation.v1", accounted.model_dump(mode="json"))


def _assert_clean_requirement_preserved(repo: Path, ledger: Path) -> None:
    blocked = validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger, require_clean=True)
    assert blocked.status == "fail"
    assert "primary_worktree_dirty" in {finding.code for finding in blocked.findings}
    assert (
        _cli("pr-sweep-dirty-closeout", "--repo-root", str(repo), "--ledger", str(ledger), "--require-clean").returncode
        == 2
    )


def test_dirty_ledger_rejects_host_paths_without_emitting_them(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "tracked.txt").write_text("modified\n", encoding="utf-8")
    ledger = tmp_path / "dirty.json"
    host_path = str(tmp_path / "private.txt")
    _write_ledger(ledger, {"paths": [host_path, "tracked.txt"]})
    rejected = validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger)
    assert rejected.status == "fail"
    assert "invalid_ledger_path" in {finding.code for finding in rejected.findings}
    assert host_path not in rejected.model_dump_json()
    _write_ledger(ledger, {"paths": ["tracked.txt"]})
    recovered = validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger)
    assert recovered.status == "pass"
    assert recovered.ledgered_paths == ("tracked.txt",)


def test_bare_verify_does_not_succeed_without_running_a_check() -> None:
    command = subprocess.run(
        [sys.executable, "-m", "skills_sdk.cli.main", "verify"], capture_output=True, text=True, check=False
    )
    assert command.returncode == 2
    assert "required" in command.stderr


def test_dirty_closeout_unstaged_rename_and_malformed_ledger(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "tracked.txt").rename(repo / "renamed file.txt")
    state = validate_pr_sweep_dirty_closeout(repo)
    assert state.status == "fail"
    assert state.dirty_state is not None
    assert "tracked.txt" in state.dirty_state.unstaged_paths
    assert "renamed file.txt" in state.dirty_state.untracked_paths
    ledger = tmp_path / "dirty.json"
    ledger.write_text("{", encoding="utf-8")
    assert "ledger_unreadable" in {
        finding.code for finding in validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger).findings
    }
    (repo / "renamed file.txt").rename(repo / "tracked.txt")
    assert validate_pr_sweep_dirty_closeout(repo, require_clean=True).status == "pass"


def test_dirty_closeout_staged_rename_accounts_for_both_paths(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "mv", "tracked.txt", "renamed file.txt")
    result = validate_pr_sweep_dirty_closeout(repo)
    assert result.status == "fail"
    assert result.dirty_state is not None
    assert result.dirty_state.staged_paths == ("renamed file.txt", "tracked.txt")
    ledger = tmp_path / "dirty.json"
    _write_ledger(ledger, {"paths": ["renamed file.txt", "tracked.txt"]})
    assert validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger).status == "pass"
    assert validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger, require_clean=True).status == "fail"


def test_dirty_closeout_git_failure_is_typed_blocker(tmp_path: Path) -> None:
    result = validate_pr_sweep_dirty_closeout(tmp_path / "missing")
    assert result.status == "blocked"
    assert result.findings[0].code == "git_status_unavailable"
    assert str(tmp_path) not in result.model_dump_json()


def test_dirty_closeout_blocks_unsafe_combined_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(pr_sweep_validation, "_content_dirty_paths", lambda _repo: {"report:old.txt"})
    result = validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "git_status_unavailable"


def test_dirty_closeout_requires_worktree_top_level(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    nested = repo / "nested"
    nested.mkdir()
    (repo / "outside.txt").write_text("dirty\n", encoding="utf-8")
    result = validate_pr_sweep_dirty_closeout(nested, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "invalid_repo_root"


def test_deep_ledgers_and_looped_repo_root_return_typed_results(tmp_path: Path) -> None:
    ledger = tmp_path / "deep.json"
    ledger.write_text("[" * 1500 + "0" + "]" * 1500, encoding="utf-8")
    _assert_deep_ledger_rejected(ledger)
    repo = _repo(tmp_path)
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    dirty = validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger)
    assert dirty.status == "fail"
    assert dirty.findings[0].code == "ledger_unreadable"
    blocked = validate_pr_sweep_dirty_closeout(loop)
    assert blocked.status == "blocked"
    assert blocked.findings[0].code == "git_status_unavailable"


def _assert_deep_ledger_rejected(ledger: Path) -> None:
    recurring = validate_recurring_findings(ledger)
    assert recurring.status == "fail"
    assert recurring.findings[0].code in {"ledger_unreadable", "ledger_schema"}


@pytest.mark.parametrize(
    "reference",
    ["https://github.com/other/repo/pull/999", "https://github.com/other/repo/actions/runs/999"],
)
def test_recurring_occurrences_bind_pull_identity_and_recover(tmp_path: Path, reference: str) -> None:
    path = tmp_path / "ledger.json"
    payload = _ledger()
    _fixture_mapping(_fixture_list(_fixture_mapping(_fixture_list(payload["classes"])[0])["occurrences"])[0])[
        "evidence_ref"
    ] = reference
    _write_ledger(path, payload)
    assert validate_recurring_findings(path).status == "fail"
    _write_ledger(path, _ledger())
    assert validate_recurring_findings(path).status == "pass"


def test_recurring_accepts_same_repository_actions_run_evidence(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    payload = _ledger()
    _fixture_mapping(_fixture_list(_fixture_mapping(_fixture_list(payload["classes"])[0])["occurrences"])[0])[
        "evidence_ref"
    ] = "https://github.com/jscraik/example/actions/runs/12345"
    _write_ledger(path, payload)
    assert validate_recurring_findings(path).status == "pass"


@pytest.mark.parametrize("payload", ['{"schema_version":1,"schema_version":1,"classes":[]}', '{"classes":NaN}'])
def test_recurring_rejects_noncanonical_json(tmp_path: Path, payload: str) -> None:
    path = tmp_path / "ledger.json"
    path.write_text(payload, encoding="utf-8")
    assert validate_recurring_findings(path).findings[0].code == "ledger_unreadable"


def test_recurring_schema_errors_do_not_echo_host_input(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    secret = str(tmp_path / "private-marker")
    _write_ledger(path, {"schema_version": 1, "classes": [], "unexpected": secret})
    result = validate_recurring_findings(path)
    assert result.status == "fail"
    assert secret not in result.model_dump_json()


@pytest.mark.parametrize("reference", ["../private.txt:12", "C:\\private.txt:12"])
def test_recurring_rejects_unsafe_local_evidence(tmp_path: Path, reference: str) -> None:
    path = tmp_path / "ledger.json"
    payload = _ledger()
    _fixture_mapping(_fixture_mapping(_fixture_list(payload["classes"])[0])["guardrail"])["artifact_ref"] = reference
    _write_ledger(path, payload)
    assert validate_recurring_findings(path).status == "fail"


def test_ledger_reader_rejects_fifo_and_symlink_without_hanging(tmp_path: Path) -> None:
    fifo = tmp_path / "ledger.fifo"
    os.mkfifo(fifo)
    assert validate_recurring_findings(fifo).findings[0].code == "ledger_unreadable"
    source = tmp_path / "source.json"
    _write_ledger(source, _ledger())
    link = tmp_path / "link.json"
    link.symlink_to(source)
    assert validate_recurring_findings(link).findings[0].code == "ledger_unreadable"


def test_dirty_closeout_does_not_run_fsmonitor(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sentinel = tmp_path / "monitor-ran"
    hook = tmp_path / "monitor.sh"
    hook.write_text(f"#!/bin/sh\ntouch '{sentinel}'\nexit 0\n", encoding="utf-8")
    hook.chmod(0o755)
    _git(repo, "config", "core.fsmonitor", str(hook))
    assert validate_pr_sweep_dirty_closeout(repo).status == "pass"
    assert not sentinel.exists()


def test_dirty_closeout_detects_mode_drift_ignored_by_repository_config(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    tracked = repo / "tracked.txt"
    _git(repo, "config", "core.fileMode", "false")
    tracked.chmod(0o755)
    result = validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "git_filesystem_mode_unsupported"
    tracked.chmod(0o644)
    assert validate_pr_sweep_dirty_closeout(repo, require_clean=True).status == "blocked"


def test_dirty_closeout_blocks_plain_file_symlink_representation(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "config", "core.symlinks", "false")
    result = validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "blocked"
    assert result.findings[0].code == "git_filesystem_mode_unsupported"


def test_dirty_closeout_detects_content_drift_with_weakened_stat_config(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    tracked = repo / "tracked.txt"
    original = tracked.stat()
    _git(repo, "config", "core.checkStat", "minimal")
    _git(repo, "config", "core.trustCtime", "false")
    tracked.write_text("changed\n", encoding="utf-8")
    os.utime(tracked, ns=(original.st_atime_ns, original.st_mtime_ns))
    result = validate_pr_sweep_dirty_closeout(repo, require_clean=True)
    assert result.status == "fail"
    assert result.dirty_state is not None
    assert result.dirty_state.unstaged_paths == ("tracked.txt",)
    tracked.write_text("initial\n", encoding="utf-8")
    assert validate_pr_sweep_dirty_closeout(repo, require_clean=True).status == "pass"


def test_dirty_closeout_rename_with_unstaged_edit_reports_destination_only(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "mv", "tracked.txt", "renamed.txt")
    (repo / "renamed.txt").write_text("edited\n", encoding="utf-8")
    result = validate_pr_sweep_dirty_closeout(repo)
    assert result.dirty_state is not None
    assert result.dirty_state.unstaged_paths == ("renamed.txt",)
    assert result.dirty_state.staged_paths == ("renamed.txt", "tracked.txt")


def test_dirty_result_model_rejects_false_pass_accounting() -> None:
    with pytest.raises(ValueError):
        PrSweepValidationResult(
            kind="dirty_closeout",
            status="pass",
            dirty_state=PrSweepDirtyState(unstaged_paths=("changed.txt",), dirty_paths=("changed.txt",)),
        )


def test_dirty_result_requires_inspection_and_registry_coverage() -> None:
    with pytest.raises(ValueError):
        PrSweepValidationResult(kind="dirty_closeout", status="pass")
    forged = PrSweepValidationResult(
        kind="dirty_closeout",
        status="pass",
        dirty_state=PrSweepDirtyState(unstaged_paths=("x",), dirty_paths=("x",)),
        ledgered_paths=("x",),
    ).model_dump(mode="json")
    forged["ledgered_paths"] = ["y"]
    with pytest.raises(ContractError):
        SchemaRegistry().validate("pr-sweep-validation.v1", forged)


@pytest.mark.parametrize("path", ["/absolute/file", "C:\\unsafe\\file", "../escape"])
def test_dirty_result_rejects_nonportable_paths_in_model_and_registry(path: str) -> None:
    with pytest.raises(ValueError):
        PrSweepDirtyState(unstaged_paths=(path,), dirty_paths=(path,))
    valid = PrSweepValidationResult(kind="dirty_closeout", status="pass", dirty_state=PrSweepDirtyState()).model_dump(
        mode="json"
    )
    valid["ledgered_paths"] = [path]
    with pytest.raises(ContractError):
        SchemaRegistry().validate("pr-sweep-validation.v1", valid)


def test_dirty_ledger_ignores_unrecognized_notes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "tracked.txt").write_text("edited\n", encoding="utf-8")
    ledger = tmp_path / "dirty.json"
    _write_ledger(ledger, {"notes": ["https://example.invalid/path"], "paths": ["tracked.txt"]})
    result = validate_pr_sweep_dirty_closeout(repo, ledger_path=ledger)
    assert result.status == "pass"
    assert result.ledgered_paths == ("tracked.txt",)
