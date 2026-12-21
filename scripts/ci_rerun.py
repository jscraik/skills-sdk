"""Verify native CI shards or reconcile CircleCI results from the same preparation."""

from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import UUID

from scripts import ci_test_shards as shards

_API = "https://circleci.com/api/v2"
_PROJECT = re.compile(r"circleci/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+")


def _get(path: str, query: str = "") -> dict[str, Any]:
    url = f"{_API}/{path}{query}"
    with urlopen(url, timeout=20) as response:
        if response.geturl() != url:
            raise ValueError("CircleCI evidence endpoint redirected")
        payload: dict[str, Any] = json.load(response)
    return payload


def _items(path: str) -> Iterator[dict[str, Any]]:
    query, seen = "", set()
    for _ in range(100):
        payload = _get(path, query)
        yield from payload["items"]
        token = payload.get("next_page_token")
        if not token:
            return
        if token in seen:
            break
        seen.add(token)
        query = "?" + urlencode({"page-token": token})
    raise ValueError("CircleCI pagination did not terminate")


def _tests_job(workflow: str, project: str, prepare: str) -> dict[str, Any] | None:
    matches = [job for job in _items(f"workflow/{UUID(workflow)}/job") if job["name"] == "tests"]
    if not matches:
        return None
    (job,) = matches
    return job if _shares_preparation(job, project, prepare) else None


def _shares_preparation(job: dict[str, Any], project: str, prepare: str) -> bool:
    number = job["job_number"]
    return type(number) is int and number > 0 and job["project_slug"] == project and prepare in job["dependencies"]


def _earlier_workflows(current: dict[str, Any]) -> Iterator[str]:
    pipeline = str(UUID(current["pipeline_id"]))
    for attempt in _items(f"pipeline/{pipeline}/workflow"):
        stopped_at = attempt.get("stopped_at")
        if stopped_at and stopped_at <= current["created_at"] and _same_workflow(attempt, current):
            yield attempt["id"]


def _same_workflow(attempt: dict[str, Any], current: dict[str, Any]) -> bool:
    return all(attempt[key] == current[key] for key in ("pipeline_id", "project_slug", "name"))


def _historical_jobs(current: dict[str, Any], prepare: str, number: int) -> list[int]:
    eligible = set()
    for workflow in _earlier_workflows(current):
        job = _tests_job(workflow, current["project_slug"], prepare)
        if job is None or job["job_number"] > number:
            continue
        if job["status"] not in {"failed", "success"}:
            raise ValueError("earlier tests job has no completed result")
        eligible.add(job["job_number"])
    return sorted(eligible)


def _expected(catalog: list[str]) -> dict[str, set[tuple[str, str]]]:
    expected: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for identity in catalog:
        cases = expected[identity.partition("::")[0]]
        case = shards._junit_identity(identity)
        if case in cases:
            raise ValueError("prepared tests have ambiguous JUnit identities")
        cases.add(case)
    return expected


def _group_results(rows: Iterator[dict[str, Any]]) -> dict[str, dict[tuple[str, str], str]]:
    results: dict[str, dict[tuple[str, str], str]] = defaultdict(dict)
    for row in rows:
        cases = results[row["file"]]
        case = (row["classname"], row["name"])
        if case in cases:
            raise ValueError("duplicate CircleCI testcase in one attempt")
        cases[case] = row["result"]
    return results


def _successful_files(expected: dict[str, set[tuple[str, str]]], rows: Iterator[dict[str, Any]]) -> dict[str, bool]:
    return {file: _file_passes(expected.get(file, set()), cases) for file, cases in _group_results(rows).items()}


def _file_passes(expected: set[tuple[str, str]], cases: dict[tuple[str, str], str]) -> bool:
    if cases.keys() - expected:
        raise ValueError("foreign testcase in CircleCI results")
    return cases.keys() == expected and all(status == "success" for status in cases.values())


def _verify_results(project: str, jobs: list[int], catalog: list[str]) -> None:
    expected = _expected(catalog)
    covered: dict[str, bool] = {}
    for number in jobs:
        rows = _items(f"project/{project}/{number}/tests")
        latest = _successful_files(expected, rows)
        if not latest:
            raise ValueError(f"CircleCI test results missing for job {number}")
        covered.update(latest)
    missing = sum(not covered.get(file) for file in expected)
    if missing:
        raise ValueError(f"combined CircleCI results do not prove {missing} prepared test files")


def _validation_project(current: dict[str, Any], workflow: str) -> str:
    project = current["project_slug"]
    if current["id"] != workflow or current["name"] != "validation" or not _PROJECT.fullmatch(project):
        raise ValueError("unexpected CircleCI validation workflow")
    return str(project)


def _verify_rerun(workflow: str, prepare: str, catalog: list[str]) -> None:
    current = _get(f"workflow/{workflow}")
    project = _validation_project(current, workflow)
    job = _tests_job(workflow, project, prepare)
    if job is None or job["status"] != "success":
        raise ValueError("current tests job lacks successful evidence from the attached preparation")
    number = job["job_number"]
    previous = _historical_jobs(current, prepare, number)
    if not previous:
        raise ValueError("no earlier test attempt used the attached preparation")
    jobs = sorted({*previous, number})
    _verify_results(project, jobs, catalog)
    print(f"Verified CircleCI test results from jobs {jobs} using preparation {prepare}.")


def verify(workspace: Path, workflow: str) -> None:
    """Require exact coverage against the attached revision's full collection."""
    workflow = str(UUID(workflow))
    revision = shards.revision()
    catalog_path = workspace / "test-results" / "collection.json"
    output = catalog_path.parent / workflow
    try:
        shards.verify(output, revision, catalog_path)
    except shards.IncompleteShardCoverage:
        catalog = shards.read_catalog(catalog_path, revision)
        _check_available_shards(output, revision, catalog)
        prepare = str(UUID((workspace / "prepare-job").read_text().strip()))
        _verify_rerun(workflow, prepare, catalog)
    print(f"Test results cover the complete prepared revision {revision}.")


def _check_available_shards(output: Path, revision: str, catalog: list[str]) -> None:
    for index in range(2):
        if shards._ShardFiles(output, index).receipt.is_file():
            shards._verify_shard(output, revision, index, catalog, shards._read_receipt(output, index))


if __name__ == "__main__":
    verify(Path(sys.argv[1]), os.environ["CIRCLE_WORKFLOW_ID"])
