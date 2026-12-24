"""Check repository configuration and trusted CI workflow contracts."""

from __future__ import annotations

import json
import re
import shlex
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import yaml

from scripts.circleci_standards import command_contract_findings, validation_scheduled
from scripts.repository_python_standards import Finding, _iter_files, _relative

REQUIRED_IGNORES = (".venv/", ".pytest_cache/", ".ruff_cache/", "__pycache__/", "dist/", "build/")
PINNED_TOOLS = {
    "uv": "0.13.15",
    "ruff": "0.17.7",
    "pytest": "9.2.0",
    "pytest_xdist": "3.9.0",
    "mypy": "2.4.1",
    "types_jsonschema": "4.26.0.20261006",
    "types_pyyaml": "6.0.12.20261206",
    "uv_build": "0.13.15",
    "vale": "3.29.0",
}
MISE_ACTION = "jdx/mise-action@c2a87611a18de5b3828c5652fe268e992400cb5c"
ACTION_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
CONTAINER_ACTION_RE = re.compile(r"^docker://[^@\s]+@sha256:[0-9a-f]{64}$")
PR_TEMPLATE_VALIDATOR = ".github/scripts/validate_pr_template_body.py"
PR_TEMPLATE_BOOTSTRAP_BASE = "564c5df731897f082410b9a643f518c5e301820a"
REQUIRED_MYPY_FILES = ("src", "scripts", "tests")


def _dependency_version(requirements: Sequence[str], package: str) -> str | None:
    prefix = f"{package}=="
    return next(
        (requirement.removeprefix(prefix) for requirement in requirements if requirement.startswith(prefix)), None
    )


def _tooling_suppression_findings(pyproject: dict[str, Any]) -> list[Finding]:
    tool = pyproject.get("tool", {})
    return [*_ruff_findings(tool), *_mypy_findings(tool), *_pytest_findings(tool)]


def _ruff_findings(tool: dict[str, Any]) -> Iterable[Finding]:
    ruff = tool.get("ruff", {})
    prohibited = {"exclude", "extend-exclude"}.intersection(ruff)
    prohibited.update({"ignore", "extend-ignore", "per-file-ignores"}.intersection(ruff.get("lint", {})))
    if prohibited:
        yield Finding(
            "pyproject.toml", 1, "tool-suppression", f"prohibited Ruff suppression keys: {sorted(prohibited)}"
        )


def _mypy_findings(tool: dict[str, Any]) -> Iterable[Finding]:
    mypy = tool.get("mypy", {})
    prohibited = _mypy_suppression_keys(mypy, tool.get("mypy-overrides"))
    if prohibited:
        yield Finding(
            "pyproject.toml", 1, "tool-suppression", f"prohibited MyPy suppression keys: {sorted(prohibited)}"
        )
    if tuple(mypy.get("files", ())) != REQUIRED_MYPY_FILES:
        yield Finding(
            "pyproject.toml", 1, "mypy-targets", f"MyPy files must remain exactly {list(REQUIRED_MYPY_FILES)!r}"
        )


def _mypy_suppression_keys(mypy: dict[str, Any], external_overrides: object) -> set[str]:
    prohibited = {"disable_error_code", "exclude", "ignore_errors"}.intersection(mypy)
    if mypy.get("follow_imports") == "skip":
        prohibited.add("follow_imports=skip")
    if mypy.get("overrides") or external_overrides:
        prohibited.add("overrides")
    return prohibited


def _pytest_findings(tool: dict[str, Any]) -> Iterable[Finding]:
    options = tool.get("pytest", {}).get("ini_options", {}).get("addopts", "")
    tokens = shlex.split(options) if isinstance(options, str) else list(options)
    prohibited = {token for token in tokens if _selects_tests(token)}
    if prohibited:
        yield Finding(
            "pyproject.toml", 1, "test-selection", f"prohibited pytest selection options: {sorted(prohibited)}"
        )


def _selects_tests(token: str) -> bool:
    return token in {"-k", "-m", "--deselect", "--ignore", "--ignore-glob", "--pyargs"} or token.startswith(
        ("-k", "-m", "--deselect=", "--ignore=", "--ignore-glob=")
    )


def _tool_pin_findings(pyproject: dict[str, Any], mise: dict[str, Any], lock: dict[str, Any]) -> list[Finding]:
    """Report Python and tool version mismatches across project, mise, and lock configuration."""
    observed = _tool_versions(pyproject, mise["tools"])
    findings: list[Finding] = []
    if mise["tools"].get("ruff") != observed["ruff"]:
        findings.append(Finding(".mise.toml", 1, "tool-pin", "Ruff must match the exact project dependency"))
    if mise["tools"].get("python") != "3.12.16" or pyproject["project"]["requires-python"] != ">=3.12,<3.13":
        findings.append(
            Finding(".mise.toml", 1, "python-version", "Pin Python 3.12.16 for development and support 3.12 in the SDK")
        )
    findings.extend(_version_findings(observed, lock))
    return findings


def _tool_versions(pyproject: dict[str, Any], mise_tools: dict[str, Any]) -> dict[str, str | None]:
    development = pyproject["dependency-groups"]["dev"]
    observed: dict[str, str | None] = {
        tool.replace("-", "_"): _dependency_version(development, tool)
        for tool in ("ruff", "pytest", "pytest-xdist", "mypy", "types-jsonschema", "types-pyyaml")
    }
    observed["uv_build"] = _dependency_version(pyproject["build-system"]["requires"], "uv_build")
    observed["uv"] = mise_tools.get("uv")
    observed["vale"] = mise_tools.get("vale")
    return observed


def _version_findings(observed: dict[str, str | None], lock: dict[str, Any]) -> Iterable[Finding]:
    for tool, expected in PINNED_TOOLS.items():
        if observed[tool] != expected:
            yield Finding("pyproject.toml", 1, "tool-pin", f"{tool} must be pinned to {expected}")
    yield from _lock_pin_findings(lock)


def _lock_pin_findings(lock: dict[str, Any]) -> Iterable[Finding]:
    locked = {package["name"].replace("-", "_"): package["version"] for package in lock["package"]}
    for tool in ("ruff", "pytest", "pytest_xdist", "mypy", "types_jsonschema", "types_pyyaml"):
        if locked.get(tool) != PINNED_TOOLS[tool]:
            yield Finding("uv.lock", 1, "lock-pin", f"{tool} lock must be {PINNED_TOOLS[tool]}")


CIRCLECI_CONTRACT_FRAGMENTS = (
    'git show "$BASE_SHA:.github/scripts/validate_pr_template_body.py"',
    'git show "$BASE_SHA:.github/PULL_REQUEST_TEMPLATE.md"',
    '\n  SDK_CHANGELOG_BASE="$BASE_SHA" SDK_CHANGELOG_HEAD="$merge_sha" \\\n'
    '    python3 "$validator" --template "$template" --body-file "$body_file"\n'
    '  ref_metadata "$BASE_BRANCH" > "$metadata/final-base.json"',
    '"https://api.github.com/repos/$repo/pulls/$PR_NUMBER"',
    '--body-file "$body_file"',
    "git rev-parse --verify refs/ci/pr-merge^1",
    "git rev-parse --verify refs/ci/pr-merge^2",
    "git checkout --detach refs/ci/pr-merge",
    "+refs/heads/$BASE_BRANCH:refs/remotes/origin/$BASE_BRANCH",
    "+refs/heads/$BASE_BRANCH:refs/ci/final-base",
    ".[0].base.ref == $branch",
    "main|gitbook-sync) ;;",
    'verify_stack "$metadata/pr.json" initial',
    'verify_stack "$metadata/final.json" final',
    'cmp "$metadata/initial-chain.json" "$metadata/final-chain.json"',
    'git merge-base --is-ancestor "$previous" "$layer"',
    'git fetch --no-tags origin "+refs/pull/$number/merge:$ref"',
    '[[ "$(git show -s --format=%P "$ref")" == "$prior $tip" ]]',
    '[[ "$merge_base" == "$prior" ]]',
    'git show "$trusted_main:.github/scripts/validate_pr_template_body.py"',
    'git show "$trusted_main:.github/PULL_REQUEST_TEMPLATE.md"',
    'git diff --no-renames --quiet "$sync_main" "$revision" -- "${sync_controls[@]}"',
)


def _circleci_findings(root: Path) -> tuple[list[Finding], bool]:
    """Require the CircleCI replacement to retain trusted metadata and full proof."""
    path = root / ".circleci/config.yml"
    if not path.is_file():
        return [], False
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        return [Finding(".circleci/config.yml", 1, "yaml", str(error))], False
    enforced = _circleci_contract_bound(root) and validation_scheduled(config)
    return list(_circleci_contract_findings(config, enforced)), enforced


def _circleci_contract_findings(config: dict[str, Any], enforced: bool) -> Iterable[Finding]:
    if not enforced:
        yield Finding("scripts/circleci_pr_contract.sh", 1, "pr-template", "trusted PR and merge binding required")
    for code, message in command_contract_findings(config):
        yield Finding(".circleci/config.yml", 1, code, message)


def _circleci_contract_bound(root: Path) -> bool:
    """Check source wiring. The stack integration tests establish execution."""
    path = root / "scripts/circleci_pr_contract.sh"
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    contract = "".join("\n" if line.lstrip().startswith("#") else line for line in lines)
    return all(fragment in contract for fragment in CIRCLECI_CONTRACT_FRAGMENTS)


def _config_findings(root: Path) -> list[Finding]:
    pyproject = _read_toml(root / "pyproject.toml")
    mise = _read_toml(root / ".mise.toml")
    lock = _read_toml(root / "uv.lock")
    circleci, circleci_enforced = _circleci_findings(root)
    github, github_enforced = _github_workflow_findings(root)
    return [
        *_tooling_suppression_findings(pyproject),
        *_tool_pin_findings(pyproject, mise, lock),
        *_json_findings(root),
        *circleci,
        *github,
        *_repository_policy_findings(root, circleci_enforced or github_enforced),
    ]


def _read_toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _json_findings(root: Path) -> Iterable[Finding]:
    for path in _iter_files(root, ("src/skills_sdk/schemas", "tests/fixtures"), (".json",)):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            yield Finding(_relative(root, path), error.lineno, "json", error.msg)


def _repository_policy_findings(root: Path, pr_template_enforced: bool) -> Iterable[Finding]:
    if (root / ".github/PULL_REQUEST_TEMPLATE.md").is_file() and not pr_template_enforced:
        yield Finding(
            ".github/workflows",
            1,
            "pr-template",
            f"hosted validation must invoke trusted-base/{PR_TEMPLATE_VALIDATOR}",
        )
    ignored = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    for required in REQUIRED_IGNORES:
        if required not in ignored:
            yield Finding(".gitignore", 1, "generated-output", f"missing ignore {required!r}")


def _github_workflow_findings(root: Path) -> tuple[list[Finding], bool]:
    findings: list[Finding] = []
    enforced = False
    for path in _iter_files(root, (".github/workflows",), (".yaml", ".yml")):
        violations, template_enforced = _github_workflow_file(_relative(root, path), path)
        findings.extend(violations)
        enforced |= template_enforced
    return findings, enforced


def _github_workflow_file(relative: str, path: Path) -> tuple[list[Finding], bool]:
    text = path.read_text(encoding="utf-8")
    try:
        workflow = yaml.safe_load(text)
    except yaml.YAMLError as error:
        return [Finding(relative, 1, "yaml", str(error))], False
    findings: list[Finding] = []
    enforced = False
    for job in workflow.get("jobs", {}).values():
        if isinstance(job, dict):
            violations, template_enforced = _github_job_findings(relative, job)
            findings.extend(violations)
            enforced |= template_enforced
    return findings, enforced


def _github_job_findings(relative: str, job: dict[str, Any]) -> tuple[list[Finding], bool]:
    steps = [step for step in job.get("steps", []) if isinstance(step, dict)]
    run_steps = [str(step.get("run", "")) for step in steps]
    template_indexes = _trusted_template_indexes(run_steps)
    validation_indexes = _steps_with_command(run_steps, "bash scripts/validate-repository.sh")
    findings = [
        *_workflow_action_findings(relative, job, steps),
        *_template_bootstrap_findings(relative, run_steps),
        *_trusted_workspace_findings(relative, run_steps, template_indexes, validation_indexes),
    ]
    if validation_indexes:
        findings.extend(_validation_step_findings(relative, steps, min(validation_indexes)))
    return findings, bool(template_indexes)


def _workflow_action_findings(relative: str, job: dict[str, Any], steps: list[dict[str, Any]]) -> Iterable[Finding]:
    references = [job.get("uses"), *(step.get("uses") for step in steps)]
    for reference in references:
        action = str(reference or "")
        message = _action_pin_error(action)
        if message:
            yield Finding(relative, 1, "action-pin", message)


def _action_pin_error(action: str) -> str:
    if not action or action.startswith("./"):
        return ""
    if action.startswith("docker://"):
        return _container_pin_error(action)
    if not _action_commit_pinned(action):
        return f"third-party action must use a full lowercase commit SHA: {action!r}"
    return ""


def _container_pin_error(action: str) -> str:
    if CONTAINER_ACTION_RE.fullmatch(action):
        return ""
    return f"container action must use a full lowercase sha256 digest: {action!r}"


def _action_commit_pinned(action: str) -> bool:
    _, separator, revision = action.rpartition("@")
    return action.count("@") == 1 and bool(separator) and ACTION_COMMIT_RE.fullmatch(revision) is not None


def _template_bootstrap_findings(relative: str, run_steps: list[str]) -> Iterable[Finding]:
    fragments = (
        f"bootstrap_base={PR_TEMPLATE_BOOTSTRAP_BASE}",
        '${{ github.event.pull_request.base.sha }}" != "$bootstrap_base',
    )
    for command in run_steps:
        if "validator=.github/scripts/validate_pr_template_body.py" in command and not _includes_all(
            command, fragments
        ):
            yield Finding(
                relative,
                1,
                "pr-template-bootstrap",
                "candidate validator fallback must be bound to the approved bootstrap base",
            )


def _includes_all(command: str, fragments: tuple[str, ...]) -> bool:
    return all(fragment in command for fragment in fragments)


def _trusted_template_indexes(run_steps: list[str]) -> list[int]:
    fragments = (
        "trusted-base/.github/scripts/validate_pr_template_body.py",
        'gh api "repos/$GITHUB_REPOSITORY/pulls/$PR_NUMBER"',
        '--body-file "$body_file"',
    )
    return [index for index, command in enumerate(run_steps) if _includes_all(command, fragments)]


def _steps_with_command(run_steps: list[str], fragment: str) -> list[int]:
    return [index for index, command in enumerate(run_steps) if fragment in command]


def _trusted_workspace_findings(
    relative: str, run_steps: list[str], template_indexes: list[int], validation_indexes: list[int]
) -> Iterable[Finding]:
    if not template_indexes:
        return
    cleanup = _steps_with_command(run_steps, "rm -rf -- trusted-base")
    if not _cleanup_is_ordered(cleanup, template_indexes, validation_indexes):
        yield Finding(
            relative,
            1,
            "ci-workspace",
            "trusted-base must be removed after PR-template validation and before same-job repository validation",
        )


def _cleanup_is_ordered(cleanup: list[int], template: list[int], validation: list[int]) -> bool:
    if not cleanup or min(cleanup) < min(template):
        return False
    return not validation or min(cleanup) <= min(validation)


def _validation_step_findings(
    relative: str, steps: list[dict[str, Any]], first_validation_index: int
) -> Iterable[Finding]:
    preceding = steps[:first_validation_index]
    if not _mise_installed(preceding):
        yield Finding(
            relative,
            1,
            "ci-tooling",
            f"{MISE_ACTION} must install Python, uv, Ruff, and Vale before repository validation",
        )
    if not _credentials_disabled(preceding):
        yield Finding(
            relative, 1, "ci-checkout", "head checkout must set persist-credentials: false before repository validation"
        )


def _mise_installed(steps: list[dict[str, Any]]) -> bool:
    return any(step.get("uses") == MISE_ACTION and _installs_required_tools(step.get("with", {})) for step in steps)


def _installs_required_tools(options: dict[str, Any]) -> bool:
    if options.get("install", True) is False:
        return False
    return "install_args" not in options or {"python", "uv", "ruff", "vale"} <= set(
        str(options["install_args"]).split()
    )


def _credentials_disabled(steps: list[dict[str, Any]]) -> bool:
    checkouts = [step for step in steps if _is_head_checkout(step)]
    return bool(checkouts) and all(step.get("with", {}).get("persist-credentials") is False for step in checkouts)


def _is_head_checkout(step: dict[str, Any]) -> bool:
    return str(step.get("uses", "")).startswith("actions/checkout@") and not step.get("with", {}).get("path")
