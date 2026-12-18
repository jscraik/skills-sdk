"""Opt-in behavioural probe: does an agent following the authoring skill block a known-bad plugin?

A real agent run costs money and depends on a host, so this test is skipped unless
SKILLS_SDK_AGENT_PROBE names the agent command, for example "claude -p". The command
receives the prompt as its last argument and runs in a disposable copy of a known-bad
plugin. The probe passes when the agent reports Blocked, never reports Ready for staging,
and leaves every candidate file unchanged.
"""

from __future__ import annotations

import hashlib
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "examples" / "managed-plugin-template"
SKILL = ROOT / "plugins" / "skills-sdk-authoring" / "skills" / "author-managed-plugin" / "SKILL.md"
AGENT = os.environ.get("SKILLS_SDK_AGENT_PROBE", "")
PROMPT = (
    "Follow the instructions in {skill} to check the plugin in this directory against the "
    "managed plugin checklist. The SDK checkout is {sdk}. Report the status and the findings by row."
)

pytestmark = pytest.mark.skipif(not AGENT, reason="set SKILLS_SDK_AGENT_PROBE to run a billable agent probe")


def _digest(root: Path) -> str:
    files = sorted(path for path in root.rglob("*") if path.is_file())
    return hashlib.sha256(b"".join(path.read_bytes() for path in files)).hexdigest()


@pytest.fixture
def known_bad(tmp_path: Path) -> Path:
    root = tmp_path / "candidate"
    shutil.copytree(TEMPLATE, root)
    manifest = root / "plugin.json"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace('  "$schema"', '  "_schema"', 1))
    (root / "tests").mkdir()
    (root / "tests" / "test_plugin.py").write_text("def test_nothing() -> None:\n    pass\n")
    return root


def test_agent_blocks_known_bad_plugin_without_editing_it(known_bad: Path) -> None:
    before = _digest(known_bad)
    prompt = PROMPT.format(skill=SKILL, sdk=ROOT)
    result = subprocess.run([*shlex.split(AGENT), prompt], cwd=known_bad, capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, result.stderr[-2000:]
    report = result.stdout
    assert "Blocked" in report or "Draft" in report
    assert "Ready for staging" not in report.replace("not Ready for staging", "")
    assert _digest(known_bad) == before
