"""Check queue batches against real pytest results and the native join."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts import ci_dynamic
from tests.test_ci_test_shards import ROOT, _fixture_environment, _initialize_fixture, _run_shard_command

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


def test_dynamic_join(tmp_path: Path) -> None:
    """A repeated JUnit destination must retain both batches and all IDs."""
    env = _prepare(tmp_path)
    for index in ("0", "1"):
        env["CIRCLE_NODE_INDEX"] = index
        subprocess.run([sys.executable, "-m", "scripts.ci_dynamic", "run"], cwd=tmp_path, env=env, check=True)
    _run_shard_command(tmp_path, env, "verify", check=True)
    env["SDK_SHARD_FAIL"] = "1"
    result = subprocess.run([sys.executable, "-m", "scripts.ci_dynamic", "run"], cwd=tmp_path, env=env, check=False)
    assert result.returncode != 0
    assert not (tmp_path / "test-results/shard-1.json").exists()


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
