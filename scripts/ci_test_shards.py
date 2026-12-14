"""Partition the full pytest collection and verify every native CI shard."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from _pytest.junitxml import bin_xml_escape, mangle_test_address

_PLATFORM_SKIPS = {
    "tests/test_entrypoint_maintenance.py::test_non_regular_lock_is_rejected_without_blocking": {
        "FIFO creation is unavailable",
    },
    "tests/test_plugin_quality_handoff_bounds.py::test_warmed_workers_recover_after_process_fork": {
        "POSIX fork boundary",
    },
    "tests/test_pr_sweep_snapshot_boundaries.py::test_snapshot_blocks_symlinked_object_alternates_before_open": {
        "FIFO support is unavailable on this host",
    },
    "tests/test_pr_sweep_snapshot_boundaries.py::test_snapshot_matches_source_status_for_untracked_fifo": {
        "FIFO support is unavailable on this host",
    },
    "tests/test_pr_sweep_worktree_snapshot.py::test_snapshot_rejects_file_replaced_by_fifo_before_open": {
        "nonblocking FIFO inspection is unavailable on this host",
    },
    "tests/test_process_observation.py::test_native_linux_zombie_is_dead_even_while_pid_probe_succeeds": {
        "requires native Linux procfs zombie observation",
    },
    "tests/test_skill_package_capture.py::test_fifo_is_rejected_without_blocking": {
        "FIFO creation is unavailable on this platform",
    },
    "tests/test_skill_package_capture.py::test_undecodable_filename_is_a_typed_blocker": {
        "surrogateescape filename proof requires POSIX",
        "filesystem rejects undecodable byte names",
    },
}


class Collection:
    """Capture the actual pinned pytest collection without running tests."""

    def __init__(self) -> None:
        self.identities: list[str] = []

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        """Retain exact parameterized node IDs from pytest."""
        self.identities = [item.nodeid for item in session.items]


def select(identities: list[str], index: int, total: int) -> list[str]:
    """Reject invalid partitions and preserve each collected test exactly once."""
    if total != 2 or index not in range(total):
        raise ValueError("SDK full CI requires two test shards, indexed 0 and 1")
    _validate_identities(identities, total)
    groups = _group_files(identities)
    if len(groups) == 1:
        return sorted(identities)[index::total]
    shards: list[list[str]] = [[], []]
    for group in sorted(groups.values(), key=len, reverse=True):
        min(shards, key=len).extend(group)
    return sorted(shards[index])


def _group_files(identities: list[str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for identity in sorted(identities):
        groups.setdefault(identity.partition("::")[0], []).append(identity)
    return groups


def _validate_identities(identities: list[str], total: int) -> None:
    if len(identities) < total or len(set(identities)) != len(identities):
        raise ValueError("full collection is empty, too small or duplicated")
    if not all(map(_valid_identity, identities)):
        raise ValueError("test identity cannot be represented in a pytest argument file")


def _valid_identity(identity: str) -> bool:
    return bool(identity) and "\n" not in identity and "\r" not in identity


def check_results(path: Path, expected: list[str]) -> None:
    """Require complete results with only the documented platform skips."""
    root = ET.parse(path).getroot()
    cases = list(root.iter("testcase"))
    actual = Counter(map(_case_identity, cases))
    wanted = Counter(map(_junit_identity, expected))
    if actual != wanted or root.findall(".//failure") or root.findall(".//error"):
        raise ValueError("shard JUnit does not prove the complete successful selection")
    _check_skips(cases)


def _case_identity(case: ET.Element) -> tuple[str, str]:
    return case.get("classname", ""), case.get("name", "")


def _check_skips(cases: list[ET.Element]) -> None:
    platform_skips = {_junit_identity(node_id): reasons for node_id, reasons in _PLATFORM_SKIPS.items()}
    for case in cases:
        skipped = case.findall("skipped")
        identity = _case_identity(case)
        if skipped and not _allows_skip(skipped, platform_skips.get(identity, set())):
            raise ValueError(f"unexpected skip in shard JUnit: {identity[0]}::{identity[1]}")


def _allows_skip(skipped: list[ET.Element], reasons: set[str]) -> bool:
    if len(skipped) != 1:
        return False
    outcome = skipped[0]
    return outcome.get("type") == "pytest.skip" and outcome.get("message") in reasons


def _junit_identity(identity: str) -> tuple[str, str]:
    names = mangle_test_address(identity)
    return ".".join(names[:-1]), bin_xml_escape(names[-1])


def revision() -> str:
    """Read the prepared checkout identity shared by every job."""
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def collect() -> list[str]:
    """Collect the complete pinned suite, failing on collection errors."""
    collection = Collection()
    captured = io.StringIO()
    with redirect_stdout(captured):
        status = pytest.main(["--collect-only", "-q"], plugins=[collection])
    if status != 0:
        print(captured.getvalue(), file=sys.stderr)
        raise ValueError("full pytest collection failed")
    select(collection.identities, 0, 2)
    return sorted(collection.identities)


def read_catalog(path: Path, expected_revision: str) -> list[str]:
    """Require the authoritative collection from the preparation job."""
    catalog = json.loads(path.read_text())
    if catalog["schema_version"] != 1 or catalog["revision"] != expected_revision:
        raise ValueError("stale authoritative collection")
    select(catalog["collection"], 0, 2)
    return catalog["collection"]


def run_shard(index: int, total: int, output: Path, catalog: Path) -> int:
    """Run a verified complete collection's slice with four isolated workers."""
    identities = collect()
    if identities != read_catalog(catalog, revision()):
        raise ValueError("local collection differs from prepared collection")
    selected = select(identities, index, total)
    files = _ShardFiles(output, index)
    _prepare_run(files, _pytest_targets(identities, selected))
    returncode = _run_pytest(files.arguments, files.junit)
    if returncode:
        return returncode
    check_results(files.junit, selected)
    _write_receipt(files.receipt, index, total, identities, selected)
    return 0


@dataclass(frozen=True)
class _ShardFiles:
    output: Path
    index: int

    @property
    def receipt(self) -> Path:
        return self.output / f"shard-{self.index}.json"

    @property
    def arguments(self) -> Path:
        return self.output / f"shard-{self.index}.txt"

    @property
    def junit(self) -> Path:
        return self.output / f"shard-{self.index}.xml"


def _pytest_targets(identities: list[str], selected: list[str]) -> list[str]:
    """Shorten worker arguments only when they describe complete files."""
    paths = {identity.partition("::")[0] for identity in selected}
    covered = [identity for identity in identities if identity.partition("::")[0] in paths]
    return sorted(paths) if covered == selected else selected


def _prepare_run(files: _ShardFiles, selected: list[str]) -> None:
    files.output.mkdir(parents=True, exist_ok=True)
    files.receipt.unlink(missing_ok=True)
    files.arguments.write_text("\n".join(selected) + "\n")
    files.junit.unlink(missing_ok=True)


def _run_pytest(arguments: Path, junit: Path) -> int:
    options = _pytest_shard_options(arguments, junit)
    return subprocess.run([sys.executable, "-m", "pytest", *options], check=False).returncode


def _pytest_shard_options(arguments: Path, junit: Path) -> list[str]:
    return [
        f"@{arguments}",
        "-n",
        "4",
        "--dist",
        "load",
        "--durations=25",
        "--durations-min=0.1",
        f"--junitxml={junit}",
        "-o",
        "junit_family=xunit1",
    ]


def _write_receipt(path: Path, index: int, total: int, collection: list[str], selected: list[str]) -> None:
    receipt = {
        "schema_version": 1,
        "revision": revision(),
        "index": index,
        "total": total,
        "collection": collection,
        "selected": selected,
    }
    path.write_text(json.dumps(receipt, sort_keys=True) + "\n")


def verify(output: Path, expected_revision: str) -> None:
    """Require both current-source shards and the exact complete collection."""
    receipts = [json.loads((output / f"shard-{index}.json").read_text()) for index in range(2)]
    catalog = read_catalog(output / "collection.json", expected_revision)
    for index, receipt in enumerate(receipts):
        _check_receipt(receipt, expected_revision, index, catalog)
        check_results(_ShardFiles(output, index).junit, select(catalog, index, 2))


def _check_receipt(receipt: dict[str, Any], revision_id: str, index: int, catalog: list[str]) -> None:
    actual = tuple(receipt[field] for field in ("schema_version", "revision", "index", "total"))
    if actual != (1, revision_id, index, 2):
        raise ValueError("stale or invalid shard identity")
    if receipt["collection"] != catalog:
        raise ValueError("shards collected different test suites")
    if receipt["selected"] != select(catalog, index, 2):
        raise ValueError("missing, duplicated or foreign test selection")


def main() -> int:
    """Expose bounded native-shard execution and the required success join."""
    args = _parse_arguments()
    if args.mode == "collect":
        _write_catalog(args.output)
        return 0
    if args.mode == "run":
        return run_shard(args.index, args.total, args.output, args.catalog)
    verify(args.output, revision())
    print("Both test shards cover the complete prepared revision.")
    return 0


def _parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["collect", "run", "verify"])
    parser.add_argument("--catalog", type=Path, default=Path("test-results/collection.json"))
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--total", type=int, default=2)
    parser.add_argument("--output", type=Path, default=Path("test-results"))
    return parser.parse_args()


def _write_catalog(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    catalog = {"schema_version": 1, "revision": revision(), "collection": collect()}
    (output / "collection.json").write_text(json.dumps(catalog) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
