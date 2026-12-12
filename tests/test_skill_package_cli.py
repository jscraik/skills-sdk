"""Exercise package CLI exits, result rendering and lightweight discovery."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skills_sdk.cli.main import main

REVISION = "1" * 40


def _skill(root: Path, *, name: str) -> Path:
    root.mkdir()
    (root / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: CLI fixture.\n---\n\n# Fixture\n",
        encoding="utf-8",
    )
    return root


def _run_cli(arguments: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "skills_sdk.cli.main", *arguments],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def _run(command: str, root: Path, *, revision: str = REVISION) -> subprocess.CompletedProcess[str]:
    return _run_cli([command, str(root), "--source-revision", revision, "--json", "--robot"])


def test_validate_and_build_commands_return_structured_success(tmp_path: Path) -> None:
    root = _skill(tmp_path / "fixture-skill", name="fixture-skill")
    original = (root / "SKILL.md").read_bytes()

    validation = _run("validate", root)
    build = _run("build", root)

    assert validation.returncode == 0, validation.stderr
    assert build.returncode == 0, build.stderr
    inspected, receipt = json.loads(validation.stdout), json.loads(build.stdout)
    assert inspected["status"] == "pass" and receipt["status"] == "built"
    assert receipt["candidate"] == inspected["candidate"]
    assert receipt["mutation_performed"] is False
    assert (root / "SKILL.md").read_bytes() == original


def test_validate_and_build_commands_return_typed_blocker_exit(tmp_path: Path) -> None:
    root = _skill(tmp_path / "fixture-skill", name="wrong-name")
    original = (root / "SKILL.md").read_bytes()

    validation = _run("validate", root)
    build = _run("build", root)

    assert validation.returncode == 2
    assert json.loads(validation.stdout)["findings"][0]["code"] == "name_mismatch"
    assert build.returncode == 2
    assert json.loads(build.stdout)["blocker"]["code"] == "name_mismatch"
    assert list(root.iterdir()) == [root / "SKILL.md"]
    assert (root / "SKILL.md").read_bytes() == original


@pytest.mark.parametrize("command", ["validate", "build"])
def test_human_output_includes_blocker_details(tmp_path: Path, command: str) -> None:
    root = _skill(tmp_path / "fixture-skill", name="wrong-name")

    completed = _run_cli([command, str(root), "--source-revision", REVISION])

    assert completed.returncode == 2
    assert "name_mismatch: skill name must match the package directory [SKILL.md]" in completed.stdout


def test_invalid_source_revision_returns_structured_blocker(tmp_path: Path) -> None:
    root = _skill(tmp_path / "fixture-skill", name="fixture-skill")

    completed = _run("validate", root, revision="BAD")

    assert completed.returncode == 2
    payload = json.loads(completed.stdout)
    assert payload["findings"][0]["code"] == "invalid_source_revision"
    assert payload["candidate"] is None


@pytest.mark.parametrize("command", ["validate", "build"])
def test_missing_source_revision_returns_structured_blocker(tmp_path: Path, command: str) -> None:
    root = _skill(tmp_path / "fixture-skill", name="fixture-skill")

    completed = _run_cli([command, str(root), "--json", "--robot"])

    assert completed.returncode == 2
    payload = json.loads(completed.stdout)
    code = payload["findings"][0]["code"] if command == "validate" else payload["blocker"]["code"]
    assert code == "invalid_source_revision"
    assert payload["candidate"] is None


@pytest.mark.parametrize(
    ("arguments", "expected_code"),
    [
        (["--help"], 0),
        (["inventory"], 3),
        (["validate-plugin", "--help"], 0),
        (["eval", "selected-case", "--help"], 0),
    ],
)
def test_reserved_routes_do_not_import_validation_dependencies(
    tmp_path: Path,
    arguments: list[str],
    expected_code: int,
) -> None:
    (tmp_path / "yaml.py").write_text("raise RuntimeError('validation dependency imported')\n", encoding="utf-8")
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join((str(tmp_path), environment.get("PYTHONPATH", "")))

    completed = _run_cli(arguments, env=environment)

    assert completed.returncode == expected_code, completed.stderr
    assert "validation dependency imported" not in completed.stderr


def test_robot_help_describes_the_reserved_no_op_contract() -> None:
    completed = _run_cli(["validate", "--help"])

    assert completed.returncode == 0
    assert "reserve the prompt-free automation contract" in completed.stdout


def test_help_exposes_boundary_only_cli(capsys: pytest.CaptureFixture[str]) -> None:
    """Expose command boundaries without optional contract field details."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    assert "Portable lifecycle contracts" in output
    assert "inventory" in output
    assert "tessl" in output
    assert "candidate_content_sha256" not in output


def test_optional_contract_detail_is_loaded_by_explicit_command_help(capsys: pytest.CaptureFixture[str]) -> None:
    """Load command-specific help only when the caller requests it."""
    with pytest.raises(SystemExit) as exc_info:
        main(["inventory", "--help"])

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    assert "discovery-only" in output
    assert "candidate_content_sha256" not in output


def test_version_is_available(capsys: pytest.CaptureFixture[str]) -> None:
    """Report the SDK version without requiring a package input."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out.strip() == "skills-sdk 0.1.0"
