"""Run CircleCI file batches and emit one verified native receipt per node."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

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
    paths = shards._parse_selection(raw, shards._paths(ids))
    expected = shards.select(ids, 0, 2, sorted(paths))
    directory = Path(tempfile.mkdtemp(dir=os.environ["SDK_BATCH_DIR"]))
    arguments = directory / "files.txt"
    arguments.write_text("\n".join(sorted(paths)) + "\n")
    junit.parent.mkdir(parents=True, exist_ok=True)
    if shards._run_pytest(arguments, junit):
        raise ValueError("pytest batch failed")
    shards.check_results(junit, expected)
    (directory / "report.xml").write_bytes(junit.read_bytes())


def _merge(directory: Path, output: Path, paths: set[str]) -> set[str]:
    combined = ET.Element("testsuites")
    tokens = []
    for batch in sorted(directory.iterdir()):
        tokens.extend((batch / "files.txt").read_text().splitlines())
        combined.extend(ET.parse(batch / "report.xml").getroot().findall("testsuite"))
    assigned = shards._parse_selection("\n".join(tokens), paths)
    ET.ElementTree(combined).write(output, encoding="utf-8")
    return assigned


def _finish(directory: Path, index: int, ids: list[str], files: shards._ShardFiles) -> None:
    paths = shards._paths(ids)
    assigned = _merge(directory, files.junit, paths)
    first = sorted(assigned if index == 0 else paths - assigned)
    selected = shards.select(ids, index, 2, first)
    shards.check_results(files.junit, selected)
    shards._write_receipt(files.receipt, index, first, ids, selected)


def _run() -> None:
    index = int(os.environ["CIRCLE_NODE_INDEX"])
    if index not in (0, 1) or os.environ["CIRCLE_NODE_TOTAL"] != "2":
        raise ValueError("expected two nodes")
    files = shards._ShardFiles(Path("test-results"), index)
    files.receipt.unlink(missing_ok=True)
    files.junit.parent.mkdir(parents=True, exist_ok=True)
    ids = shards._verified_collection(_catalog())
    with tempfile.TemporaryDirectory() as directory:
        env = {**os.environ, "SDK_BATCH_DIR": directory}
        subprocess.run(["circleci", "testsuite", "run", "sdk"], env=env, check=True)
        _finish(Path(directory), index, ids, files)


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
