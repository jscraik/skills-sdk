"""Compare the package CLI with the pre-codestyle source using the same locked interpreter."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import pytest

from scripts.validation_scope import git_environment

ROOT = Path(__file__).resolve().parents[1]
BASE = "acfdca1005cf3f54ec2b18b255e765271bc9ac66"
FIXTURE = "tests/fixtures/synthetic-skill"
UTC_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)")


@pytest.fixture(scope="module")
def baseline(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("cli-baseline")
    archive = root / "source.tar"
    subprocess.run(
        ["git", "archive", "-o", str(archive), BASE, "src", FIXTURE],
        cwd=ROOT,
        env=git_environment(),
        check=True,
    )
    with tarfile.open(archive) as source:
        source.extractall(root, filter="data")
    assert _snapshot(root / FIXTURE) == _snapshot(ROOT / FIXTURE)
    return root


def _snapshot(root: Path) -> dict[str, bytes | None]:
    return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


def _invoke(source: Path, command: str, package: Path, revision: str) -> subprocess.CompletedProcess[bytes]:
    args = [command, str(package), "--source-revision", revision, "--json", "--robot"]
    env = {**os.environ, "PYTHONPATH": str(source / "src")}
    return subprocess.run(
        [sys.executable, "-B", "-m", "skills_sdk.cli.main", *args],
        cwd=package.parent,
        env=env,
        capture_output=True,
        check=False,
        timeout=30,
    )


class _Number(NamedTuple):
    spelling: str


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    assert len(fields) == len(pairs), "duplicate JSON key"
    return fields


def _invalid_constant(value: str) -> None:
    raise ValueError(f"invalid JSON number {value}")


def _timestamp(value: object) -> datetime:
    assert isinstance(value, str) and UTC_TIME.fullmatch(value)
    return datetime.fromisoformat(value)


def _stable(output: bytes) -> dict[str, object]:
    fields = json.loads(
        output, parse_int=_Number, parse_float=_Number, parse_constant=_invalid_constant, object_pairs_hook=_unique
    )
    assert isinstance(fields, dict) and "started_at" in fields and "finished_at" in fields
    assert _timestamp(fields.pop("started_at")) <= _timestamp(fields.pop("finished_at"))
    assert fields
    return fields


@pytest.mark.parametrize("command", ["validate", "build"])
@pytest.mark.parametrize("case", ["missing", "invalid", "valid"])
def test_package_reference(baseline: Path, tmp_path: Path, command: str, case: str) -> None:
    package = tmp_path / "synthetic-skill"
    if case != "missing":
        shutil.copytree(baseline / FIXTURE, package)
    revision = "BAD" if case == "invalid" else "1" * 40
    before = _snapshot(tmp_path)
    expected = _invoke(baseline, command, package, revision)
    assert _snapshot(tmp_path) == before
    actual = _invoke(ROOT, command, package, revision)
    assert _snapshot(tmp_path) == before
    assert actual.returncode == expected.returncode == (0 if case == "valid" else 2)
    assert actual.stderr == expected.stderr
    _compare(command, expected.stdout, actual.stdout)


def _compare(command: str, expected: bytes, actual: bytes) -> None:
    if command == "build":
        assert _stable(actual) == _stable(expected)
    else:
        assert actual == expected


def _receipt(body: str) -> bytes:
    times = '"started_at":"2026-01-01T00:00:00Z","finished_at":"2026-01-01T00:00:01.123456+00:00"'
    return ("{" + times + "," + body + "}").encode()


@pytest.mark.parametrize("change", ['"value":[1.0,2]', '"value":[2,1]', '"value":[true,2]', '"value":["1",2]'])
def test_reference_preserves_number_types_spelling_and_order(change: str) -> None:
    with pytest.raises(AssertionError):
        _compare("build", _receipt('"value":[1,2]'), _receipt(change))


@pytest.mark.parametrize("suffix", ["", "-01:00", ".1234567Z", "Zextra"])
def test_reference_requires_utc_and_microsecond_precision(suffix: str) -> None:
    with pytest.raises(AssertionError):
        _timestamp("2026-01-01T00:00:00" + suffix)


def test_reference_limits_timing_exception_to_ordered_top_level_pair() -> None:
    original = _receipt('"nested":{"started_at":"fixed"}')
    changed = original.replace(b"00:00:00Z", b"00:00:01Z")
    assert _stable(original) == _stable(changed)
    assert _stable(original) != _stable(original.replace(b"fixed", b"changed"))
    with pytest.raises(AssertionError):
        _stable(original.replace(b"00:00:00Z", b"00:00:02Z"))
