"""Exercise the CircleCI rerun join against one prepared revision."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from test_ci_dynamic import _prepare

from scripts import ci_rerun, ci_test_shards

_FIRST, _CURRENT, _PIPELINE, _PREPARE, _OTHER = [str(UUID(int=index)) for index in range(1, 6)]
_PROJECT = "circleci/organization/project"
_REVISION = "a" * 40
_CATALOG = ["test_first.py::test_pass", "test_retry.py::test_case[0]", "test_retry.py::test_case[1]"]


def _workflow(workflow: str, day: int) -> dict[str, Any]:
    return {
        "id": workflow,
        "pipeline_id": _PIPELINE,
        "project_slug": _PROJECT,
        "name": "validation",
        "created_at": f"2026-12-{day:02}T12:00:00.000Z",
        "stopped_at": f"2026-12-{day:02}T12:30:00.000Z",
    }


def _job(number: int, status: str) -> dict[str, Any]:
    return {
        "name": "tests",
        "project_slug": _PROJECT,
        "job_number": number,
        "status": status,
        "dependencies": [_PREPARE],
    }


def _result(node: str, status: str = "success") -> dict[str, str]:
    classname, name = ci_test_shards._junit_identity(node)
    return {"file": node.partition("::")[0], "classname": classname, "name": name, "result": status}


def _routes() -> dict[str, Any]:
    current = _workflow(_CURRENT, 21)
    return {
        f"workflow/{_CURRENT}": current,
        f"pipeline/{_PIPELINE}/workflow": {"items": [current, _workflow(_FIRST, 20)]},
        f"workflow/{_FIRST}/job": {"items": [_job(100, "failed")]},
        f"workflow/{_CURRENT}/job": {"items": [_job(101, "success")]},
        f"project/{_PROJECT}/100/tests": {"items": [_result(_CATALOG[0]), _result(_CATALOG[1], "failure")]},
        f"project/{_PROJECT}/101/tests": {"items": [_result(_CATALOG[1])], "next_page_token": "+1"},
        f"project/{_PROJECT}/101/tests?page-token=%2B1": {"items": [_result(_CATALOG[2])]},
    }


@pytest.fixture
def evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    output = tmp_path / "test-results"
    output.mkdir()
    (tmp_path / "prepare-job").write_text(_PREPARE)
    (output / "collection.json").write_text(
        json.dumps({"schema_version": 1, "revision": _REVISION, "collection": _CATALOG})
    )
    routes = _routes()
    monkeypatch.setattr(ci_test_shards, "revision", lambda: _REVISION)
    monkeypatch.setattr(ci_rerun, "_get", lambda path, query="": routes[path + query])
    return routes


def test_failed_file_only_rerun_covers_exact_prepared_revision(
    tmp_path: Path, evidence: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    ci_rerun.verify(tmp_path, _CURRENT)
    log = capsys.readouterr().out
    assert f"Verified CircleCI test results from jobs [100, 101] using preparation {_PREPARE}." in log
    assert f"Test results cover the complete prepared revision {_REVISION}." in log


@pytest.mark.parametrize("complete", [True, False])
def test_reused_successful_job_requires_full_coverage(
    tmp_path: Path, evidence: dict[str, Any], capsys: pytest.CaptureFixture[str], complete: bool
) -> None:
    job = _job(100, "success")
    evidence[f"pipeline/{_PIPELINE}/workflow"]["items"] = [evidence[f"workflow/{_CURRENT}"]]
    evidence[f"workflow/{_CURRENT}/job"]["items"] = [job]
    cases = _CATALOG if complete else _CATALOG[:-1]
    evidence[f"project/{_PROJECT}/100/tests"] = {"items": [_result(case) for case in cases]}
    if not complete:
        with pytest.raises(ValueError, match="do not prove 1 prepared test files"):
            ci_rerun.verify(tmp_path, _CURRENT)
        return
    ci_rerun.verify(tmp_path, _CURRENT)
    assert f"Verified CircleCI test results from jobs [100] using preparation {_PREPARE}." in capsys.readouterr().out


@pytest.mark.parametrize("workflow", [_FIRST, _CURRENT])
def test_different_prepare_cannot_supply_results(tmp_path: Path, evidence: dict[str, Any], workflow: str) -> None:
    evidence[f"workflow/{workflow}/job"]["items"][0]["dependencies"] = [_OTHER]
    message = "attached preparation" if workflow == _CURRENT else "do not prove 1 prepared test files"
    with pytest.raises(ValueError, match=message):
        ci_rerun.verify(tmp_path, _CURRENT)


def test_different_pipeline_cannot_supply_results(tmp_path: Path, evidence: dict[str, Any]) -> None:
    evidence[f"pipeline/{_PIPELINE}/workflow"]["items"][1]["pipeline_id"] = _OTHER
    with pytest.raises(ValueError, match="do not prove 1 prepared test files"):
        ci_rerun.verify(tmp_path, _CURRENT)


def test_stale_catalog_is_rejected_before_reading_previous_attempts(
    tmp_path: Path, evidence: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence.clear()
    monkeypatch.setattr(ci_test_shards, "revision", lambda: "b" * 40)
    with pytest.raises(ValueError, match="stale authoritative collection"):
        ci_rerun.verify(tmp_path, _CURRENT)


def test_stale_shard_cannot_fall_back_to_older_results(tmp_path: Path, evidence: dict[str, Any]) -> None:
    evidence.clear()
    output = tmp_path / "test-results" / _CURRENT
    output.mkdir()
    stale = {"schema_version": 1, "revision": "b" * 40, "index": 0, "total": 2}
    (output / "shard-0.json").write_text(json.dumps(stale))
    with pytest.raises(ValueError, match="stale or invalid shard identity"):
        ci_rerun.verify(tmp_path, _CURRENT)


@pytest.mark.parametrize("status", ["failure", "error", "skipped"])
def test_new_nonpass_cannot_be_masked_by_earlier_pass(tmp_path: Path, evidence: dict[str, Any], status: str) -> None:
    evidence[f"project/{_PROJECT}/101/tests"]["items"].append(_result(_CATALOG[0], status))
    with pytest.raises(ValueError, match="do not prove 1 prepared test files"):
        ci_rerun.verify(tmp_path, _CURRENT)


def test_incomplete_latest_file_cannot_use_earlier_results(tmp_path: Path, evidence: dict[str, Any]) -> None:
    evidence[f"project/{_PROJECT}/100/tests"]["items"].append(_result(_CATALOG[2]))
    evidence[f"project/{_PROJECT}/101/tests?page-token=%2B1"]["items"].clear()
    with pytest.raises(ValueError, match="do not prove 1 prepared test files"):
        ci_rerun.verify(tmp_path, _CURRENT)


@pytest.mark.parametrize("case", [_CATALOG[1], "test_retry.py::foreign"])
def test_duplicate_or_foreign_test_is_rejected(tmp_path: Path, evidence: dict[str, Any], case: str) -> None:
    evidence[f"project/{_PROJECT}/101/tests"]["items"].append(_result(case))
    with pytest.raises(ValueError, match=r"duplicate|foreign"):
        ci_rerun.verify(tmp_path, _CURRENT)


def _run_attempt(workspace: Path, workflow: str, env: dict[str, str]) -> list[int]:
    env = {**env, "CIRCLE_WORKFLOW_ID": workflow}
    command = [sys.executable, "-m", "scripts.ci_dynamic", "run"]
    return [
        subprocess.run(command, cwd=workspace, env={**env, "CIRCLE_NODE_INDEX": index}, check=False).returncode
        for index in ("0", "1")
    ]


def _uploaded_rows(directory: Path) -> list[dict[str, str]]:
    return [
        {**case.attrib, "result": "success" if case.find("failure") is None else "failure"}
        for path in sorted(directory.glob("shard-*.xml"))
        for case in ci_test_shards.read_junit(path).iter("testcase")
    ]


def _only_failed_file(workspace: Path) -> None:
    (workspace / "circleci").write_text(
        "#!/bin/sh\nset -eu\n"
        'if [ "$CIRCLE_NODE_INDEX" = 1 ]; then\n'
        '    printf "%s\\n" test_fixture.py | python -m scripts.ci_dynamic batch results.xml\n'
        "fi\n"
    )


def test_real_rerun_covers_exact_git_revision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = _prepare(tmp_path)
    assert _run_attempt(tmp_path, _FIRST, {**env, "SDK_SHARD_FAIL": "1"}) == [0, 1]
    _only_failed_file(tmp_path)
    assert _run_attempt(tmp_path, _CURRENT, env) == [0, 0]
    routes = _routes()
    previous, latest = (_uploaded_rows(tmp_path / "test-results" / key) for key in (_FIRST, _CURRENT))
    routes[f"project/{_PROJECT}/100/tests"] = {"items": previous}
    routes[f"project/{_PROJECT}/101/tests"] = {"items": latest}
    assert {case["file"] for case in latest} == {"test_fixture.py"}
    (tmp_path / "prepare-job").write_text(_PREPARE)
    monkeypatch.setattr(ci_rerun, "_get", lambda path, query="": routes[path + query])
    monkeypatch.chdir(tmp_path)
    ci_rerun.verify(tmp_path, _CURRENT)


def test_complete_native_receipts_need_no_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = _prepare(tmp_path)
    assert _run_attempt(tmp_path, _CURRENT, env) == [0, 0]
    monkeypatch.chdir(tmp_path)
    ci_rerun.verify(tmp_path, _CURRENT)
