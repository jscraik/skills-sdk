"""Check public Python interfaces and portable repository dependency boundaries."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.check_repository_standards import PYTHON_ROOTS, _iter_files, _python_findings


def test_public_annotation_and_dependency_findings_are_typed(tmp_path: Path) -> None:
    source = tmp_path / "src" / "skills_sdk" / "core" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("from skills_sdk.cli import main\n\ndef public(value):\n    return value\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)
    codes = {finding.code for finding in findings}

    assert codes == {"dependency-direction", "public-typing"}


@pytest.mark.parametrize(
    "target",
    ["skills_sdk.providers", "skills_sdk.adapters", "skills_sdk.host_adapters"],
)
def test_core_rejects_provider_and_host_adapter_imports(tmp_path: Path, target: str) -> None:
    source = tmp_path / "src" / "skills_sdk" / "core" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text(f"import {target}\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("dependency-direction", 1)]


def test_function_local_forbidden_import_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "src" / "skills_sdk" / "core" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("def local() -> None:\n    import skills_sdk.providers\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("dependency-direction", 2)]


def test_relative_forbidden_import_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "src" / "skills_sdk" / "core" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("from ..providers import client\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("dependency-direction", 1)]


@pytest.mark.parametrize(
    "statement",
    ["from skills_sdk import cli\n", "from .. import providers\n"],
)
def test_package_level_forbidden_import_alias_is_rejected(tmp_path: Path, statement: str) -> None:
    source = tmp_path / "src" / "skills_sdk" / "core" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text(statement, encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("dependency-direction", 1)]


def test_lower_layer_rejects_bare_root_sdk_import(tmp_path: Path) -> None:
    source = tmp_path / "src" / "skills_sdk" / "core" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("import skills_sdk\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("dependency-direction", 1)]


def test_validation_layer_rejects_bare_root_sdk_import(tmp_path: Path) -> None:
    source = tmp_path / "src" / "skills_sdk" / "validation" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("import skills_sdk\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("dependency-direction", 1)]


def test_python_roots_include_github_validation_scripts(tmp_path: Path) -> None:
    source = tmp_path / ".github" / "scripts" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("value: int = 1  # type:" + " ignore\n", encoding="utf-8")

    paths = list(_iter_files(tmp_path, PYTHON_ROOTS, (".py",)))

    assert source in paths
    assert [(finding.code, finding.line) for finding in _python_findings(tmp_path, source)] == [
        ("suppression", 1),
    ]


def test_python_roots_include_tracked_examples(tmp_path: Path) -> None:
    source = tmp_path / "examples" / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text("value: int = 1  # type:" + " ignore\n", encoding="utf-8")

    paths = list(_iter_files(tmp_path, PYTHON_ROOTS, (".py",)))

    assert source in paths
    assert [(finding.code, finding.line) for finding in _python_findings(tmp_path, source)] == [
        ("suppression", 1),
    ]


@pytest.mark.parametrize(
    "layer", ["core", "models", "validation", "intake", "packaging", "distribution", "lifecycle", "evaluation"]
)
@pytest.mark.parametrize(
    "statement",
    [
        "import skills_sdk.host_adapters",
        "import skills_sdk.host_adapters.client",
        "from skills_sdk import host_adapters",
        "from ..host_adapters import client",
        "from .. import host_adapters",
    ],
)
def test_portable_layers_reject_host_adapter_imports(tmp_path: Path, layer: str, statement: str) -> None:
    source = tmp_path / "src" / "skills_sdk" / layer / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text(f"{statement}\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)

    assert [(finding.code, finding.line) for finding in findings] == [("dependency-direction", 1)]


@pytest.mark.parametrize(
    "layer", ["core", "models", "validation", "intake", "packaging", "distribution", "lifecycle", "evaluation"]
)
@pytest.mark.parametrize("target", ["skills_sdk.core.errors", "skills_sdk.host_adapters_extra"])
def test_portable_layers_allow_core_and_distinct_namespaces(tmp_path: Path, layer: str, target: str) -> None:
    source = tmp_path / "src" / "skills_sdk" / layer / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text(f"import {target}\n", encoding="utf-8")

    assert [finding.code for finding in _python_findings(tmp_path, source)] == []


@pytest.mark.parametrize("layer", ["core", "models", "validation"])
@pytest.mark.parametrize(
    "statement",
    [
        "from skills_sdk import build_skill_package as build",
        "from .. import build_skill_package",
        "from skills_sdk import core",
        "from skills_sdk.core.errors import ContractError",
    ],
)
def test_lower_layers_use_owning_modules(tmp_path: Path, layer: str, statement: str) -> None:
    source = tmp_path / "src" / "skills_sdk" / layer / "fixture.py"
    source.parent.mkdir(parents=True)
    source.write_text(statement + "\n", encoding="utf-8")

    findings = _python_findings(tmp_path, source)
    expected = [] if statement.startswith("from skills_sdk.core.") else ["dependency-direction"]
    assert [finding.code for finding in findings] == expected
