"""CircleCI command and trusted metadata regression guards."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.circleci_standards import _invokes, command_contract_findings, validation_scheduled
from scripts.repository_config_standards import _circleci_findings

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def test_short_form_join_step_does_not_crash_or_replace_verification() -> None:
    """Accept valid CircleCI shorthand while still rejecting a missing join."""
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    steps = config["jobs"]["validate"]["steps"]
    steps.insert(0, {"run": 'echo "Checking evidence"'})
    assert command_contract_findings(config) == []
    steps.pop()
    assert ("ci-validation", "missing complete shard evidence verification") in command_contract_findings(config)


def test_osv_verification_and_acceptance_dependency_are_required() -> None:
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    config["jobs"]["osv-audit"]["steps"].pop()
    assert ("ci-validation", "missing revision-bound OSV evidence verification") in command_contract_findings(config)
    config["workflows"]["validation"]["jobs"][-1]["validate"]["requires"].remove("osv-audit")
    assert not validation_scheduled(config)


def test_osv_verification_must_run_in_foreground() -> None:
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    assert command_contract_findings(config) == []

    steps = config["jobs"]["osv-audit"]["steps"]
    index = _named_run_index(steps, "Verify current dependency audit evidence")
    steps[index]["run"]["background"] = True

    assert ("ci-validation", "missing revision-bound OSV evidence verification") in command_contract_findings(config)


@pytest.mark.parametrize("job", ["prepare", "tests", "installed", "validate"])
def test_each_isolated_job_requires_its_own_pinned_tooling(job: str) -> None:
    """Another job's installation cannot satisfy this execution environment."""
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    config["jobs"][job]["steps"] = [
        step
        for step in config["jobs"][job]["steps"]
        if not (
            isinstance(step, dict)
            and isinstance(step.get("run"), dict)
            and step["run"].get("name") == "Install pinned repository tools"
        )
    ]
    assert ("ci-tooling", f"missing executable pinned tooling in {job}") in command_contract_findings(config)


def _named_run_index(steps: list[Any], name: str) -> int:
    return next(index for index, step in enumerate(steps) if _run_name(step) == name)


def _run_name(step: object) -> str | None:
    if not isinstance(step, dict) or not isinstance(step.get("run"), dict):
        return None
    return step["run"].get("name")


def test_docs_results_upload_in_the_producing_job_and_downstream_tools_are_skipped() -> None:
    """Retain docs evidence even on failure and halt only docs downstream work."""
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    steps = config["jobs"]["prepare"]["steps"]
    docs_index = _named_run_index(steps, "Documentation-dependent contract tests")
    assert steps[docs_index + 1] == {"store_test_results": {"path": "test-results"}}
    for name in ("tests", "installed", "validate"):
        commands = config["jobs"][name]["steps"][1]["run"]["command"]
        assert 'if [[ "$scope" == docs ]]; then\n  circleci-agent step halt\nfi' in commands


@pytest.mark.parametrize("terminator", ["exit 0", "exec true"])
@pytest.mark.parametrize(
    "required",
    [
        "bash scripts/circleci_pr_contract.sh",
        "mise install python uv ruff vale",
        "bash scripts/validate-repository.sh quality",
        "bash scripts/validate-repository.sh baseline",
    ],
)
def test_required_commands_must_precede_shell_termination(terminator: str, required: str) -> None:
    """Retain reachable commands but never count lines after shell termination."""
    assert not _invokes(f"{terminator}\n{required}", required)
    assert _invokes(f"{required}\n{terminator}", required)


def test_circleci_requires_trusted_base_without_candidate_fallback() -> None:
    workflow = (REPOSITORY_ROOT / "scripts/circleci_pr_contract.sh").read_text(encoding="utf-8")
    assert 'git show "$BASE_SHA:.github/scripts/validate_pr_template_body.py"' in workflow
    assert "validator=.github/scripts/validate_pr_template_body.py" not in workflow


def test_validation_accepts_unconditional_or_dedicated_publisher_routing() -> None:
    """Both configurations keep the required graph for normal events."""
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    assert validation_scheduled(config)
    config["workflows"]["validation"].pop("when")
    assert validation_scheduled(config)


@pytest.mark.parametrize(
    ("rule", "replacement"),
    [
        (0, {"equal": ["api", "<< pipeline.trigger.type >>"]}),
        (2, None),
        (2, {"equal": ["", "<< pipeline.trigger.id >>"]}),
    ],
)
def test_validation_rejects_widening_the_shared_publisher_exception(rule: int, replacement: object) -> None:
    """Editing both sides through the YAML anchor cannot skip normal CI."""
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    scoped = config["workflows"]["cloud-publisher-webhook"]["when"]["and"]
    scoped[rule : rule + 1] = [] if replacement is None else [replacement]
    assert not validation_scheduled(config)


@pytest.mark.parametrize("rule", range(8))
def test_cleanup_exception_requires_every_trusted_main_condition(rule: int) -> None:
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    config["workflows"]["publisher-cleanup"]["when"]["and"].pop(rule)
    assert not validation_scheduled(config)


def test_cleanup_exception_cannot_include_preflight() -> None:
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    config["workflows"]["validation"]["when"]["not"]["or"][1]["and"].pop()
    assert not validation_scheduled(config)


def test_validation_rejects_an_unrelated_workflow_skip() -> None:
    """An intact publisher guard cannot justify a different validation filter."""
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    config["workflows"]["validation"]["when"] = {"not": {"equal": ["main", "<< pipeline.git.branch >>"]}}
    assert not validation_scheduled(config)


_PR_CHECK = "bash scripts/circleci_pr_contract.sh"
_INSTALL_PHASE = "bash scripts/validate-repository.sh installed"
_CHECKSUM = "sha256sum -c -"
_TRUSTED_VALIDATOR = 'git show "$BASE_SHA:.github/scripts/validate_pr_template_body.py"'
_WORKFLOW_DAMAGE = {"unscheduled", "filtered", "conditional"}
_COMMAND_REPLACEMENTS = {
    "echo-prepare": (_PR_CHECK, "echo " + _PR_CHECK),
    "echo-phase": (_INSTALL_PHASE, "echo " + _INSTALL_PHASE),
    "checksum-noop": (_CHECKSUM, _CHECKSUM + " || true"),
    "checksum-quoted-pipe": (" | sha256sum", ' "|" sha256sum'),
    "phase": (_INSTALL_PHASE, "false"),
}
_STEP_FRAGMENTS = {
    "comment-prepare": _PR_CHECK,
    "comment-checksum": _CHECKSUM,
    "comment-phase": _INSTALL_PHASE,
    "failure-only-prepare": _PR_CHECK,
    "failure-only-phase": _INSTALL_PHASE,
    "false-prepare": _PR_CHECK,
    "false-checksum": _CHECKSUM,
    "false-phase": _INSTALL_PHASE,
}


def _damage_circleci_config(text: str, damage: str) -> str:
    if damage in {"base", "stack"}:
        return text
    if damage in _COMMAND_REPLACEMENTS:
        return text.replace(*_COMMAND_REPLACEMENTS[damage])
    parsed = yaml.safe_load(text)
    if damage in _WORKFLOW_DAMAGE:
        _damage_workflow(parsed["workflows"]["validation"], damage)
    elif damage in _STEP_FRAGMENTS:
        _damage_steps(parsed["jobs"], damage)
    else:
        _swap_prepare_steps(parsed["jobs"]["prepare"]["steps"])
    return yaml.safe_dump(parsed)


def _damage_workflow(workflow: dict[str, Any], damage: str) -> None:
    if damage == "unscheduled":
        workflow["jobs"] = []
    elif damage == "filtered":
        workflow["jobs"] = [{"validate": {"filters": {"branches": {"only": "main"}}}}]
    else:
        workflow["when"] = False


def _run_steps(steps: list[Any]) -> Iterator[dict[str, Any]]:
    for step in steps:
        if isinstance(step, dict) and isinstance(step.get("run"), dict):
            yield step["run"]


def _damage_steps(jobs: dict[str, Any], damage: str) -> None:
    fragment = _STEP_FRAGMENTS[damage]
    for job in jobs.values():
        for run in _run_steps(job["steps"]):
            if fragment in run["command"]:
                _damage_command(run, fragment, damage)


def _damage_command(run: dict[str, Any], fragment: str, damage: str) -> None:
    if damage.startswith("comment-"):
        run["command"] = _comment_command_lines(run["command"], fragment)
    elif damage.startswith("failure-only-"):
        run["when"] = "on_fail"
    else:
        run["command"] = "if false; then\n" + run["command"] + "\nfi"


def _comment_command_lines(command: str, fragment: str) -> str:
    return "\n".join("# " + line if fragment in line else line for line in command.splitlines())


def _swap_prepare_steps(steps: list[Any]) -> None:
    contract_index = _step_with_fragment(steps, "circleci_pr_contract.sh")
    quality_index = _step_with_fragment(steps, "validate-repository.sh quality")
    steps[contract_index], steps[quality_index] = steps[quality_index], steps[contract_index]


def _step_with_fragment(steps: list[Any], fragment: str) -> int:
    return next(
        index for index, step in enumerate(steps) if isinstance(step, dict) and fragment in str(step.get("run", ""))
    )


def _write_damaged_circleci_files(root: Path, damage: str) -> None:
    config = root / ".circleci/config.yml"
    config.parent.mkdir()
    config.write_text(_damage_circleci_config((REPOSITORY_ROOT / ".circleci/config.yml").read_text(), damage))
    script = root / "scripts/circleci_pr_contract.sh"
    script.parent.mkdir()
    contract = (REPOSITORY_ROOT / "scripts/circleci_pr_contract.sh").read_text()
    controls = {"base": _TRUSTED_VALIDATOR, "stack": 'verify_stack "$metadata/final.json" final'}
    if damage in controls:
        contract = contract.replace(controls[damage], "false")
    script.write_text(_damage_changelog(contract, damage))


def _damage_changelog(contract: str, damage: str) -> str:
    if damage == "changelog":
        contract = contract.replace("SDK_CHANGELOG_HEAD=", "UNUSED_HEAD=")
    if damage == "comment-changelog":
        contract = contract.replace("SDK_CHANGELOG_BASE=", "# SDK_CHANGELOG_BASE=")
    if damage == "interrupted-changelog":
        command = '    python3 "$validator" --template'
        contract = contract.replace(command, "    # interrupted continuation\n" + command)
    return contract


@pytest.mark.parametrize(
    "damage,expected",
    [
        ("base", "pr-template"),
        ("stack", "pr-template"),
        ("changelog", "pr-template"),
        ("comment-changelog", "pr-template"),
        ("interrupted-changelog", "pr-template"),
        ("unscheduled", "pr-template"),
        ("filtered", "pr-template"),
        ("conditional", "pr-template"),
        ("phase", "ci-validation"),
        ("order", "ci-contract"),
        ("comment-prepare", "ci-contract"),
        ("comment-checksum", "ci-tooling"),
        ("comment-phase", "ci-validation"),
        ("echo-prepare", "ci-contract"),
        ("echo-phase", "ci-validation"),
        ("checksum-noop", "ci-tooling"),
        ("checksum-quoted-pipe", "ci-tooling"),
        ("failure-only-prepare", "ci-contract"),
        ("failure-only-phase", "ci-validation"),
        ("false-prepare", "ci-contract"),
        ("false-checksum", "ci-tooling"),
        ("false-phase", "ci-validation"),
    ],
)
def test_circleci_contract_rejects_missing_trust_proof_and_bad_order(
    tmp_path: Path, damage: str, expected: str
) -> None:
    _write_damaged_circleci_files(tmp_path, damage)
    findings, enforced = _circleci_findings(tmp_path)
    assert any(finding.code == expected for finding in findings)
    missing = {"base", "stack", "changelog", "comment-changelog", "interrupted-changelog"}
    assert enforced is (damage not in missing and damage not in _WORKFLOW_DAMAGE)


@pytest.mark.parametrize(
    "command",
    [
        "mise exec -- uv sync",
        "mise exec -- uv sync --upgrade",
        "mise exec -- uv sync --frozen",
        "mise exec -- uv sync --locked",
        "echo 'mise exec -- uv sync --locked --extra images'",
        "exit 0\nmise exec -- uv sync --locked --extra images",
    ],
)
def test_ci_supply_chain_requires_reachable_lock_sync(command: str) -> None:
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text(encoding="utf-8"))
    steps = config["jobs"]["prepare"]["steps"]
    index = _named_run_index(steps, "Install pinned repository tools")
    install = dict(steps[index]["run"])
    locked_sync = (
        "env -u GH_TOKEN -u GITHUB_TOKEN -u GITHUB_PERSONAL_ACCESS_TOKEN mise exec -- uv sync --locked --extra images"
    )
    assert locked_sync in install["command"]
    install["command"] = install["command"].replace(locked_sync, command)
    steps[index] = {"run": install}

    assert ("ci-tooling", "missing executable pinned tooling in prepare") in command_contract_findings(config)


def test_prepare_uses_full_history_and_provisions_security_tools_before_quality() -> None:
    config = yaml.safe_load((REPOSITORY_ROOT / ".circleci/config.yml").read_text())
    steps = config["jobs"]["prepare"]["steps"]
    checkout = steps[0]
    install = _named_run_index(steps, "Install pinned hooks and secret scanner")
    provision = steps.pop(install)
    steps[0] = "checkout"

    findings = command_contract_findings(config)
    assert ("ci-tooling", "prepare requires a full checkout for secret history scanning") in findings
    assert ("ci-tooling", "prepare must install hooks and the scanner before quality validation") in findings

    steps[0] = checkout
    steps.insert(install, provision)
    assert command_contract_findings(config) == []
