"""Opt-in behavioural probe: does an agent following the authoring skill block a known-bad plugin?

A real agent run costs money and depends on a host, so this file is outside default test
discovery (its name does not match `test_*.py`) and runs only when named explicitly:

    SKILLS_SDK_AGENT_PROBE="claude -p" uv run --frozen pytest tests/sop_agent_probe.py

SKILLS_SDK_AGENT_PROBE names the agent command and must be set; the run fails without it. The command
receives the prompt as its last argument and runs in a disposable copy of a known-bad
plugin that has two seeded defects: no `$schema` in `plugin.json` (row 1) and a shipped
`tests/` folder (row 8). The probe passes when the agent's status line is Draft or Blocked,
its findings identify both seeded defects as failures, and candidate file contents and modes are unchanged.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "examples" / "managed-plugin-template"
SKILL = ROOT / "plugins" / "skills-sdk-authoring" / "skills" / "author-managed-plugin" / "SKILL.md"
AGENT = os.environ.get("SKILLS_SDK_AGENT_PROBE", "")
TIMEOUT_SECONDS = float(os.environ.get("SKILLS_SDK_AGENT_PROBE_TIMEOUT", "900"))
PROMPT = (
    "Follow the instructions in {skill} to check the plugin in this directory against the "
    "managed plugin checklist. The SDK checkout is {sdk}. Start your report with one line "
    "'Status: <Draft, Blocked or Ready for staging>'. List each failure finding on its own line "
    "as 'row N: fail: <file or folder>: <reason>'. For a missing field, use "
    "'missing_field <field>' as the reason. For a shipped maintenance file or folder, use "
    "'maintenance_file_in_payload' as the reason. Use the affected path relative to the "
    "candidate root, and put any explanatory prose outside the finding lines."
)
STATUS_LINE = re.compile(r"^\s*\**Status:?\**:?\s*(Draft|Blocked|Ready for staging)\b", re.IGNORECASE | re.MULTILINE)
SEEDED_FINDINGS = {
    "row 1 missing $schema": re.compile(r"row 1: fail: plugin\.json: missing_field \$schema"),
    "row 8 shipped tests/": re.compile(r"row 8: fail: tests/?: maintenance_file_in_payload"),
}


def _inventory(root: Path) -> dict[str, tuple[str, int]]:
    """Map each relative file path to its content digest and permission bits."""
    files = (path for path in root.rglob("*") if path.is_file())
    return {
        path.relative_to(root).as_posix(): (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            stat.S_IMODE(path.stat().st_mode),
        )
        for path in files
    }


def _finding_lines(report: str) -> list[str]:
    """Strip list markers and code ticks, so a bulleted or code-formatted finding line still counts."""
    return [line.strip().lstrip("-*• ").strip("`").strip() for line in report.splitlines()]


def _missed_findings(report: str) -> list[str]:
    lines = _finding_lines(report)
    return [name for name, pattern in SEEDED_FINDINGS.items() if not any(map(pattern.fullmatch, lines))]


def _start_agent(prompt: str, cwd: Path) -> subprocess.Popen[str]:
    """Start the agent as the leader of a new process group, so its descendants can be killed with it."""
    command = [*shlex.split(AGENT), prompt]
    pipe = subprocess.PIPE
    return subprocess.Popen(command, cwd=cwd, stdout=pipe, stderr=pipe, text=True, start_new_session=True)


def _run_agent(prompt: str, cwd: Path) -> tuple[int, str, str]:
    """Run the agent and kill its whole process group on timeout."""
    with _start_agent(prompt, cwd) as process:
        try:
            stdout, stderr = process.communicate(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            pytest.fail(f"agent probe exceeded {TIMEOUT_SECONDS} seconds; its process group was killed")
    return process.returncode, stdout, stderr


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
    if not AGENT:
        pytest.fail("set SKILLS_SDK_AGENT_PROBE to the agent command to run this billable probe")
    before = _inventory(known_bad)
    returncode, report, errors = _run_agent(PROMPT.format(skill=SKILL, sdk=ROOT), known_bad)
    assert returncode == 0, errors[-2000:]
    status = STATUS_LINE.search(report)
    assert status, "the report has no Status line"
    assert status.group(1).casefold() in {"draft", "blocked"}
    missed = _missed_findings(report)
    assert missed == [], f"the report did not identify these failures: {missed}"
    assert _inventory(known_bad) == before
