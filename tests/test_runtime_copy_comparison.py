from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_lifecycle_contracts import _bind_plan_id, _entry, _planned_payload, _reject_model_and_registry

from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import RuntimeCopyComparison
from skills_sdk.models.lifecycle import InstallPlan, RuntimeFile, RuntimeLock
from tests.installed_observed_calibration_smoke import _fixture_list, _fixture_mapping

REVISION = "a" * 40


def _package(parent: Path, description: str = "Inspect a bounded example.") -> Path:
    """Create a minimal valid package beneath the selected parent."""
    root = parent / "example"
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(f"---\nname: example\ndescription: {description}\n---\n\n# Example\n")
    return root


def test_real_cli_matches_identical_copies_without_writes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify identical copies pass without changing the runtime entrypoint."""
    source = _package(tmp_path / "source")
    runtime = _package(tmp_path / "runtime")
    before = (runtime / "SKILL.md").stat()
    assert main(["compare-copy", str(source), str(runtime), "--source-revision", REVISION]) == 0
    assert "compare-copy: pass" in capsys.readouterr().out
    after = (runtime / "SKILL.md").stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)


def test_compare_copy_json_is_typed_and_versioned(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = _package(tmp_path / "source")
    runtime = _package(tmp_path / "runtime")
    assert main(["compare-copy", str(source), str(runtime), "--source-revision", REVISION, "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == "runtime-copy-comparison/v1"
    assert payload["status"] == "pass"
    assert payload["different_paths"] == []
    SchemaRegistry().validate("runtime-copy-comparison.v1", payload)
    payload["different_paths"] = ["SKILL.md"]
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("runtime-copy-comparison.v1", payload)


@pytest.mark.parametrize("paths", [("../other",), ("/absolute",), ("guide.md", "guide.md"), ("z.md", "a.md")])
def test_comparison_paths_are_portable_sorted_and_unique(tmp_path: Path, paths: tuple[str, ...]) -> None:
    source = _package(tmp_path / "source")
    runtime = _package(tmp_path / "runtime")
    from skills_sdk.validation import validate_skill_package

    source_result = validate_skill_package(source, source_revision=REVISION)
    runtime_result = validate_skill_package(runtime, source_revision=REVISION)
    with pytest.raises((ValidationError, ValueError)):
        RuntimeCopyComparison(status="drift", source=source_result, runtime=runtime_result, different_paths=paths)


def test_recursive_metadata_becomes_comparison_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from skills_sdk.validation import candidate_evidence

    source = _package(tmp_path / "source")
    runtime = _package(tmp_path / "runtime")
    monkeypatch.setattr(
        candidate_evidence, "validate_skill_package", lambda *_args, **_kwargs: (_ for _ in ()).throw(RecursionError())
    )
    assert main(["compare-copy", str(source), str(runtime), "--source-revision", REVISION, "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


@pytest.mark.parametrize("change", ["content", "extra", "missing"])
def test_real_cli_detects_all_file_differences(tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str) -> None:
    """Verify changed, extra, and missing files all produce drift."""
    source = _package(tmp_path / "source")
    runtime = _package(tmp_path / "runtime")
    (source / "guide.md").write_text("Expected content\n")
    if change == "content":
        (runtime / "guide.md").write_text("Different content\n")
    elif change == "extra":
        (runtime / "guide.md").write_text("Expected content\n")
        (runtime / "extra.md").write_text("Unexpected file\n")
    assert main(["compare-copy", str(source), str(runtime), "--source-revision", REVISION]) == 2
    output = capsys.readouterr().out
    assert "compare-copy: drift" in output
    assert "different:" in output


@pytest.mark.parametrize("invalid", ["metadata", "symlink", "revision"])
def test_real_cli_does_not_call_invalid_sources_a_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], invalid: str
) -> None:
    """Verify invalid metadata, paths, and revisions produce a blocker."""
    source = _package(tmp_path / "source")
    runtime = _package(tmp_path / "runtime")
    _alter_copy_input(source, runtime, invalid)
    revision = "not-a-revision" if invalid == "revision" else REVISION
    assert main(["compare-copy", str(source), str(runtime), "--source-revision", revision]) == 2
    assert "compare-copy: blocked" in capsys.readouterr().out


def _alter_copy_input(source: Path, runtime: Path, invalid: str) -> None:
    if invalid == "metadata":
        for root in (source, runtime):
            (root / "SKILL.md").write_text("---\nname: example\nunknown: value\n---\n")
    elif invalid == "symlink":
        (runtime / "guide.md").symlink_to(source / "SKILL.md")


@pytest.mark.parametrize(
    "paths",
    [
        ("SKILL.md", "skill.md"),
        ("assets/café.txt", "assets/cafe\u0301.txt"),
        ("assets/a.txt", "Assets/b.txt"),
    ],
)
def test_runtime_contracts_reject_portable_restore_collisions(paths: tuple[str, ...]) -> None:
    entry_payload = _entry().model_dump(mode="json")
    template = entry_payload["files"][0]
    entry_payload["files"] = [{**template, "path": path} for path in paths]
    lock_payload = {"schema_version": "runtime-lock/v1", "entries": [entry_payload]}

    _reject_model_and_registry(RuntimeLock, "runtime-lock.v1", lock_payload, "paths collide on portable restore")
    plan_payload = _planned_payload()
    plan_payload["proposed_entry"] = entry_payload
    _bind_plan_id(plan_payload)
    _reject_model_and_registry(InstallPlan, "install-plan.v1", plan_payload, "paths collide on portable restore")


def test_runtime_file_rejects_reserved_restore_component() -> None:
    with pytest.raises(ValidationError, match="reserved device component"):
        RuntimeFile(path="assets/CON.txt", sha256="c" * 64)


def test_runtime_lock_rejects_forged_file_inventory_across_model_and_registry() -> None:
    payload = RuntimeLock(entries=(_entry(),)).model_dump(mode="json")
    payload["entries"][0]["files"][0]["sha256"] = "f" * 64

    _reject_model_and_registry(RuntimeLock, "runtime-lock.v1", payload, "candidate digest must match runtime files")
    plan_payload = _planned_payload()
    _fixture_mapping(_fixture_list(_fixture_mapping(plan_payload["proposed_entry"])["files"])[0])["sha256"] = "f" * 64
    _bind_plan_id(plan_payload)
    _reject_model_and_registry(
        InstallPlan, "install-plan.v1", plan_payload, "candidate digest must match runtime files"
    )
