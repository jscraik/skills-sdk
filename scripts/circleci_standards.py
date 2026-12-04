"""Inspect executable CircleCI job commands and unconditional scheduling."""

from __future__ import annotations

import shlex
from collections.abc import Iterable
from typing import Any

_CONTROLS = {"if", "then", "elif", "else", "fi", "for", "while", "until", "case", "esac", "select", "function"}
_CONTROL_TOKENS = {";", "&&", "||", "&", "(", ")", "()", "{", "}", "<", "<<", "<<<"}
_GUARDED_PHASES = {"docs-tests", "tests", "build", "installed"}
_PHASES = ("quality", "docs-tests", "tests", "build", "installed", "diff")
_COMMAND_PREFIX = "bash scripts/validate-repository.sh "
_TOOLING_INSTALL = "mise install python uv ruff vale"
_MISE_ARCHIVE = "/".join(("", "tmp", "mise.tar.gz"))
_MISE_CHECKSUM = "64d5f34aeb7a4e0e327dc1c9be66cd8162e14899a47b11901154a100285a3d61"
_TOOLING = (_TOOLING_INSTALL, f'echo "{_MISE_CHECKSUM}  {_MISE_ARCHIVE}" | sha256sum -c -', "uv sync --frozen")
_ENVIRONMENT = ("env", "-u", "GH_TOKEN", "-u", "GITHUB_TOKEN", "-u", "GITHUB_PERSONAL_ACCESS_TOKEN")
_MISE = ("mise", "exec", "--")
_PREFIXES = ((), _MISE, _ENVIRONMENT, (*_ENVIRONMENT, *_MISE))
_AUTHORITATIVE_ORDER = ("bash scripts/circleci_pr_contract.sh", _TOOLING_INSTALL, _COMMAND_PREFIX + "quality")


def _jobs(config: Any) -> dict[str, Any]:
    return config.get("jobs", {}) if isinstance(config, dict) else {}


def _validation_jobs(jobs: dict[str, Any]) -> tuple[str, ...]:
    return ("prepare", "tests", "installed", "validate") if "prepare" in jobs else ("validate",)


def _active_run(step: object) -> dict[str, Any] | None:
    if not isinstance(step, dict):
        return None
    run = step.get("run")
    if not isinstance(run, dict) or run.get("when", "on_success") not in ("on_success", "always"):
        return None
    return run


def _job_commands(job: dict[str, Any]) -> Iterable[str]:
    for step in job.get("steps", []):
        run = _active_run(step)
        if run is not None:
            yield run.get("command", "")


def validation_commands(config: Any, job_name: str | None = None) -> list[str]:
    """Read active shell commands in the required validation dependency order."""
    jobs = _jobs(config)
    names = _validation_jobs(jobs) if job_name is None else (job_name,)
    return [command for name in names for command in _job_commands(jobs.get(name, {}))]


def _content_lines(command: str) -> list[str]:
    return [line.strip() for line in command.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _phase_lines(lines: list[str], expected: str) -> list[str]:
    phase = expected.removeprefix(_COMMAND_PREFIX)
    if phase not in _GUARDED_PHASES or len(lines) != 3:
        return lines
    return lines[1:2] if _is_phase_guard(lines, phase) else lines


def _is_phase_guard(lines: list[str], phase: str) -> bool:
    operator = "==" if phase == "docs-tests" else "!="
    begin = f'if [[ "$SDK_CI_SCOPE" {operator} docs ]]; then'
    return lines[0] == begin and lines[-1] == "fi"


def _line_tokens(line: str) -> list[str] | None:
    lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|(){}<>")
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return None


def _has_control_flow(line: str, tokens: list[str]) -> bool:
    return bool(tokens) and (
        tokens[0] in _CONTROLS or bool(_CONTROL_TOKENS.intersection(tokens)) or line.endswith("\\")
    )


def _terminates(tokens: list[str]) -> bool:
    return bool(tokens) and tokens[0] in {"exit", "exec"}


def _unbranched_lines(command: str, expected: str) -> list[str]:
    """Accept unbranched shell lines and the exact SDK phase guards."""
    reachable: list[str] = []
    for line in _phase_lines(_content_lines(command), expected):
        tokens = _line_tokens(line)
        if tokens is None:
            return []
        if _terminates(tokens):
            return reachable
        if _has_control_flow(line, tokens):
            return []
        reachable.append(line)
    return reachable


def _matches_invocation(line: str, target: tuple[str, ...]) -> bool:
    try:
        tokens = tuple(shlex.split(line, comments=True))
    except ValueError:
        return False
    return any(tokens == prefix + target for prefix in _PREFIXES)


def _invokes(command: str, expected: str) -> bool:
    """Match complete invocations of the canonical commands."""
    target = tuple(shlex.split(expected))
    lines = _unbranched_lines(command, expected)
    if " | " in expected:
        return expected in lines
    return any(_matches_invocation(line, target) for line in lines)


def _first_invocation(commands: list[str], expected: str) -> int:
    return next((index for index, command in enumerate(commands) if _invokes(command, expected)), len(commands))


def _invoked(commands: list[str], expected: str) -> bool:
    return any(_invokes(command, expected) for command in commands)


def command_contract_findings(config: Any) -> list[tuple[str, str]]:
    """Retain ordered executable preparation, tooling and validation phases."""
    commands = validation_commands(config)
    findings: list[tuple[str, str]] = []
    if not _preparation_order_valid(commands):
        findings.append(("ci-contract", "trusted PR preparation must run before validation"))
    findings.extend(_tooling_findings(config))
    findings.extend(_phase_findings(commands))
    if "prepare" in _jobs(config):
        findings.extend(_shard_findings(_jobs(config)))
    return findings


def _preparation_order_valid(commands: list[str]) -> bool:
    positions = [_first_invocation(commands, step) for step in _AUTHORITATIVE_ORDER]
    return positions == sorted(set(positions)) and positions[-1] != len(commands)


def _tooling_findings(config: Any) -> Iterable[tuple[str, str]]:
    for name in _validation_jobs(_jobs(config)):
        commands = validation_commands(config, name)
        for step in _TOOLING:
            if not _invoked(commands, step):
                yield "ci-tooling", f"missing executable pinned tooling in {name}"


def _phase_findings(commands: list[str]) -> Iterable[tuple[str, str]]:
    for phase in _PHASES:
        if not _invoked(commands, _COMMAND_PREFIX + phase):
            yield "ci-validation", f"missing validation phase: {phase}"


def _shard_findings(jobs: dict[str, Any]) -> Iterable[tuple[str, str]]:
    if jobs.get("tests", {}).get("parallelism") != 2:
        yield "ci-validation", "full tests require both native shards"
    join = jobs.get("validate", {})
    if not _verification_scheduled(join):
        yield "ci-validation", "missing complete shard evidence verification"


def _verification_scheduled(job: dict[str, Any]) -> bool:
    results = "/".join(("", "tmp", "sdk-ci", "test-results"))
    expected = (
        'if [[ "$SDK_CI_SCOPE" != docs ]]; then\n'
        "  env -u GH_TOKEN -u GITHUB_TOKEN -u GITHUB_PERSONAL_ACCESS_TOKEN mise exec -- "
        f"uv run --frozen python scripts/ci_test_shards.py verify --output {results}\nfi"
    )
    return any(command.strip() == expected for command in _job_commands(job))


def validation_scheduled(config: Any) -> bool:
    """Require unconditional validation or the complete success dependency graph."""
    workflows = config.get("workflows", {}) if isinstance(config, dict) else {}
    if not isinstance(workflows, dict):
        return False
    if "prepare" in _jobs(config):
        return any(map(_native_graph_scheduled, workflows.values()))
    return any(map(_legacy_validation_scheduled, workflows.values()))


def _native_graph_scheduled(definition: object) -> bool:
    required = [
        "prepare",
        {"tests": {"requires": ["prepare"]}},
        {"installed": {"requires": ["prepare"]}},
        {"validate": {"requires": ["tests", "installed"]}},
    ]
    return isinstance(definition, dict) and set(definition) == {"jobs"} and definition["jobs"] == required


def _legacy_validation_scheduled(definition: object) -> bool:
    if not isinstance(definition, dict) or any(key in definition for key in ("when", "unless", "triggers")):
        return False
    jobs = definition.get("jobs")
    return isinstance(jobs, list) and any(map(_legacy_job_is_unconditional, jobs))


def _legacy_job_is_unconditional(entry: object) -> bool:
    if entry == "validate":
        return True
    if not isinstance(entry, dict) or not isinstance(entry.get("validate"), dict):
        return False
    return not any(key in entry["validate"] for key in ("filters", "requires", "type", "matrix"))
