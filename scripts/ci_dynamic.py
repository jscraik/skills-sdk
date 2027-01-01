"""Run CircleCI file batches and emit one verified native receipt per node."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import UUID

from scripts import ci_test_shards as shards


def _catalog() -> Path:
    return Path(os.environ["SDK_CI_CATALOG"])


def _discover() -> None:
    paths = shards._paths(shards.read_catalog(_catalog(), shards.revision()))
    if any(path.split() != [path] for path in paths):
        raise ValueError("expected whitespace-free file names")
    print(*sorted(paths), sep="\n")


def _batch(junit: Path, raw: str) -> None:
    ids = shards.read_catalog(_catalog(), shards.revision())
    if not raw.strip():
        junit.parent.mkdir(parents=True, exist_ok=True)
        junit.write_text("<testsuites/>")
        return
    paths = shards.batch_paths(raw, shards._paths(ids))
    expected = shards._receipt_selection(ids, 0, sorted(paths))
    directory = Path(tempfile.mkdtemp(dir=os.environ["SDK_BATCH_DIR"]))
    arguments = directory / "files.txt"
    arguments.write_text("\n".join(sorted(paths)) + "\n")
    _execute(arguments, junit, expected)


def _execute(arguments: Path, junit: Path, expected: list[str]) -> None:
    report = arguments.with_name("report.xml")
    status = shards._run_pytest(arguments, report)
    junit.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(shards.read_junit(report)).write(junit, encoding="utf-8")
    if status:
        raise ValueError("pytest batch failed")
    shards.check_results(report, expected)


def _merge(directory: Path, output: Path, paths: set[str]) -> set[str]:
    combined = ET.Element("testsuites")
    tokens = []
    for batch in sorted(directory.iterdir()):
        tokens.extend((batch / "files.txt").read_text().splitlines())
        combined.extend(shards.read_junit(batch / "report.xml").findall("testsuite"))
    assigned = shards.batch_paths("\n".join(tokens), paths) if tokens else set()
    ET.ElementTree(combined).write(output, encoding="utf-8")
    return assigned


def _finish(directory: Path, index: int, ids: list[str], files: shards._ShardFiles) -> None:
    paths = shards._paths(ids)
    assigned = _merge(directory, files.junit, paths)
    first = sorted(assigned if index == 0 else paths - assigned)
    selected = shards._receipt_selection(ids, index, first)
    shards.check_results(files.junit, selected, idle_node=not selected)
    shards._write_receipt(files.receipt, index, first, ids, selected)


def _run_queue(index: int, ids: list[str], files: shards._ShardFiles) -> None:
    with tempfile.TemporaryDirectory() as directory:
        env = {**os.environ, "SDK_BATCH_DIR": directory}
        try:
            subprocess.run(["circleci", "testsuite", "run", "sdk"], env=env, check=True)
            _finish(Path(directory), index, ids, files)
        finally:
            if not files.receipt.exists():
                _preserve_reports(Path(directory), files.junit)


def _preserve_reports(directory: Path, output: Path) -> None:
    combined = ET.Element("testsuites")
    for path in sorted(directory.glob("*/report.xml")):
        try:
            combined.extend(shards.read_junit(path).findall("testsuite"))
        except (ET.ParseError, ValueError, OSError):
            print("Skipping invalid diagnostic report", file=sys.stderr)
    ET.ElementTree(combined).write(output, encoding="utf-8")


def _result_directory() -> Path:
    root = Path("test-results")
    workflow = os.environ.get("CIRCLE_WORKFLOW_ID")
    return root / str(UUID(workflow)) if workflow else root


def _run() -> None:
    index = int(os.environ["CIRCLE_NODE_INDEX"])
    if index not in (0, 1) or os.environ["CIRCLE_NODE_TOTAL"] != "2":
        raise ValueError("expected two nodes")
    files = shards._ShardFiles(_result_directory(), index)
    files.receipt.unlink(missing_ok=True)
    files.junit.parent.mkdir(parents=True, exist_ok=True)
    ids = shards._verified_collection(_catalog())
    _run_queue(index, ids, files)


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["discover"]:
            _discover()
        case ["batch", output]:
            _batch(Path(output), sys.stdin.read())
        case ["run"]:
            _run()
        case _:
            raise SystemExit("expected discover, batch or run")
