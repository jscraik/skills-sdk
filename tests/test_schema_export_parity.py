"""Keep generated contracts, packaged resources and lazy exports in sync."""

import ast
from collections.abc import Mapping
from importlib import import_module
from pathlib import Path

import pytest

from skills_sdk import models
from skills_sdk.core import schema_models

ROOT = Path(__file__).resolve().parents[1]
SUFFIX = ".schema.json"
MANUAL = {
    "receipt-base.v1",
    "package-identity.v1",
    "blocker.v1",
    "pr-sweep-recurring-findings.v1",
    "pr-sweep-validation.v1",
}
# docs/api.md defines standalone wire shapes. Native judge settings belong to the provider.
STANDALONE = {
    "package-candidate.v1",
    "skill-identity.v1",
    "plugin-identity.v1",
    "package-source.v1",
    "package-owner.v1",
    "intake-decision.v1",
    "normalized-package.v1",
    "codex-native-judge-parameters.v1",
}
STRUCTURAL = {"package-inventory.v1", "package-inventory-set.v1"} | (MANUAL - {"pr-sweep-validation.v1"})
MODULE_ONLY = {"local-check.v1", "managed-plugin-report.v1", "plugin-build.v1", "plugin-hardening.v1"}


def test_schema_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    entries = import_module("generate_schemas")._SCHEMA_MODELS
    generated = {filename.removesuffix(SUFFIX): model for model, filename in entries}
    assert len(generated) == len(entries), "duplicate schema generation target"
    resources = {p.name.removesuffix(SUFFIX) for p in (ROOT / "src/skills_sdk/schemas").glob(f"*{SUFFIX}")}
    assert resources - generated.keys() == MANUAL
    assert generated.keys() <= resources
    assert resources - schema_models.SCHEMA_NAMES == STANDALONE
    assert resources >= schema_models.SCHEMA_NAMES
    assert set(schema_models._MODEL_BINDINGS) == schema_models.SCHEMA_NAMES - STRUCTURAL
    assert STRUCTURAL <= schema_models.SCHEMA_NAMES
    _check_models(generated)


def _check_models(generated: Mapping[str, type[object]]) -> None:
    exported = {name for name, model in generated.items() if model.__name__ in models.__all__}
    assert generated.keys() - exported == MODULE_ONLY
    _check_bindings(generated, exported)


def _check_bindings(generated: Mapping[str, type[object]], exported: set[str]) -> None:
    for name, model in generated.items():
        if name in schema_models._MODEL_BINDINGS:
            assert schema_models.schema_model(name) is model, name
        if name in exported:
            assert getattr(models, model.__name__) is model, name


@pytest.mark.parametrize("module", ["skills_sdk", "skills_sdk.models", "skills_sdk.core", "skills_sdk.validation"])
def test_lazy_export_inventory(module: str) -> None:
    package = import_module(module)
    names = set(package.__all__)
    assert len(names) == len(package.__all__)
    owners = set(package._MODULES)
    assert package.__file__ is not None
    declared = _declared_imports(Path(package.__file__))
    assert owners <= names
    for name in owners:
        assert getattr(package, name) is getattr(import_module(package._MODULES[name]), name)
    if module == "skills_sdk":
        assert names == declared | owners | {"__version__"}
    else:
        assert names == owners == declared


def _declared_imports(source: Path) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update(_sdk_names(node))
    return names - {"_MODULES"}


def _sdk_names(node: ast.ImportFrom) -> set[str]:
    if not (node.module or "").startswith("skills_sdk."):
        return set()
    return {alias.asname or alias.name for alias in node.names}
