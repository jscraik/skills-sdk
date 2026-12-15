"""Run repository-validation phases and trusted hosted classification in fixtures."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from installed_observed_calibration_smoke import _fixture_mapping, _fixture_text
from test_validation_performance import ROOT, _accept_main, _commit_fixture, _fixture_environment, _git, _repository


def test_python_hook_selects_python_files_without_additional_filters() -> None:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text())
    hooks = [hook for repo in config["repos"] for hook in repo["hooks"] if hook["id"] == "skills-sdk-python"]
    (hook,) = hooks
    assert hook["entry"] == "bash scripts/check-python-hook.sh"
    assert hook["types"] == ["python"]
    assert hook.get("pass_filenames", True) is True
    for filters in (config, hook):
        assert not {"files", "exclude", "exclude_types", "types_or"}.intersection(filters)


def test_quality_covers_all_local_hooks_once() -> None:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text())
    hooks = {hook["id"]: hook for repo in config["repos"] for hook in repo["hooks"]}
    script = (ROOT / "scripts/validate-repository.sh").read_text()
    assert set(hooks) == {"staged-whitespace", "skills-sdk-python", "sdk-codestyle"}
    assert "run_timed hooks mise exec -- prek run --all-files staged-whitespace skills-sdk-python" in script
    assert hooks["sdk-codestyle"]["entry"] == "bash scripts/validate-codestyle.sh"
    assert script.count("run_timed codestyle bash scripts/validate-codestyle.sh") == 1
    assert hooks["staged-whitespace"]["entry"] == "git diff --cached --check"
    for name in ("staged-whitespace", "sdk-codestyle"):
        assert hooks[name]["always_run"] is True
        assert hooks[name]["pass_filenames"] is False
        assert hooks[name]["stages"] == ["pre-commit"]


def test_phase_reports_failure_without_running_later_phases(tmp_path: Path) -> None:
    tools = _failing_mise(tmp_path)
    environment = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
    result = _run(["bash", "scripts/validate-repository.sh"], ROOT, environment)
    assert result.returncode == 7
    assert "finish locked-sync status=7 elapsed_seconds=" in result.stdout
    assert "start hooks" not in result.stdout
    assert "start tests" not in result.stdout and "start installed" not in result.stdout


@pytest.mark.parametrize(
    ("argument", "step"),
    [
        ("CPython", "interpreter"),
        ("ty@1.4.0 check --python .venv", "ty"),
        ("pytest --collect-only", "collection"),
        ("tests/test_python_shape.py tests/test_ci_supply_chain.py", "baseline-tests"),
        ("pip-audit@2.10.1", "dependency-audit"),
    ],
)
@pytest.mark.parametrize("external", [False, True])
def test_baseline_propagates_tool_failure(tmp_path: Path, argument: str, step: str, external: bool) -> None:
    tool = tmp_path / "mise"
    tool.write_text('#!/bin/sh\ncase "$*" in *"$FAIL_ON"*) exit 9;; esac\n')
    tool.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "FAIL_ON": argument}
    env.pop("SKILLS_SDK_VALIDATION_DIR", None)
    if external:
        env["SKILLS_SDK_VALIDATION_DIR"] = str(tmp_path)
        env["FAIL_ON"] = argument.replace(".venv", str(tmp_path.resolve() / "venv"))
    result = _run(["bash", "scripts/validate-repository.sh", "baseline"], ROOT, env)
    assert result.returncode == 9, result.stdout + result.stderr
    assert f"finish {step} status=9 " in result.stdout.splitlines()[-1]


def test_full_baseline_stops_when_catalog_collection_fails(tmp_path: Path) -> None:
    tool = tmp_path / "mise"
    tool.write_text(
        '#!/bin/sh\ncase "$*" in *"ci_test_shards.py collect --output $SDK_CI_COLLECTION_DIR") exit 9;; esac\n'
    )
    tool.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    env.update(SDK_CI_SCOPE="full", SDK_CI_COLLECTION_DIR=str(tmp_path / "test-results"))
    result = _run(["bash", "scripts/validate-repository.sh", "baseline"], ROOT, env)
    assert result.returncode == 9
    assert "finish collection status=9 " in result.stdout.splitlines()[-1]


def _failing_mise(root: Path) -> Path:
    tools = root / "bin"
    tools.mkdir()
    mise = tools / "mise"
    mise.write_text("#!/bin/sh\nprintf 'fixture command: %s\\n' \"$*\"\nexit 7\n")
    mise.chmod(0o755)
    return tools


def _run(command: list[str], root: Path, environment: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=root, env=environment, capture_output=True, text=True, check=False)


def test_classifier_cli_accepts_rejects_and_recovers(tmp_path: Path) -> None:
    head = _repository(tmp_path)
    (tmp_path / "README.md").write_text("new guidance\n")
    script = str(ROOT / "scripts/validation_scope.py")
    command = [sys.executable, script, "--base", head, "--head", head]
    _assert_classification(_run(command, tmp_path), "docs")
    source = tmp_path / "runtime.py"
    source.write_text("value = 1\n")
    _assert_classification(_run(command, tmp_path), "full")
    source.unlink()
    _assert_classification(_run(command, tmp_path), "docs")
    invalid = _run([*command[:-1], "missing-head"], tmp_path)
    assert invalid.returncode == 2 and "validation scope blocked" in invalid.stderr


def _assert_classification(result: subprocess.CompletedProcess[str], expected: str) -> None:
    assert result.returncode == 0 and result.stdout.strip() == expected, result.stderr


@pytest.mark.parametrize("argument", ["unknown", "--skip-tests"])
def test_unknown_phase_is_rejected(argument: str) -> None:
    """Verify unsupported phase arguments exit with a usage error."""
    result = subprocess.run(
        ["bash", "scripts/validate-repository.sh", argument], cwd=ROOT, capture_output=True, check=False
    )
    assert result.returncode == 2


def test_parallel_workers_preserve_isolation_and_propagate_failure(tmp_path: Path) -> None:
    source = tmp_path / "test_isolation.py"
    source.write_text(_WORKER_FIXTURE)
    command = [sys.executable, "-m", "pytest", "-n", "4", "--dist", "load", "-q", str(source)]
    passed = _run(command, tmp_path)
    assert passed.returncode == 0 and "8 passed" in passed.stdout
    source.write_text(source.read_text() + "\ndef test_failure():\n    assert False\n")
    failed = _run(command, tmp_path)
    assert failed.returncode == 1 and "1 failed, 8 passed" in failed.stdout
    assert "SDK_ISOLATION_FIXTURE" not in os.environ


_WORKER_FIXTURE = """import os
import pytest
@pytest.mark.parametrize('number', range(8))
def test_isolated(number, tmp_path, monkeypatch):
    assert 'SDK_ISOLATION_FIXTURE' not in os.environ
    monkeypatch.setenv('SDK_ISOLATION_FIXTURE', str(number))
    path = tmp_path / 'same-name.txt'
    assert not path.exists()
    path.write_text(str(number))
    assert path.read_text() == str(number)
"""


def test_hosted_docs_classification_uses_trusted_base_and_pushes_run_full() -> None:
    workflow = (ROOT / ".circleci/config.yml").read_text()
    jobs = yaml.safe_load(workflow)["jobs"]
    assert jobs["tests"]["resource_class"] == "large"
    docs_step = _docs_contract_step(jobs["prepare"]["steps"])
    assert 'if [[ "$SDK_CI_SCOPE" == docs ]]' in docs_step
    contract = (ROOT / "scripts/circleci_pr_contract.sh").read_text()
    assert 'git show "$BASE_SHA:scripts/validation_scope.py"' in contract
    assert "scope=full" in contract
    _assert_full_validation_phases(workflow)


def _docs_contract_step(steps: list[object]) -> str:
    selected = next(_fixture_mapping(step)["run"] for step in steps if _is_docs_contract_step(step))
    return _fixture_text(_fixture_mapping(selected)["command"])


def _is_docs_contract_step(step: object) -> bool:
    return isinstance(step, dict) and step.get("run", {}).get("name") == "Documentation-dependent contract tests"


def _assert_full_validation_phases(workflow: str) -> None:
    assert 'if [[ "$SDK_CI_SCOPE" != docs ]]' in workflow
    for phase in ("quality", "baseline", "tests", "build", "installed", "diff"):
        assert f"bash scripts/validate-repository.sh {phase}" in workflow
    assert "bash scripts/validate-repository.sh docs-tests" in workflow
    wrapper = (ROOT / "scripts/validate-repository.sh").read_text()
    assert 'phase="${1:-all}"' in wrapper and "pytest -n 4 --dist load --durations=25" in wrapper
    assert "tests/test_public_repository_boundary.py tests/test_skill_validation_architecture.py" in wrapper


def _hosted_classification(root: Path, runner: Path, base: str, head: str) -> subprocess.CompletedProcess[str]:
    command = (ROOT / "scripts/circleci_pr_contract.sh").read_text()
    assert "git checkout --detach refs/ci/pr-merge" in command
    fragment = command[command.index('if [[ -f "$classifier" ]]; then') : command.index('echo "scope=$scope"')]
    runner.mkdir()
    classifier = runner / "trusted-classifier.py"
    shutil.copyfile(ROOT / "scripts/validation_scope.py", classifier)
    environment = _hosted_environment(runner, classifier, base, head)
    return _run(["bash", "-euo", "pipefail", "-c", fragment + 'printf "%s\\n" "$scope"'], root, environment)


def _hosted_environment(runner: Path, classifier: Path, base: str, head: str) -> dict[str, str]:
    return {
        **_fixture_environment(),
        "RUNNER_TEMP": str(runner),
        "classifier": str(classifier),
        "BASE_SHA": base,
        "HEAD_SHA": head,
    }


@pytest.mark.parametrize("state", ["committed", "staged", "working-tree", "clean", "bad-base"])
def test_diff_phase_checks_committed_staged_and_working_tree_changes(
    tmp_path: Path, state: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = _repository(tmp_path)
    _set_inherited_diff_environment(tmp_path, monkeypatch)
    _set_fixture_diff_state(tmp_path, state)
    environment = {**_fixture_environment(), "SDK_CI_BASE_SHA": "missing" if state == "bad-base" else base}
    result = _run_diff(tmp_path, environment)
    assert (result.returncode == 0) is (state == "clean"), result.stdout + result.stderr


def _set_inherited_diff_environment(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inherited = root / "caller-bootstrap"
    inherited.write_text("export SDK_CI_BASE_SHA=unrelated-caller-revision\n")
    monkeypatch.setenv("BASH_ENV", str(inherited))
    monkeypatch.setenv("SDK_CI_BASE_SHA", "unrelated-caller-revision")


def _set_fixture_diff_state(root: Path, state: str) -> None:
    if state in {"clean", "bad-base"}:
        return
    (root / "README.md").write_text("trailing whitespace  \n")
    if state != "working-tree":
        _git(root, "add", ".")
    if state == "committed":
        _git(root, "-c", "commit.gpgsign=false", "commit", "-m", "fixture whitespace")


def _run_diff(root: Path, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _run(["bash", str(ROOT / "scripts/validate-repository.sh"), "diff"], root, environment)


@pytest.mark.parametrize("case", ["main-clean", "main-damage", "root-clean", "root-damage", "parent-clean"])
def test_diff_default_comparisons_cover_main_pushes_and_root_commits(tmp_path: Path, case: str) -> None:
    _repository(tmp_path)
    _prepare_diff_history(tmp_path, case)
    environment = _fixture_environment()
    environment["CIRCLE_BRANCH"] = "main" if case.startswith("main") else "fixture"
    result = _run_diff(tmp_path, environment)
    assert (result.returncode == 0) is not case.endswith("damage"), result.stdout + result.stderr


def _prepare_diff_history(root: Path, case: str) -> None:
    if case.endswith("damage"):
        (root / "README.md").write_text("trailing whitespace  \n")
        _git(root, "add", ".")
        _git(root, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
    if not case.startswith("root"):
        (root / "next.md").write_text("clean final commit\n")
        _commit_fixture(root, "fixture clean tip")


def test_hosted_merge_validation_rejects_semantic_base_drift_and_recovers(tmp_path: Path) -> None:
    root, runner = tmp_path / "checkout", tmp_path / "runner"
    root.mkdir()
    head = _fixture_runtime_head(root)
    command = [sys.executable, "-m", "pytest", "-q", "test_runtime.py"]
    assert _run(command, root).returncode == 0
    base, merge = _merge_advanced_base(root)
    _assert_classification(_hosted_classification(root, runner, base, head), "full")
    assert _git(root, "rev-parse", "HEAD") == merge
    assert _fixture_worktree_count(root) == 1
    assert _run(command, root).returncode == 1
    _write_runtime_assertion(root, 22)
    assert _run(command, root).returncode == 0


def _fixture_runtime_head(root: Path) -> str:
    _repository(root)
    (root / "runtime.py").write_text("VALUE = 1\n")
    _commit_fixture(root, "fixture runtime")
    _git(root, "checkout", "-b", "fixture-base")
    _git(root, "checkout", "-b", "fixture-head")
    _write_runtime_assertion(root, 1)
    return _commit_fixture(root, "fixture head")


def _write_runtime_assertion(root: Path, value: int) -> None:
    (root / "test_runtime.py").write_text(
        f"from runtime import VALUE\ndef test_value():\n    assert VALUE == {value}\n"
    )


def _merge_advanced_base(root: Path) -> tuple[str, str]:
    _git(root, "checkout", "fixture-base")
    (root / "runtime.py").write_text("VALUE = 22\n")
    base = _commit_fixture(root, "fixture advanced base")
    _accept_main(root, base)
    _git(root, "-c", "commit.gpgsign=false", "merge", "--no-edit", "fixture-head")
    return base, _git(root, "rev-parse", "HEAD")


def _fixture_worktree_count(root: Path) -> int:
    rows = _git(root, "worktree", "list", "--porcelain").splitlines()
    return sum(line.startswith("worktree ") for line in rows)


def test_hosted_head_classification_keeps_docs_route_and_blocks_wrong_identity(tmp_path: Path) -> None:
    root = tmp_path / "checkout"
    root.mkdir()
    base = _repository(root)
    (root / "README.md").write_text("# Updated prose\n")
    head = _commit_fixture(root, "fixture prose")
    _assert_classification(_hosted_classification(root, tmp_path / "accepted", base, head), "docs")
    blocked = _hosted_classification(root, tmp_path / "blocked", base, "missing-head")
    assert blocked.returncode != 0 and not blocked.stdout.strip()
    _assert_classification(_hosted_classification(root, tmp_path / "recovered", base, head), "docs")
    assert _git(root, "rev-parse", "HEAD") == head


def test_docs_wrapper_runs_real_quality_rejects_source_and_recovers(tmp_path: Path) -> None:
    """Exercise the reduced route in a disposable copy."""
    fixture = _prepare_docs_checkout(tmp_path)
    _assert_docs_source_transitions(fixture)
    _assert_docs_contract_recovery(fixture)


@dataclass(frozen=True, slots=True)
class _DocsCheckout:
    root: Path
    base: str
    environment: dict[str, str]

    def run(self) -> subprocess.CompletedProcess[str]:
        command = ["bash", "scripts/validate-docs.sh", "--base", self.base, "--head", self.base]
        return _run(command, self.root, self.environment)


def _prepare_docs_checkout(root: Path) -> _DocsCheckout:
    _copy_checkout_files(root)
    _repository(root)
    shutil.copyfile(ROOT / "README.md", root / "README.md")
    base = _commit_fixture(root, "fixture tooling")
    _accept_main(root, base)
    environment = _docs_fixture_environment(root)
    sync = _run(["mise", "exec", "--", "uv", "sync", "--frozen"], root, environment)
    assert sync.returncode == 0, sync.stderr
    prose = root / "README.md"
    prose.write_text(prose.read_text() + "\nDocumentation fixture clarification.\n")
    return _DocsCheckout(root, base, environment)


def _copy_checkout_files(root: Path) -> None:
    for source in _checkout_files():
        destination = root / source.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def _checkout_files() -> Iterator[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        env=_fixture_environment(),
        capture_output=True,
        check=True,
    )
    for raw in listed.stdout.split(b"\0"):
        if not raw:
            continue
        source = ROOT / os.fsdecode(raw)
        if source.exists() or source.is_symlink():
            yield source


def _docs_fixture_environment(root: Path) -> dict[str, str]:
    environment = {
        **_fixture_environment(),
        "UV_OFFLINE": "1",
        "MISE_STATE_DIR": str(root / ".tmp" / "mise-state"),
        "MISE_CEILING_PATHS": str(root.parent),
        "MISE_TRUSTED_CONFIG_PATHS": str(root / ".mise.toml"),
    }
    environment.pop("UV_PROJECT_ENVIRONMENT", None)
    environment.pop("SKILLS_SDK_VALIDATION_DIR", None)
    return environment


def _assert_docs_source_transitions(fixture: _DocsCheckout) -> None:
    source = fixture.root / "fixture_runtime.py"
    _assert_docs_phase_result(fixture.run(), executable=False)
    source.write_text("value = 1\n")
    _assert_docs_phase_result(fixture.run(), executable=True)
    source.unlink()
    _assert_docs_phase_result(fixture.run(), executable=False)


def _assert_docs_phase_result(result: subprocess.CompletedProcess[str], *, executable: bool) -> None:
    assert result.returncode == (2 if executable else 0), result.stdout + result.stderr
    assert "validation: start tests" not in result.stdout and "validation: start installed" not in result.stdout
    if not executable:
        assert "validation: finish codestyle status=0" in result.stdout
        assert "validation: finish docs-tests status=0" in result.stdout


def _assert_docs_contract_recovery(fixture: _DocsCheckout) -> None:
    prose = fixture.root / "README.md"
    valid = prose.read_text()
    prose.write_text(valid.replace("From the checkout root:", "At the checkout root:"))
    broken = fixture.run()
    assert broken.returncode != 0, "documentation route concealed a failed README contract"
    assert "validation: finish docs-tests status=1" in broken.stdout
    assert "validation: start diff" not in broken.stdout
    prose.write_text(valid)
    recovered = fixture.run()
    assert recovered.returncode == 0, recovered.stdout + recovered.stderr


@pytest.mark.parametrize("in_tree", [True, False])
def test_validation_environment_rejects_unsafe_output(tmp_path: Path, in_tree: bool) -> None:
    workspace = tmp_path
    if in_tree:
        workspace = ROOT
    else:
        (workspace / "venv").symlink_to(ROOT, target_is_directory=True)
    environment = {**os.environ, "SKILLS_SDK_VALIDATION_DIR": str(workspace)}
    result = _run(["bash", "scripts/validation-environment.sh"], ROOT, environment)
    assert result.returncode == 2
    assert "outside the checkout" in result.stderr or "must not be a symlink" in result.stderr


def test_missing_extensionless_script_blocks_adoption(tmp_path: Path) -> None:
    tool = tmp_path / "run"
    tool.write_text("#!/usr/bin/env bash\ntrue\n")
    command = ["bash", str(ROOT / "scripts/adoption.sh"), "shell"]
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "run"], cwd=tmp_path, check=True)
    tool.unlink()
    missing = _run(command, tmp_path)
    assert missing.returncode == 1 and "Missing or unreadable tracked file: run" in missing.stderr
    tool.write_text("#!/usr/bin/env bash\nif\n")
    assert _run(command, tmp_path).returncode != 0
    tool.write_text("#!/usr/bin/env bash\ntrue\n")
    assert _run(command, tmp_path).returncode == 0


def test_sync_uses_managed_uv(tmp_path: Path) -> None:
    tools = _failing_mise(tmp_path)
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
    result = _run(["bash", "scripts/foundation-tools.sh", "sync"], ROOT, env)
    assert result.returncode == 7
    assert "exec -- uv sync --locked --extra images" in result.stdout


@pytest.mark.parametrize("external", [False, True])
def test_docs_phase_report_location(tmp_path: Path, external: bool) -> None:
    tools = _failing_mise(tmp_path)
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
    env.pop("SKILLS_SDK_VALIDATION_DIR", None)
    if external:
        env["SKILLS_SDK_VALIDATION_DIR"] = str(tmp_path)
    result = _run(["bash", "scripts/validate-repository.sh", "docs-tests"], ROOT, env)
    report = tmp_path.resolve() / "results/docs.xml" if external else Path("test-results/docs.xml")
    assert result.returncode == 7
    assert f"--junitxml={report}" in result.stdout
