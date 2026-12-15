"""Regression tests for repository tool and workflow configuration standards."""

from __future__ import annotations

import shutil
import tomllib
from pathlib import Path

import pytest
from mypy import api as mypy_api

from scripts.repository_config_standards import (
    REQUIRED_MYPY_FILES,
    _config_findings,
    _tool_pin_findings,
    _tooling_suppression_findings,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _copy_config(root: Path) -> None:
    for relative in ("pyproject.toml", ".mise.toml", "uv.lock", ".gitignore"):
        shutil.copyfile(REPOSITORY_ROOT / relative, root / relative)


def test_validation_wrappers_use_repository_pinned_mise_toolchain() -> None:
    for relative in ("scripts/validate-codestyle.sh", "scripts/validate-repository.sh"):
        script = (REPOSITORY_ROOT / relative).read_text(encoding="utf-8")
        assert 'MISE_TRUSTED_CONFIG_PATHS="$repo_root/.mise.toml"' in script
        assert 'MISE_CEILING_PATHS="$repo_root/.."' in script
        assert "mise exec -- uv run --frozen " in script
        assert not any(line.startswith("uv ") for line in script.splitlines())
    codestyle = (REPOSITORY_ROOT / "scripts/validate-codestyle.sh").read_text(encoding="utf-8")
    assert "git ls-files -- '*.md' '*.mdx' '*.adoc' '*.rst'" in codestyle
    assert "vale --config .vale.ini ." not in codestyle


def test_tooling_suppression_configuration_is_rejected() -> None:
    pyproject = {
        "tool": {
            "ruff": {"lint": {"per-file-ignores": {"tests/*.py": ["S101"]}}},
            "mypy": {"disable_error_code": ["assignment"], "files": list(REQUIRED_MYPY_FILES)},
        }
    }

    findings = _tooling_suppression_findings(pyproject)

    assert [finding.code for finding in findings] == ["tool-suppression", "tool-suppression"]


DRIFTED_PYPROJECT = {
    "build-system": {"requires": ["uv_build==0.13.15"]},
    "project": {"requires-python": ">=3.12,<3.13"},
    "dependency-groups": {
        "dev": [
            "mypy==2.4.1",
            "pytest==9.2.0",
            "ruff==0.15.21",
            "types-jsonschema==4.26.0.20261006",
            "types-pyyaml==6.0.12.20261206",
        ]
    },
}

DRIFTED_MISE = {"tools": {"python": "3.12.16", "uv": "0.13.15", "ruff": "0.17.7", "vale": "3.18.0"}}

DRIFTED_LOCK = {
    "package": [
        {"name": "mypy", "version": "2.4.1"},
        {"name": "pytest", "version": "9.2.0"},
        {"name": "ruff", "version": "0.15.21"},
        {"name": "types-jsonschema", "version": "4.26.0.20261006"},
        {"name": "types-pyyaml", "version": "6.0.12.20261206"},
    ]
}


def test_tool_pin_drift_is_rejected() -> None:

    findings = _tool_pin_findings(DRIFTED_PYPROJECT, DRIFTED_MISE, DRIFTED_LOCK)

    assert any(finding.code == "tool-pin" for finding in findings)
    assert any("vale" in finding.message for finding in findings)
    assert any(finding.code == "lock-pin" for finding in findings)


@pytest.mark.parametrize(("uv_version", "rejected"), [("0.13.15", False), ("0.13.13", True), ("0.11.3", True)])
def test_uv_cli_security_pin_is_enforced(uv_version: str, rejected: bool) -> None:
    pyproject = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    mise = tomllib.loads((REPOSITORY_ROOT / ".mise.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((REPOSITORY_ROOT / "uv.lock").read_text(encoding="utf-8"))
    mise["tools"]["uv"] = uv_version

    findings = _tool_pin_findings(pyproject, mise, lock)

    assert any(finding.message == "uv must be pinned to 0.13.15" for finding in findings) is rejected
    assert pyproject["build-system"]["requires"] == ["uv_build==0.13.15"]


WORKFLOW_WITHOUT_MISE = (
    "jobs:\n"
    "  validate:\n"
    "    steps:\n"
    "      - uses: actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09\n"
    "      - run: bash scripts/validate-repository.sh\n"
)


def test_ci_rejects_repository_validation_without_mise_vale_bootstrap(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "validate.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(WORKFLOW_WITHOUT_MISE, encoding="utf-8")
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [
        ("ci-tooling", ".github/workflows/validate.yml"),
        ("ci-checkout", ".github/workflows/validate.yml"),
    ]


@pytest.mark.parametrize(
    "action",
    (
        "actions/checkout@v5",
        "actions/checkout@main",
        "actions/checkout",
        "actions/checkout@${{ github.sha }}",
        "actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c0",
        "actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c090",
        "actions/checkout@FBC6F3992D24B796D5A048FF273F7FCC4A7B6C09",
        "actions/checkout@v5@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09",
        "docker://example.invalid/tool:latest",
        "docker://example.invalid/tool",
        "docker://example.invalid/tool@sha256:0123456789abcdef",
        "docker://example.invalid/tool@sha256:0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF",
        "docker://example.invalid/tool@sha512:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    ),
)
def test_ci_rejects_third_party_actions_without_full_commit_sha(tmp_path: Path, action: str) -> None:
    workflow = tmp_path / ".github" / "workflows" / "fixture.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(f"jobs:\n  audit:\n    steps:\n      - uses: {action}\n", encoding="utf-8")
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [("action-pin", ".github/workflows/fixture.yml")]


def test_ci_rejects_reusable_workflow_without_full_commit_sha(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "fixture.yaml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n  delegated:\n    uses: example/actions/.github/workflows/check.yml@main\n",
        encoding="utf-8",
    )
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [("action-pin", ".github/workflows/fixture.yaml")]


WORKFLOW_WITH_PINNED_ACTIONS = (
    "jobs:\n"
    "  delegated:\n"
    "    uses: example/actions/.github/workflows/check.yml@"
    "0123456789abcdef0123456789abcdef01234567\n"
    "  audit:\n"
    "    steps:\n"
    "      - uses: actions/checkout/fetch-depth@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09\n"
    "      - uses: ./actions/local\n"
    "      - uses: docker://example.invalid/tool@sha256:"
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n"
)


def test_ci_accepts_full_sha_local_and_digest_bound_container_actions(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "fixture.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(WORKFLOW_WITH_PINNED_ACTIONS, encoding="utf-8")
    _copy_config(tmp_path)

    assert _config_findings(tmp_path) == []


def test_ci_rejects_unenforced_pr_template_contract(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "validate.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("jobs: {}\n", encoding="utf-8")
    template = tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md"
    template.write_text("# Pull request\n\n## Summary\n", encoding="utf-8")
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [("pr-template", ".github/workflows")]


def test_ci_fetches_live_pr_body_for_template_validation() -> None:
    workflow = (REPOSITORY_ROOT / "scripts/circleci_pr_contract.sh").read_text(encoding="utf-8")
    assert "GITHUB_PERSONAL_ACCESS_TOKEN" not in workflow
    assert '"https://api.github.com/repos/$repo/pulls/$PR_NUMBER"' in workflow
    assert '--body-file "$body_file"' in workflow
    assert "for attempt in 1 2 3 4" in workflow
    assert "github.event.pull_request.body" not in workflow
    assert 'git show "$BASE_SHA:.github/scripts/validate_pr_template_body.py"' in workflow
    assert 'git show "$BASE_SHA:.github/PULL_REQUEST_TEMPLATE.md"' in workflow


WORKFLOW_WITHOUT_TRUSTED_BASE_CLEANUP = (
    "jobs:\n"
    "  validate:\n"
    "    steps:\n"
    "      - uses: actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09\n"
    "        with:\n"
    "          persist-credentials: false\n"
    "      - run: |\n"
    "          body_file=$RUNNER_TEMP/pr-body.md\n"
    '          gh api "repos/$GITHUB_REPOSITORY/pulls/$PR_NUMBER" --jq .body > "$body_file"\n'
    "          python3 trusted-base/.github/scripts/validate_pr_template_body.py "
    '--body-file "$body_file"\n'
    "      - uses: jdx/mise-action@c2a87611a18de5b3828c5652fe268e992400cb5c\n"
    "        with:\n"
    '          install_args: "python uv ruff vale"\n'
    "      - run: bash scripts/validate-repository.sh\n"
)


def test_ci_rejects_trusted_base_left_in_validation_workspace(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "validate.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(WORKFLOW_WITHOUT_TRUSTED_BASE_CLEANUP, encoding="utf-8")
    (tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md").write_text("# Pull request\n", encoding="utf-8")
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [
        ("ci-workspace", ".github/workflows/validate.yml")
    ]


TEMPLATE_JOB_WITHOUT_CLEANUP = (
    "jobs:\n"
    "  template:\n"
    "    steps:\n"
    "      - run: |\n"
    "          body_file=$RUNNER_TEMP/pr-body.md\n"
    '          gh api "repos/$GITHUB_REPOSITORY/pulls/$PR_NUMBER" --jq .body > "$body_file"\n'
    "          python3 trusted-base/.github/scripts/validate_pr_template_body.py "
    '--body-file "$body_file"\n'
)


def test_ci_rejects_trusted_base_left_by_template_only_job(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "validate.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(TEMPLATE_JOB_WITHOUT_CLEANUP, encoding="utf-8")
    (tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md").write_text("# Pull request\n", encoding="utf-8")
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [
        ("ci-workspace", ".github/workflows/validate.yml")
    ]


WORKFLOW_WITH_TEMPLATE_ENV_ONLY = (
    "env:\n"
    "  VALIDATOR: trusted-base/.github/scripts/validate_pr_template_body.py\n"
    '  FETCH: gh api "repos/$GITHUB_REPOSITORY/pulls/$PR_NUMBER"\n'
    '  BODY: --body-file "$body_file"\n'
    "jobs: {}\n"
)


def test_ci_does_not_accept_template_contract_fragments_outside_run_steps(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "validate.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(WORKFLOW_WITH_TEMPLATE_ENV_ONLY, encoding="utf-8")
    (tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md").write_text("# Pull request\n", encoding="utf-8")
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert [(finding.code, finding.path) for finding in findings] == [("pr-template", ".github/workflows")]


@pytest.mark.parametrize("addopts", ["-q --ignore=tests/slow", "--deselect tests/test_api.py::test_case", "-k smoke"])
def test_pytest_selection_suppression_is_rejected(addopts: str) -> None:
    pyproject = {
        "tool": {
            "ruff": {"lint": {}},
            "mypy": {"files": list(REQUIRED_MYPY_FILES)},
            "pytest": {"ini_options": {"addopts": addopts}},
        }
    }

    findings = _tooling_suppression_findings(pyproject)

    assert [finding.code for finding in findings] == ["test-selection"]


def test_mypy_discovers_new_modules_in_every_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    shutil.copyfile(REPOSITORY_ROOT / "pyproject.toml", "pyproject.toml")
    modules = [Path("src/skills_sdk/new_source.py"), Path("scripts/new_script.py"), Path("tests/test_new.py")]
    for module in modules:
        module.parent.mkdir(parents=True)
        module.write_text('value: int = "invalid"\n', encoding="utf-8")
    stdout, stderr, status = mypy_api.run([])
    assert status == 1, (stdout, stderr)
    for module in modules:
        assert f"{module}:1: error:" in stdout, (stdout, stderr)
    assert stdout.count("[assignment]") == len(modules)


def test_type_gates_cover_all_python_roots() -> None:
    config = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text())
    assert config["tool"]["mypy"]["files"] == ["src", "scripts", "tests"]
    codestyle = (REPOSITORY_ROOT / "scripts/validate-codestyle.sh").read_text()
    baseline = (REPOSITORY_ROOT / "scripts/validate-repository.sh").read_text()
    assert "mise exec -- uv run --frozen --extra images mypy" in codestyle.splitlines()
    assert '  run_timed ty mise exec -- uv tool run ty@1.4.0 check --python "$sdk_python_env"' in baseline.splitlines()


@pytest.mark.parametrize("omitted", ["src", "scripts", "tests"])
def test_narrowed_mypy_target_set_is_rejected(omitted: str) -> None:
    pyproject = {
        "tool": {"ruff": {"lint": {}}, "mypy": {"files": [root for root in REQUIRED_MYPY_FILES if root != omitted]}}
    }

    findings = _tooling_suppression_findings(pyproject)

    assert [finding.code for finding in findings] == ["mypy-targets"]


def test_ci_rejects_unbound_candidate_validator_bootstrap(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "validate.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n  validate:\n    steps:\n      - run: |\n"
        "          validator=.github/scripts/validate_pr_template_body.py\n",
        encoding="utf-8",
    )
    _copy_config(tmp_path)

    findings = _config_findings(tmp_path)

    assert any(finding.code == "pr-template-bootstrap" for finding in findings)
