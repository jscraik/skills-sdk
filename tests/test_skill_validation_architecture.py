from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

SDK_ROOT = Path(__file__).resolve().parents[1] / "src" / "skills_sdk"
REPOSITORY_ROOT = SDK_ROOT.parents[1]
FORBIDDEN_PREFIXES = ("ask", "tessl", "codex")
TRUST_PREFIX = 'MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- '


def _quick_start_commands(markdown: str) -> list[str]:
    """Return non-empty commands from every Quick Start Bash block."""
    quick_start = markdown.split("## Quick start", 1)[1].split("## ", 1)[0]
    commands: list[str] = []
    for fenced_section in quick_start.split("```bash")[1:]:
        bash_block = fenced_section.split("```", 1)[0]
        commands.extend(line for line in bash_block.splitlines() if line)
    return commands


def _assert_checkout_trust_prefixes(markdown: str) -> None:
    """Assert that every quick-start command uses the checkout trust prefix."""
    commands = _quick_start_commands(markdown)
    assert commands
    assert all(command.startswith(TRUST_PREFIX) for command in commands)


def _source_imports(root: Path) -> Iterator[tuple[Path, ast.Import | ast.ImportFrom]]:
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.as_posix())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                yield path.relative_to(SDK_ROOT), node


def _imported_modules(node: ast.Import | ast.ImportFrom) -> tuple[str, ...]:
    if isinstance(node, ast.Import):
        return tuple(alias.name for alias in node.names)
    return (node.module,) if node.module else ()


def _transitional_host(name: str) -> bool:
    return name in FORBIDDEN_PREFIXES or name.startswith(tuple(f"{prefix}." for prefix in FORBIDDEN_PREFIXES))


def test_portable_sdk_does_not_import_transitional_or_provider_hosts() -> None:
    """Keep portable SDK modules independent of transitional provider hosts."""
    violations = [
        f"{path}:{node.lineno}:{name}"
        for path, node in _source_imports(SDK_ROOT)
        for name in _imported_modules(node)
        if _transitional_host(name)
    ]
    assert violations == []


def _imports_packaging(node: ast.Import | ast.ImportFrom) -> bool:
    if isinstance(node, ast.ImportFrom):
        return node.module == "skills_sdk.packaging"
    return any(
        name == "skills_sdk.packaging" or name.startswith("skills_sdk.packaging.") for name in _imported_modules(node)
    )


def test_validation_service_does_not_depend_on_packaging_service() -> None:
    """Keep the validation service independent of the packaging service."""
    violations = [
        f"{path}:{node.lineno}" for path, node in _source_imports(SDK_ROOT / "validation") if _imports_packaging(node)
    ]
    assert violations == []


_DISCOVERY_SCRIPT = """
import sys
from skills_sdk.cli.main import main
from skills_sdk.cli.routes import DISCOVERY_ONLY_EXIT
for route in ('inventory', 'package', 'project'):
    assert main([route]) == DISCOVERY_ONLY_EXIT
assert 'skills_sdk.host.entrypoint' not in sys.modules
"""


def _python_script(script: str, *, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=timeout, check=False)


def test_reserved_cli_routes_do_not_load_host_mutation_adapter() -> None:
    """Verify discovery-only CLI routes fail closed without importing host mutation."""
    result = _python_script(_DISCOVERY_SCRIPT, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_validation_public_import_does_not_depend_on_packaging_import_order() -> None:
    result = _python_script("from skills_sdk.validation import validate_skill_package")
    assert result.returncode == 0, result.stderr


def test_packaging_public_import_does_not_depend_on_validation_import_order() -> None:
    result = _python_script("from skills_sdk.packaging import build_skill_package, harden_skill_package")
    assert result.returncode == 0, result.stderr


def test_pull_request_template_scopes_mise_to_the_checkout() -> None:
    """Require pull-request guidance to scope mise to the checkout."""
    template = (REPOSITORY_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")
    readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
    cli = (REPOSITORY_ROOT / "docs/cli.md").read_text(encoding="utf-8")
    assert "From the checkout root:" in readme
    assert "Run commands from the repository checkout root" in template
    assert "Run the checkout-scoped commands below from the repository checkout root" in cli
    assert (
        'MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen '
        "pytest tests/test_python_shape.py -q"
    ) in template


def test_checkout_scoped_documented_commands_use_the_trusted_config_and_execute() -> None:
    """Require documented commands to trust the checkout and execute."""
    readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
    cli = (REPOSITORY_ROOT / "docs/cli.md").read_text(encoding="utf-8")
    _assert_checkout_trust_prefixes(readme)
    prompt_commands = _documented_prompt_commands(cli)
    assert len(prompt_commands) == 4
    assert all(command.startswith(TRUST_PREFIX) for command in prompt_commands)
    version_command = next(
        command for command in _quick_start_commands(readme) if command.endswith("skills-sdk --version")
    )
    completed = _run_documented_version_command(version_command)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip()


def _documented_prompt_commands(cli: str) -> list[str]:
    translations = cli.split("## Prompt translations", 1)[1]
    return [command for command in translations.split("`")[1::2] if "mise exec" in command]


@pytest.mark.parametrize("command", ["uv sync --frozen", "uv run --frozen skills-sdk validate --help"])
def test_quick_start_detects_missing_trust_prefix(command: str) -> None:
    readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
    broken = readme.replace(TRUST_PREFIX + command, command, 1)
    with pytest.raises(AssertionError):
        _assert_checkout_trust_prefixes(broken)


def _run_documented_version_command(command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", command],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


_MISE_DOCUMENTATION = (
    ".github/PULL_REQUEST_TEMPLATE.md",
    "AGENTS.md",
    "ARCHITECTURE.md",
    "CODESTYLE.md",
    "CONTRIBUTING.md",
    "README.md",
    "SUPPORT.md",
    "GLOSSARY.md",
    "docs/agent-entrypoint.md",
    "docs/api.md",
    "docs/cli.md",
    "docs/standards.md",
)


def test_documented_mise_commands_stop_parent_config_discovery() -> None:
    """Keep every checkout-scoped command isolated from parent mise config."""
    for relative in _MISE_DOCUMENTATION:
        for line in (REPOSITORY_ROOT / relative).read_text(encoding="utf-8").splitlines():
            if "MISE_TRUSTED_CONFIG_PATHS=" in line:
                assert 'MISE_CEILING_PATHS="$PWD/.."' in line


def test_documented_cli_placeholders_are_shell_safe() -> None:
    placeholder = re.compile(r"(?<![\"'])<[a-z0-9-]+>(?![\"'])")
    for relative in ("README.md", "GLOSSARY.md", "docs/cli.md", "docs/scenario-quality.md"):
        for line in (REPOSITORY_ROOT / relative).read_text(encoding="utf-8").splitlines():
            if "skills-sdk" in line or "--source-revision" in line:
                assert placeholder.search(line) is None, f"{relative}: unquoted shell placeholder: {line}"


def _published_bash_function(name: str) -> str:
    """Extract the named Bash function from the published CLI guide."""
    document = (REPOSITORY_ROOT / "docs/cli.md").read_text(encoding="utf-8")
    start = document.index(name + "() {")
    return document[start : document.index("\n}", start) + 2]


def _proof_shell(tmp_path: Path, script: str) -> subprocess.CompletedProcess[str]:
    """Run a repository-owned proof snippet in the disposable test directory."""
    return subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


def test_documented_check_propagates_result_rejection(tmp_path: Path) -> None:
    """Require the published check helper to retain result-validation failures."""
    helper = _published_bash_function("check")
    for show_status in (1, 0):
        script = (
            'SNAP="$PWD"; OUT="$PWD"\n'
            "measure() { echo stable; }\nrun() { return 0; }\n"
            + f"show() {{ return {show_status}; }}\n"
            + helper
            + "\ncheck probe 0 evidence\n"
        )
        result = _proof_shell(tmp_path, script)
        assert result.returncode == show_status, result.stdout + result.stderr


_INVENTORY_MUTATION_PROBE = """
before="$(inventory)" || exit 1
printf changed > "$PKG/source.txt"
after="$(inventory)" || exit 1
[ "$before" != "$after" ] && echo MUTATION_DETECTED
"""


def test_documented_inventory_rejects_failed_sort_and_detects_mutation(tmp_path: Path) -> None:
    """Reject failed sorting while retaining real package-mutation detection."""
    (tmp_path / "package").mkdir()
    source = tmp_path / "package/source.txt"
    source.write_text("before", encoding="utf-8")
    setup = 'WORK="$PWD"; PKG="$PWD/package"\n' + _published_bash_function("inventory")
    rejected = _proof_shell(tmp_path, setup + "\nsort() { return 19; }\ninventory\n")
    assert rejected.returncode != 0, rejected.stdout + rejected.stderr
    valid = _proof_shell(tmp_path, setup + _INVENTORY_MUTATION_PROBE)
    assert valid.returncode == 0, valid.stderr
    assert "MUTATION_DETECTED" in valid.stdout


def test_documented_renewal_requires_expected_blocker(tmp_path: Path) -> None:
    """Permit documented recovery only after the expected blocker exit status."""
    document = (REPOSITORY_ROOT / "docs/cli.md").read_text(encoding="utf-8")
    guard = re.search(r'^if assess stale-v1.*\n\[ "\$STALE_STATUS".*$', document, re.MULTILINE)
    assert guard is not None, "renewal call boundary missing"
    for errexit in ("", "set -e\n"):
        for status in (0, 1, 2):
            result = _proof_shell(
                tmp_path,
                errexit + f"assess() {{ return {status}; }}\n" + guard.group() + "\necho RECOVERY_REACHED\n",
            )
            assert result.returncode == (0 if status == 2 else 1), result.stderr
            assert ("RECOVERY_REACHED" in result.stdout) == (status == 2)


def test_discovery_skips_validation_and_evaluation_dependencies() -> None:
    script = (
        _DISCOVERY_SCRIPT
        + """
for name in ('skills_sdk.evaluation', 'skills_sdk.models', 'skills_sdk.providers', 'jsonschema', 'pydantic'):
    assert name not in sys.modules, name
"""
    )
    result = _python_script(script)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("suffix", ["", ".models", ".core", ".validation"])
def test_deferred_exports_match_declared_imports(suffix: str) -> None:
    from importlib import import_module

    package = import_module("skills_sdk" + suffix)
    assert set(package.__all__) <= set(dir(package))
    for name in package.__all__:
        assert getattr(package, name) is not None
    assert package.__file__ is not None
    source = ast.parse(Path(package.__file__).read_text(encoding="utf-8"))
    _check_imports(package, source)


def _check_imports(package: object, source: ast.Module) -> None:
    from importlib import import_module

    for node in ast.walk(source):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("skills_sdk."):
            assert node.module is not None
            _check_aliases(package, import_module(node.module), node.names)


def _check_aliases(package: object, owner: object, names: list[ast.alias]) -> None:
    for item in names:
        assert getattr(package, item.asname or item.name) is getattr(owner, item.name)
