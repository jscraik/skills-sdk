from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_repository_standards import (
    _python_findings,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _run_standards_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/check_repository_standards.py", *arguments],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def test_repository_standards_cli_accepts_current_tree() -> None:
    result = _run_standards_cli()
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(("lines", "status"), [(1, 0), (500, 0), (501, 1)])
@pytest.mark.parametrize("relative", ["src/sample.py", "sample.py", "tools/sample.py"])
def test_repository_standards_cli_enforces_file_size(tmp_path: Path, lines: int, status: int, relative: str) -> None:
    _initialize_standards_fixture(tmp_path)
    source = tmp_path / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("# fixture\n" * lines, encoding="utf-8")
    result = _run_standards_cli("--root", str(tmp_path))
    assert result.returncode == status, result.stdout + result.stderr
    assert (f"{relative}:1: module-size:" in result.stdout) == bool(status)


def test_missing_tracked_python_source_blocks_validation(tmp_path: Path) -> None:
    _initialize_standards_fixture(tmp_path)
    source = tmp_path / "tracked.py"
    source.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.py"], cwd=tmp_path, check=True)
    source.unlink()
    result = _run_standards_cli("--root", str(tmp_path))
    assert result.returncode == 1
    assert "tracked.py:1: source-coverage:" in result.stdout


def test_standards_cli_rejects_sdk_facade_and_accepts_repair(tmp_path: Path) -> None:
    _initialize_standards_fixture(tmp_path)
    relative = "src/skills_sdk/validation/fixture.py"
    source = tmp_path / relative
    source.parent.mkdir(parents=True)
    source.write_text("from .. import build_skill_package\n", encoding="utf-8")
    rejected = _run_standards_cli("--root", str(tmp_path))
    assert rejected.returncode == 1, rejected.stdout + rejected.stderr
    assert f"{relative}:1: dependency-direction:" in rejected.stdout

    source.write_text("from skills_sdk.core.errors import ContractError\n", encoding="utf-8")
    repaired = _run_standards_cli("--root", str(tmp_path))
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr


def _initialize_standards_fixture(root: Path) -> None:
    _write_instruction_fixture(root)
    for filename in ("pyproject.toml", ".mise.toml", "uv.lock", ".gitignore"):
        shutil.copyfile(REPOSITORY_ROOT / filename, root / filename)
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    subprocess.run(["git", "init", "--quiet"], cwd=root, env=environment, check=True)


def _write_instruction_fixture(root: Path) -> None:
    owners = ("ALGORITHM.md", "ARCHITECTURE.md", "CODESTYLE.md", "CONTRIBUTING.md", "GLOSSARY.md")
    routes = (*owners, "LICENSE", "README.md", "SECURITY.md", ".gitignore")
    for name in routes:
        (root / name).write_text("Fixture\n", encoding="utf-8")
    conduct = "https://github.com/jscraik/.github/blob/main/CODE_OF_CONDUCT.md"
    links = "".join(f"Read [{name}]({name}).\n" for name in (*routes, conduct))
    (root / "AGENTS.md").write_text(links, encoding="utf-8")
    for folder, parent in (("docs", ".."), ("scripts", ".."), ("src/skills_sdk", "../..")):
        (root / folder).mkdir(parents=True)
        (root / folder / "AGENTS.md").write_text(f"Follow [parent]({parent}/AGENTS.md).\n", encoding="utf-8")


@pytest.mark.parametrize("relative", ["AGENTS.md", "docs/AGENTS.md", "scripts/AGENTS.md", "src/skills_sdk/AGENTS.md"])
def test_required_guides_and_inherited_directories(tmp_path: Path, relative: str) -> None:
    _initialize_standards_fixture(tmp_path)
    (tmp_path / "tests" / "fixtures").mkdir(parents=True)
    guide = tmp_path / relative
    saved = guide.read_text(encoding="utf-8")
    guide.unlink()
    result = _run_standards_cli("--root", str(tmp_path))
    assert result.returncode == 1
    assert f"{relative}:1: missing-instructions:" in result.stdout
    guide.write_text(saved, encoding="utf-8")
    repaired = _run_standards_cli("--root", str(tmp_path))
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr


@pytest.mark.parametrize(
    ("relative", "target", "wrong"),
    [
        ("AGENTS.md", "ALGORITHM.md", "README.md"),
        ("AGENTS.md", "https://github.com/jscraik/.github/blob/main/CODE_OF_CONDUCT.md", "LICENSE"),
        ("scripts/AGENTS.md", "../AGENTS.md", "../docs/AGENTS.md"),
        ("src/skills_sdk/AGENTS.md", "../../AGENTS.md", "../../scripts/AGENTS.md"),
    ],
)
def test_required_routes_ignore_examples_and_reject_wrong_owners(
    tmp_path: Path, relative: str, target: str, wrong: str
) -> None:
    _initialize_standards_fixture(tmp_path)
    guide = tmp_path / relative
    saved = guide.read_text(encoding="utf-8")
    broken = saved.replace(f"({target})", f"({wrong})") + f"`[example]({target})`\n<!-- [hidden]({target}) -->\n"
    guide.write_text(broken, encoding="utf-8")
    result = _run_standards_cli("--root", str(tmp_path))
    assert result.returncode == 1
    assert f"{relative}:1: missing-route: link to {target}" in result.stdout
    guide.write_text(saved, encoding="utf-8")
    repaired = _run_standards_cli("--root", str(tmp_path))
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr


def test_repository_standards_cli_ignores_local_python_cache(tmp_path: Path) -> None:
    _initialize_standards_fixture(tmp_path)
    cache = tmp_path / ".venv"
    cache.mkdir()
    (cache / "sample.py").write_text("x = 1\n", encoding="utf-8")
    result = _run_standards_cli("--root", str(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(("line_count", "passes"), [(0, True), (149, True), (500, True), (501, False)])
def test_python_module_size_bounds(tmp_path: Path, line_count: int, passes: bool) -> None:
    source = tmp_path / "sample.py"
    source.write_text("# fixture\n" * line_count, encoding="utf-8")

    assert [finding.code for finding in _python_findings(tmp_path, source)] == ([] if passes else ["module-size"])


def test_non_newline_unicode_characters_do_not_inflate_file_size(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text("# fixture" + "\u2028" * 500, encoding="utf-8")

    assert _python_findings(tmp_path, source) == []


@pytest.mark.parametrize(("branches", "expected"), [(4, []), (5, ["function-complexity"])])
def test_lambda_complexity_bound(tmp_path: Path, branches: int, expected: list[str]) -> None:
    source = tmp_path / "sample.py"
    conditions = " and ".join(["value"] * (branches + 1))
    source.write_text(f"predicate = lambda value: {conditions}\n", encoding="utf-8")

    assert [finding.code for finding in _python_findings(tmp_path, source)] == expected


@pytest.mark.parametrize(("lines", "expected"), [(15, []), (16, ["function-size"])])
def test_lambda_size_bound(tmp_path: Path, lines: int, expected: list[str]) -> None:
    source = tmp_path / "sample.py"
    expression = "predicate = lambda value: (\n" + "\n" * (lines - 2) + "    value)\n"
    source.write_text(expression, encoding="utf-8")

    assert [finding.code for finding in _python_findings(tmp_path, source)] == expected


@pytest.mark.parametrize("signature", ["def public", "def _private", "async def _private"])
@pytest.mark.parametrize(("lines", "passes"), [(15, True), (16, False)])
def test_python_function_size_bound(tmp_path: Path, signature: str, lines: int, passes: bool) -> None:
    source = tmp_path / "sample.py"
    content = f"{signature}() -> None:\n" + "    pass\n" * (lines - 1)
    source.write_text(content, encoding="utf-8")

    assert [finding.code for finding in _python_findings(tmp_path, source)] == ([] if passes else ["function-size"])


@pytest.mark.parametrize(("depth", "passes"), [(3, True), (4, False)])
def test_python_nesting_depth_bound(tmp_path: Path, depth: int, passes: bool) -> None:
    source = tmp_path / "sample.py"
    blocks = ["    " * level + "if value:\n" for level in range(1, depth + 1)]
    content = "def nested(value: bool) -> None:\n" + "".join(blocks) + "    " * (depth + 1) + "pass\n"
    source.write_text(content, encoding="utf-8")

    assert [finding.code for finding in _python_findings(tmp_path, source)] == ([] if passes else ["function-depth"])


@pytest.mark.parametrize(("extra_condition", "passes"), [("", True), (" and value", False)])
def test_python_complexity_bound(tmp_path: Path, extra_condition: str, passes: bool) -> None:
    source = tmp_path / "sample.py"
    content = (
        f"def branches(value: bool) -> int:\n    if value{extra_condition}:\n        return 0\n"
        "    elif not value:\n        return 1\n"
        "    elif value is False:\n        return 2\n"
        "    elif value is True:\n        return 3\n"
        "    return 4\n"
    )
    source.write_text(content, encoding="utf-8")

    codes = [finding.code for finding in _python_findings(tmp_path, source)]
    assert codes == ([] if passes else ["function-complexity"])


def test_suppression_comment_is_rejected_without_baseline_exceptions(tmp_path: Path) -> None:
    source = tmp_path / "tests" / "fixture.py"
    source.parent.mkdir()
    source.write_text("value: int = 'invalid'  # type:" + " ignore\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("suppression", 1)]


@pytest.mark.parametrize(
    "source_text",
    [
        "import typing\n@typing.no_type_check\ndef checked(value: int) -> int:\n    return value\n",
        "from typing import no_type_check\n@no_type_check\ndef checked(value: int) -> int:\n    return value\n",
        "from typing import no_type_check as unchecked\n"
        "@unchecked\n"
        "def checked(value: int) -> int:\n"
        "    return value\n",
    ],
)
def test_no_type_check_decorator_is_rejected(tmp_path: Path, source_text: str) -> None:
    source = tmp_path / "tests" / "fixture.py"
    source.parent.mkdir()
    source.write_text(source_text, encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert any(finding.code == "suppression" and finding.line == 3 for finding in findings)


@pytest.mark.parametrize(
    "directive",
    ["# mypy: ignore-errors\n", "# mypy: disable-error-code=assignment\n"],
)
def test_mypy_file_level_suppression_is_rejected(tmp_path: Path, directive: str) -> None:
    source = tmp_path / "tests" / "fixture.py"
    source.parent.mkdir()
    source.write_text(f"{directive}value: int = 'invalid'\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("suppression", 1)]


def test_tuple_containing_broad_exception_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "tests" / "fixture.py"
    source.parent.mkdir()
    source.write_text(
        "try:\n    value = 1\nexcept (ValueError, Exception):\n    value = 2\n",
        encoding="utf-8",
    )

    findings = _python_findings(tmp_path, source)

    assert any(finding.code == "broad-except" for finding in findings)


@pytest.mark.parametrize(
    "source_text",
    [
        "import builtins\ntry:\n    pass\nexcept builtins.Exception:\n    pass\n",
        "import builtins as core\ntry:\n    pass\nexcept core.BaseException:\n    pass\n",
        "from builtins import Exception as Failure\ntry:\n    pass\nexcept Failure:\n    pass\n",
    ],
)
def test_qualified_or_aliased_broad_exception_is_rejected(tmp_path: Path, source_text: str) -> None:
    source = tmp_path / "tests" / "fixture.py"
    source.parent.mkdir()
    source.write_text(source_text, encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert any(finding.code == "broad-except" and finding.line == 4 for finding in findings)


@pytest.mark.parametrize(
    "source_text",
    [
        "import pytest\n\n@pytest.mark.xfail\ndef test_contract() -> None:\n    assert False\n",
        "import pytest as pt\n\n@pt.mark.xfail()\ndef test_contract() -> None:\n    assert False\n",
        "from pytest import mark as checks\n\n@checks.xfail\ndef test_contract() -> None:\n    assert False\n",
    ],
)
def test_pytest_xfail_decorators_are_rejected(tmp_path: Path, source_text: str) -> None:
    source = tmp_path / "tests" / "fixture.py"
    source.parent.mkdir()
    source.write_text(source_text, encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert any(finding.code == "suppression" and "xfail" in finding.message for finding in findings)


def test_malformed_indentation_is_a_typed_tokenize_finding(tmp_path: Path) -> None:
    source = tmp_path / "tests" / "fixture.py"
    source.parent.mkdir()
    source.write_text("if True:\n    value = 1\n  value = 2\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert any(finding.code == "tokenize" for finding in findings)


@pytest.mark.parametrize(
    ("signature", "expected"),
    [
        ("a: int, b: int, /, c: int, *, d: int, e: int", []),
        ("a: int, b: int, /, c: int, *, d: int, e: int, f: int", ["public-parameters"]),
        ("a: int, /, *values: int, **options: str", []),
        ("a: int, /, *values, **options", ["public-typing", "public-typing"]),
    ],
)
def test_python_shape_counts_and_checks_all_parameter_kinds(
    tmp_path: Path, signature: str, expected: list[str]
) -> None:
    source = tmp_path / "shape.py"
    source.write_text(f"def run({signature}) -> None:\n    pass\n" + "\n" * 148, encoding="utf-8")
    assert [finding.code for finding in _python_findings(tmp_path, source)] == expected


def test_standards_cli_rejects_empty_handler_and_accepts_repair(tmp_path: Path) -> None:
    _initialize_standards_fixture(tmp_path)
    source = tmp_path / "probe.py"
    prefix = "try:\n    int('invalid')\nexcept ValueError:\n"
    source.write_text(prefix + "    # A comment does not handle the exception.\n    pass\n", encoding="utf-8")
    rejected = _run_standards_cli("--root", str(tmp_path))
    assert rejected.returncode == 1
    assert "probe.py:3: empty-except:" in rejected.stdout

    source.write_text(prefix + "    raise\n", encoding="utf-8")
    repaired = _run_standards_cli("--root", str(tmp_path))
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr


def test_export_requires_dependencies_outside_the_source_tree(tmp_path: Path) -> None:
    _initialize_standards_fixture(tmp_path)
    shutil.rmtree(tmp_path / ".git")
    environment = tmp_path / ".venv"
    environment.mkdir()
    (environment / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (environment / "dependency.py").write_text("broken syntax")
    result = _run_standards_cli("--root", str(tmp_path))
    assert result.returncode == 1 and ".venv:1: source-coverage:" in result.stdout
    assert "dependency.py" not in result.stdout
    shutil.rmtree(environment)
    assert _run_standards_cli("--root", str(tmp_path)).returncode == 0
