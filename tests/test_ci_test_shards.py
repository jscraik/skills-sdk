"""Guard native shard completeness, source binding and failure propagation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

from scripts.ci_test_shards import _parse_selection, _pytest_targets, _timing_plan, check_results, select, verify
from scripts.circleci_standards import command_contract_findings, validation_scheduled

ROOT = Path(__file__).resolve().parents[1]


_FIXTURE_TEST = (
    "import os\nimport pytest\n"
    "@pytest.mark.parametrize('number', range(8))\n"
    "def test_value(number):\n"
    "    if number == 7 and os.environ.get('SDK_SHARD_SKIP') == '1':\n"
    "        pytest.skip('unexpected fixture skip')\n"
    "    assert not (number == 7 and os.environ.get('SDK_SHARD_FAIL') == '1')\n"
)
_FIXTURE_GIT_COMMANDS = (
    ("init",),
    ("add", "."),
    (
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        "fixture",
    ),
)


def _fixture_environment() -> dict[str, str]:
    excluded = {"CIRCLE_WORKFLOW_ID", "PYTEST_ADDOPTS", "BASH_ENV"}
    return {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("GIT_") and name not in excluded
    }


def _initialize_fixture(root: Path, environment: dict[str, str]) -> None:
    (root / "test_fixture.py").write_text(_FIXTURE_TEST)
    for arguments in _FIXTURE_GIT_COMMANDS:
        subprocess.run(["git", *arguments], cwd=root, env=environment, capture_output=True, check=True)


def _run_shard_command(
    root: Path, environment: dict[str, str], *arguments: str, check: bool = False
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(ROOT / "scripts/ci_test_shards.py"), *arguments]
    return subprocess.run(command, cwd=root, env=environment, capture_output=True, text=True, check=check)


def test_real_pytest_shards_fail_closed_then_cover_the_full_fixture(tmp_path: Path) -> None:
    """Run the actual adapter, pytest workers, JUnit and success join together."""
    environment = _fixture_environment()
    _initialize_fixture(tmp_path, environment)
    _run_shard_command(tmp_path, environment, "collect", check=True)
    failed = _run_shard_command(tmp_path, {**environment, "SDK_SHARD_FAIL": "1"}, "run", "--index", "1")
    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert not (tmp_path / "test-results/shard-1.json").exists()
    _assert_skipped_shard_rejected(tmp_path, environment)
    for index in range(2):
        passed = _run_shard_command(tmp_path, environment, "run", "--index", str(index))
        assert passed.returncode == 0, passed.stdout + passed.stderr
    joined = _run_shard_command(tmp_path, environment, "verify")
    assert joined.returncode == 0, joined.stdout + joined.stderr


def _assert_skipped_shard_rejected(root: Path, environment: dict[str, str]) -> None:
    skipped = _run_shard_command(root, {**environment, "SDK_SHARD_SKIP": "1"}, "run", "--index", "1")
    assert skipped.returncode == 1, skipped.stdout + skipped.stderr
    assert "unexpected skip" in skipped.stderr
    assert not (root / "test-results/shard-1.json").exists()


def _evidence(root: Path) -> None:
    """Create bounded synthetic successful receipts for verifier negative controls."""
    identities = [f"tests/test_fixture.py::test_case[{index}]" for index in range(7)]
    catalog = {"schema_version": 1, "revision": "candidate", "collection": identities}
    (root / "collection.json").write_text(json.dumps(catalog))
    for index in range(2):
        selected = select(identities, index, 2)
        receipt = {**catalog, "index": index, "total": 2, "selected": selected}
        (root / f"shard-{index}.json").write_text(json.dumps(receipt))
        _write_shard_results(root / f"shard-{index}.xml", selected)


def _write_shard_results(path: Path, selected: list[str]) -> None:
    xml = ET.Element("testsuites")
    for identity in selected:
        ET.SubElement(xml, "testcase", classname="tests.test_fixture", name=identity.split("::")[1])
    ET.ElementTree(xml).write(path)


def _damage_shard(root: Path, damage: str) -> None:
    receipt_path = root / "shard-1.json"
    receipt = json.loads(receipt_path.read_text())
    if damage == "missing":
        receipt_path.unlink()
    elif damage in {"failed", "short", "skipped"}:
        _damage_shard_results(root / "shard-1.xml", damage)
    else:
        _damage_shard_receipt(receipt, damage)
        receipt_path.write_text(json.dumps(receipt))


def _damage_shard_results(path: Path, damage: str) -> None:
    tree = ET.parse(path)
    case = tree.getroot()[0]
    if damage == "failed":
        ET.SubElement(case, "failure")
    elif damage == "skipped":
        ET.SubElement(case, "skipped", type="pytest.skip", message="unexpected condition")
    else:
        tree.getroot().remove(case)
    tree.write(path)


def _damage_shard_receipt(receipt: dict, damage: str) -> None:
    if damage == "stale":
        receipt["revision"] = "old"
    elif damage == "duplicate":
        receipt["selected"][1] = receipt["selected"][0]
    elif damage == "foreign":
        receipt["selected"][0] = "tests/test_elsewhere.py::test_wrong"
    else:
        receipt["collection"].append("tests/test_fixture.py::test_new")


@pytest.mark.parametrize(
    "damage", ["missing", "stale", "duplicate", "foreign", "collection", "failed", "short", "skipped"]
)
def test_incomplete_or_failed_shards_cannot_turn_green(tmp_path: Path, damage: str) -> None:
    """Require exact selection, matching source and successful complete results."""
    _evidence(tmp_path)
    verify(tmp_path, "candidate")
    _damage_shard(tmp_path, damage)
    with pytest.raises((ValueError, FileNotFoundError)):
        verify(tmp_path, "candidate")
    _evidence(tmp_path)
    verify(tmp_path, "candidate")


def test_partition_is_complete_balanced_and_rejects_ambiguous_inputs() -> None:
    """Exercise parameter IDs, empty and duplicate collections, and bad topology."""
    identities = [f"tests/test_fixture.py::test_case[{index}::parameter]" for index in range(9)]
    parts = [select(identities, index, 2) for index in range(2)]
    assert sorted(parts[0] + parts[1]) == sorted(identities)
    assert not set(parts[0]) & set(parts[1])
    for values, index, total in [
        ([], 0, 2),
        (identities * 2, 0, 2),
        (identities, 2, 2),
        (identities, 0, 1),
        (["one\ntwo", "three"], 0, 2),
    ]:
        with pytest.raises(ValueError):
            select(values, index, total)


def test_workers_collect_whole_files_without_expanding_partial_selections() -> None:
    """Follow historical file assignments and keep every parameter in its assigned file."""
    ids = [f"test_{name}.py::test_x[{i}]" for name, size in zip("abcd", (4, 3, 2, 1), strict=True) for i in range(size)]
    first = ["test_a.py", "test_b.py"]
    parts = [select(ids, index, 2, first) for index in range(2)]
    assert sorted(parts[0] + parts[1]) == ids
    assert [len(part) for part in parts] == [7, 3]
    assert select(ids[::-1], 0, 2, first) == parts[0]
    assert _pytest_targets(ids, parts[0]) == first
    assert _pytest_targets(ids, parts[1]) == ["test_c.py", "test_d.py"]
    assert _pytest_targets(ids, ids[:2]) == ids[:2]


def test_collection_errors_in_junit_are_not_success(tmp_path: Path) -> None:
    """Reject setup or collection errors even with a matching test count."""
    path = tmp_path / "result.xml"
    document = (
        '<testsuites><testsuite><testcase classname="test_fixture" name="test_value">'
        "{}</testcase></testsuite></testsuites>"
    )
    path.write_text(document.format(""))
    check_results(path, ["test_fixture.py::test_value"])
    path.write_text(document.format("<error/>"))
    with pytest.raises(ValueError):
        check_results(path, ["test_fixture.py::test_value"])


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("pytest.skip", "requires native Linux procfs zombie observation"),
        ("pytest.skip", "unexpected environment failure"),
        ("pytest.xfail", "requires native Linux procfs zombie observation"),
    ],
)
def test_all_skips_block_validation(tmp_path: Path, kind: str, reason: str) -> None:
    path = tmp_path / "result.xml"
    name = "test_native_linux_zombie_is_dead_even_while_pid_probe_succeeds"
    case = ET.Element("testcase", classname="tests.test_process_observation", name=name)
    ET.SubElement(case, "skipped", type=kind, message=reason)
    ET.ElementTree(case).write(path)
    identities = [f"tests/test_process_observation.py::{name}"]
    with pytest.raises(ValueError, match="unexpected skip"):
        check_results(path, identities)


def test_empty_report_cannot_prove_coverage(tmp_path: Path) -> None:
    path = tmp_path / "result.xml"
    path.write_text("<testsuite/>")
    with pytest.raises(ValueError, match="empty test report"):
        check_results(path, [])
    with pytest.raises(ValueError, match="complete successful selection"):
        check_results(path, ["test_fixture.py::test_value"], idle_node=True)


def test_equal_count_wrong_junit_and_shared_omissions_fail(tmp_path: Path) -> None:
    """Reject the independent review's equal-count substitution and common omission controls."""
    _evidence(tmp_path)
    xml = tmp_path / "shard-1.xml"
    tree = ET.parse(xml)
    tree.getroot()[0].set("name", "foreign_test")
    tree.write(xml)
    with pytest.raises(ValueError):
        verify(tmp_path, "candidate")
    _evidence(tmp_path)
    _shorten_shared_collection(tmp_path)
    with pytest.raises(ValueError):
        verify(tmp_path, "candidate")


def _shorten_shared_collection(root: Path) -> None:
    for index in range(2):
        path = root / f"shard-{index}.json"
        receipt = json.loads(path.read_text())
        receipt["collection"] = receipt["collection"][:-1]
        receipt["selected"] = select(receipt["collection"], index, 2)
        path.write_text(json.dumps(receipt))


def test_required_join_cannot_omit_a_shard_or_installed_proof() -> None:
    """Keep the canonical check downstream of every full-validation lane."""
    config = yaml.safe_load((ROOT / ".circleci/config.yml").read_text())
    assert validation_scheduled(config)
    assert not command_contract_findings(config)
    config["workflows"]["validation"]["jobs"][-1]["validate"]["requires"].remove("installed")
    assert not validation_scheduled(config)
    config = yaml.safe_load((ROOT / ".circleci/config.yml").read_text())
    config["jobs"]["tests"]["parallelism"] = 1
    assert command_contract_findings(config)


def _timing_fixture(root: Path) -> dict[str, str]:
    environment = _fixture_environment()
    (root / "test_extra.py").write_text("def test_extra(): pass\n")
    (root / "test_other.py").write_text("def test_other(): pass\n")
    _initialize_fixture(root, environment)
    _run_shard_command(root, environment, "collect", check=True)
    cli = root / "circleci"
    cli.write_text(
        '#!/bin/sh\nset -eu\n[ "$1 $2 $3 $4 $6" = "tests run --split-by=timings --timings-type=file --total=2" ]\n'
        '[ "$(cat)" = "$(printf "test_extra.py\\ntest_fixture.py\\ntest_other.py")" ]\n'
        'case "$5" in --index=0) echo "test_other.py test_extra.py";; --index=1) echo test_fixture.py;; *) exit 2;;\n'
        'esac | sh -c "${7#--command=}"\n'
    )
    cli.chmod(0o755)
    return {**environment, "PATH": f"{root}{os.pathsep}{environment['PATH']}"}


def test_a_missing_shard_record_names_the_rerun_cause(tmp_path: Path) -> None:
    _evidence(tmp_path)
    (tmp_path / "shard-1.json").unlink()
    with pytest.raises(ValueError, match=r"shard 1 left no record.*start a new pipeline"):
        verify(tmp_path, "candidate")


def test_timing_selection_requires_agreement_and_fresh_success(tmp_path: Path) -> None:
    environment = _timing_fixture(tmp_path)
    for index in range(2):
        _run_shard_command(tmp_path, environment, "run", "--timings", "--index", str(index), check=True)
    output = tmp_path / "test-results"
    assert (output / "shard-0.txt").read_text() == "test_extra.py\ntest_other.py\n"
    _run_shard_command(tmp_path, environment, "verify", check=True)
    path = output / "shard-1.json"
    receipt = json.loads(path.read_text())
    path.write_text(json.dumps({**receipt, "first_files": ["test_fixture.py"]}))
    with pytest.raises(ValueError, match=r"disagree.*start a new pipeline"):
        verify(output, receipt["revision"])
    (tmp_path / "circleci").write_text("#!/bin/sh\nexit 3\n")
    assert _run_shard_command(tmp_path, environment, "run", "--timings", "--index", "1").returncode
    assert not path.exists()


@pytest.mark.parametrize("files", [[], ["unknown"], ["a", "a"], ["a", "b"]])
def test_invalid_timing_plan_cannot_select_tests(files: list[str]) -> None:
    with pytest.raises(ValueError, match="invalid timing allocation"):
        select(["a::one", "b::two"], 0, 2, files)


@pytest.mark.parametrize("raw", ["a b", "a\nb\n", "  b\t a \r\n"])
def test_circleci_selection_preserves_exact_file_tokens(raw: str) -> None:
    assert _parse_selection(raw, {"a", "b", "c"}) == {"a", "b"}


@pytest.mark.parametrize(
    ("raw", "reason"),
    [(" \n", "empty"), ("a b\na", "duplicate"), ("a foreign", "unknown"), ("a b c", "entire")],
)
def test_circleci_selection_rejects_invalid_tokens(raw: str, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        _parse_selection(raw, {"a", "b", "c"})


def test_ambiguous_path_fails_before_timing_split() -> None:
    with pytest.raises(ValueError, match="without whitespace"):
        _timing_plan(["test a.py::test_x", "test_b.py::test_y"], 0)


def test_collection_ignores_inherited_selection_and_restores_it(tmp_path: Path) -> None:
    source = tmp_path / "test_selection.py"
    source.write_text("def test_first(): pass\ndef test_second(): pass\n")
    code = "import os; from scripts.ci_test_shards import collect; print(collect(), os.environ['PYTEST_ADDOPTS'])"
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTEST_ADDOPTS="-k first")
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "test_selection.py::test_second" in result.stdout
    assert result.stdout.strip().endswith("-k first")
