"""Installed whole-plugin API/CLI acceptance, rejection and recovery proof."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import skills_sdk
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.models import PluginQualityRequest, PluginQualityResult

PLUGIN_DIRECTORY = "plugin"
REQUEST_FILE = "request.json"
ASSESSMENTS_FILE = "assessments.json"
PRESENTATION_FILE = "presentation.json"
RECEIPT_SCHEMA = "plugin-quality.v1"
EXPECTED_MODEL_MODULE = "skills_sdk.models.plugin_quality"


@dataclass(frozen=True)
class QualityInputs:
    """Supplied evidence shared by the preparation process and installed check."""

    request: dict[str, object]
    assessments: dict[str, object]
    presentation: dict[str, object]

    @classmethod
    def load(cls, root: Path) -> QualityInputs:
        """Read the same prepared JSON fixture used by the console invocation."""
        return cls(
            request=_read_json(root / REQUEST_FILE),
            assessments=_read_json(root / ASSESSMENTS_FILE),
            presentation=_read_json(root / PRESENTATION_FILE),
        )

    def write(self, root: Path) -> None:
        """Write the exact fixture filenames consumed by the installed routes."""
        payloads = (
            (REQUEST_FILE, self.request),
            (ASSESSMENTS_FILE, self.assessments),
            (PRESENTATION_FILE, self.presentation),
        )
        for name, payload in payloads:
            (root / name).write_text(json.dumps(payload), encoding="utf-8")


def _read_json(path: Path) -> dict[str, object]:
    """Deserialize one prepared fixture without importing source test helpers."""
    return json.loads(path.read_text())


def prepare(root: Path) -> None:
    """Prepare synthetic fixtures outside the installed interpreter."""
    from test_plugin_quality import _plugin

    root.mkdir()
    _plugin_root, request, assessments, presentation = _plugin(root)
    QualityInputs(request, assessments, presentation).write(root)


def _check_installed_provenance() -> None:
    """Verify the wheel and its public model facade supplied the runtime imports."""
    installed = Path(skills_sdk.__file__).resolve()
    assert "site-packages" in str(installed)
    assert "pytest" not in sys.modules
    assert PluginQualityRequest.__module__ == EXPECTED_MODEL_MODULE
    assert PluginQualityResult.__module__ == EXPECTED_MODEL_MODULE


def _cli_command(root: Path) -> list[str]:
    """Construct the installed console invocation for the base evidence bundle."""
    executable = Path(sys.executable).with_name("skills-sdk.exe" if sys.platform == "win32" else "skills-sdk")
    return [
        str(executable),
        "check-plugin-quality",
        str(root / PLUGIN_DIRECTORY),
        "--request",
        str(root / REQUEST_FILE),
        "--assessments",
        str(root / ASSESSMENTS_FILE),
        "--json",
        "--robot",
    ]


def _run_cli(root: Path, base: list[str], *, supplied: bool) -> dict[str, object]:
    """Run the matching console probe with or without presentation evidence."""
    command = [*base, "--presentation-request", str(root / PRESENTATION_FILE)] if supplied else base
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    assert not result.stderr, result.stderr
    assert result.returncode == (0 if supplied else 2)
    return json.loads(result.stdout)


def _run_api(root: Path, inputs: QualityInputs, *, supplied: bool) -> PluginQualityResult:
    """Run the public installed API with the same controlled inputs as the CLI."""
    return asyncio.run(
        check_plugin_quality(
            root / PLUGIN_DIRECTORY,
            inputs.request,
            assessments=inputs.assessments,
            presentation_request=inputs.presentation if supplied else None,
        )
    )


def _check_receipt(api: PluginQualityResult, cli: dict[str, object]) -> None:
    """Require exact API/CLI agreement, schema conformance, and absence of authority."""
    assert cli == api.model_dump(mode="json")
    SchemaRegistry().validate(RECEIPT_SCHEMA, cli)
    assert cli["release_ready"] is cli["mutation_performed"] is False


def _check_presentation_recovery(root: Path, inputs: QualityInputs) -> None:
    """Check omission blocks the workflow and resupplying approval restores it."""
    command = _cli_command(root)
    for supplied, expected in (
        (False, "blocked"),
        (True, "local_checks_passed"),
        (False, "blocked"),
        (True, "local_checks_passed"),
    ):
        api = _run_api(root, inputs, supplied=supplied)
        assert api.status == expected
        _check_receipt(api, _run_cli(root, command, supplied=supplied))


def check(root: Path) -> None:
    """Run public installed services without importing checkout fixtures or pytest."""
    _check_installed_provenance()
    inputs = QualityInputs.load(root)
    _check_presentation_recovery(root, inputs)
    assert not any("agent_skills" in name or "skills_foundry" in name for name in sys.modules)
    print("installed whole-plugin quality API/CLI acceptance, rejection and recovery: pass")


if __name__ == "__main__":
    mode, directory = sys.argv[1:]
    if mode == "--prepare":
        prepare(Path(directory).resolve())
    elif mode == "--check":
        check(Path(directory).resolve())
    else:
        raise ValueError("select --prepare or --check")
