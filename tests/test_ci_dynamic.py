"""Check queue batches against real pytest results and the native join."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from test_ci_test_shards import ROOT, _fixture_environment, _initialize_fixture, _run_shard_command

from scripts import ci_dynamic, ci_test_shards

_QUEUE = """#!/bin/sh
set -eu
test "$*" = "testsuite run sdk"
python -m scripts.ci_dynamic discover > atoms
test "$(wc -l < atoms)" -eq 3
if test "$CIRCLE_NODE_INDEX" = 0; then
    head -1 atoms | python -m scripts.ci_dynamic batch results.xml
    sed -n '2p' atoms | python -m scripts.ci_dynamic batch results.xml
else
    tail -1 atoms | python -m scripts.ci_dynamic batch results.xml
fi
"""


def _prepare(root: Path) -> dict[str, str]:
    env = _fixture_environment()
    for name in ("a", "b"):
        (root / f"test_{name}.py").write_text("def test_pass(): pass\n")
    _initialize_fixture(root, env)
    _run_shard_command(root, env, "collect", check=True)
    command = root / "circleci"
    command.write_text(_QUEUE)
    command.chmod(0o700)
    env["PATH"] = os.pathsep.join([str(root), str(Path(sys.executable).parent), env["PATH"]])
    env.update(PYTHONPATH=str(ROOT), SDK_CI_CATALOG="test-results/collection.json", CIRCLE_NODE_TOTAL="2")
    return env


def test_dynamic_join(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A repeated JUnit destination must retain both batches and all IDs."""
    monkeypatch.setenv("CIRCLE_WORKFLOW_ID", "00000000-0000-0000-0000-000000000001")
    env = _prepare(tmp_path)
    for index in ("0", "1"):
        env["CIRCLE_NODE_INDEX"] = index
        subprocess.run([sys.executable, "-m", "scripts.ci_dynamic", "run"], cwd=tmp_path, env=env, check=True)
    _run_shard_command(tmp_path, env, "verify", check=True)
    env["SDK_SHARD_FAIL"] = "1"
    result = subprocess.run([sys.executable, "-m", "scripts.ci_dynamic", "run"], cwd=tmp_path, env=env, check=False)
    assert result.returncode != 0
    assert not (tmp_path / "test-results/shard-1.json").exists()
    assert ci_test_shards.read_junit(tmp_path / "test-results/shard-1.xml").find(".//failure") is not None


def test_duplicate_batches_fail(tmp_path: Path) -> None:
    """Disallow cross-batch duplicates even when reports agree."""
    for name in ("a", "b"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "files.txt").write_text("test_a.py\n")
        (folder / "report.xml").write_text("<testsuites/>")
    with pytest.raises(ValueError, match="duplicate"):
        ci_dynamic._merge(tmp_path, tmp_path / "merged.xml", {"test_a.py", "test_b.py"})


def test_dynamic_options() -> None:
    """Keep impact analysis, retries and dynamic parallelism off."""
    suite = yaml.safe_load((ROOT / ".circleci/test-suites.yml").read_text())
    assert suite["name"] == "sdk"
    assert suite["options"] == {"dynamic-test-splitting": True, "store-test-results": False}
    assert suite["run"] == '.venv/bin/python -m scripts.ci_dynamic batch "<< outputs.junit >>"'
    assert suite["discover"] == ".venv/bin/python -m scripts.ci_dynamic discover"


@pytest.mark.parametrize("busy", [0, 1])
def test_one_node_drains_queue(tmp_path: Path, busy: int) -> None:
    """Even a single test file can yield complementary receipts."""
    env = _fixture_environment()
    _initialize_fixture(tmp_path, env)
    _run_shard_command(tmp_path, env, "collect", check=True)
    output = tmp_path / "test-results"
    ids = json.loads((output / "collection.json").read_text())["collection"]
    _run_single_file(tmp_path, env, busy)
    _run_shard_command(tmp_path, env, "verify", check=True)
    receipt = output / f"shard-{busy}.json"
    data = json.loads(receipt.read_text())
    assert data["selected"] == ids
    receipt.write_text(json.dumps({**data, "selected": ids[:-1]}))
    assert _run_shard_command(tmp_path, env, "verify").returncode != 0


def _run_single_file(root: Path, env: dict[str, str], busy: int) -> None:
    command = root / "circleci"
    command.write_text(
        '#!/bin/sh\nset -eu\nif test "$CIRCLE_NODE_INDEX" = "$BUSY"; then\n'
        "  python -m scripts.ci_dynamic discover | python -m scripts.ci_dynamic batch results.xml\n"
        "else\n  python -m scripts.ci_dynamic batch results.xml </dev/null\nfi\n"
    )
    command.chmod(0o700)
    env["PATH"] = os.pathsep.join([str(root), str(Path(sys.executable).parent), env["PATH"]])
    env.update(PYTHONPATH=str(ROOT), SDK_CI_CATALOG="test-results/collection.json", CIRCLE_NODE_TOTAL="2")
    for index in ("0", "1"):
        env.update(CIRCLE_NODE_INDEX=index, BUSY=str(busy))
        subprocess.run([sys.executable, "-m", "scripts.ci_dynamic", "run"], cwd=root, env=env, check=True)


def test_forbid_junit_doctype(tmp_path: Path) -> None:
    """Reject DTDs at the first report read, including non-UTF8 documents."""
    report = tmp_path / "report.xml"
    report.write_bytes("<!DOCTYPE testsuites><testsuites/>".encode("utf-16"))
    with pytest.raises(ValueError, match="document type"):
        ci_test_shards.check_results(report, [])


def test_diagnostics_preserve_prior_and_failed_batches(tmp_path: Path) -> None:
    """Keep valid diagnostics when another report is incomplete."""
    for index, content in enumerate(["<testcase/>", "<testcase><failure/></testcase>", "<"]):
        batch = tmp_path / str(index)
        batch.mkdir()
        (batch / "report.xml").write_text(f"<testsuites><testsuite>{content}</testsuite></testsuites>")
    output = tmp_path / "output.xml"
    ci_dynamic._preserve_reports(tmp_path, output)
    report = ci_test_shards.read_junit(output)
    assert len(report.findall(".//testcase")) == 2
    assert report.find(".//failure") is not None
