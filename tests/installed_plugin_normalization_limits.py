"""Exercise installed normalization resource and destination boundaries."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.intake import normalize_standalone_skill_package
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.plugin_normalization import PluginNormalizationMetadata, PluginNormalizationReceipt

SCHEMA = "plugin-normalization.v1"
FILE_LIMIT = 16 * 1024 * 1024


def verify_capture_limit(command: list[str], source: Path, root: Path, baseline_candidate: dict[str, object]) -> None:
    """Prove early intake rejection and recovery to the independently captured valid candidate."""
    oversized = source / "oversized.md"
    oversized.write_bytes(b"x" * (FILE_LIMIT + 1))
    original_digest = _digest(oversized)
    destination = root / "capture-blocked-plugin"
    rejected = _run_capture_probe(command, root, destination, expected_exit=2)
    _check_capture_rejected(rejected, destination)
    assert oversized.stat().st_size == FILE_LIMIT + 1
    assert _digest(oversized) == original_digest, "oversized source bytes changed"
    SchemaRegistry().validate(SCHEMA, rejected)
    oversized.unlink()
    _check_capture_recovery(command, root, baseline_candidate)


def _digest(path: Path) -> bytes:
    """Read the fixture digest without changing its bytes."""
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").digest()


def _run_capture_probe(command: list[str], root: Path, destination: Path, *, expected_exit: int) -> dict[str, object]:
    """Run installed CLI with the probe destination and check its bounded exit status."""
    invocation = list(command)
    invocation[3] = str(destination)
    result = subprocess.run(invocation, cwd=root, capture_output=True, text=True, check=False, timeout=60)
    assert result.returncode == expected_exit, result.stderr + result.stdout
    return json.loads(result.stdout)


def _check_capture_rejected(receipt: dict[str, object], destination: Path) -> None:
    """Check the capture resource blocker occurs before candidate creation."""
    assert receipt["status"] == "blocked" and not receipt["candidate_created"]
    assert _fixture_mapping(receipt["blocker"])["code"] == "package_resource_limit"
    assert _fixture_mapping(receipt["source_intake"])["status"] == "blocked" and not destination.exists()
    assert _fixture_mapping(_fixture_mapping(receipt["source_intake"])["blocker"])["code"] == "package_resource_limit"
    assert receipt["plugin_validation"] is None and receipt["normalized_package"] is None


def _check_capture_recovery(command: list[str], root: Path, baseline_candidate: dict[str, object]) -> None:
    """Verify the recovered plugin binds exactly the previously captured source."""
    recovered = _run_capture_probe(command, root, root / "capture-recovered-plugin", expected_exit=0)
    assert recovered["status"] == "prepared"
    assert _fixture_mapping(recovered["source_intake"])["status"] == "normalized"
    assert _fixture_mapping(recovered["source_intake"])["candidate"] == baseline_candidate
    assert (
        _fixture_mapping(
            _fixture_mapping(_fixture_list(_fixture_mapping(recovered["plugin_validation"])["skills"])[0])["validation"]
        )["candidate"]
        == baseline_candidate
    )
    SchemaRegistry().validate(SCHEMA, recovered)


def verify_normalization_loop(command: list[str], root: Path) -> None:
    """Reject a real destination loop and recover after correcting its parent."""
    parent = root / "loop-parent"
    parent.symlink_to(parent, target_is_directory=True)
    rejected = _check_destination_blocked(command, root, parent, "api-plugin", "cli-plugin")
    assert parent.is_symlink()
    parent.unlink()
    parent.mkdir()
    recovered = _normalization_api(command, parent / "api-plugin")
    assert recovered.status == "prepared"
    assert recovered.source_intake.candidate == rejected.source_intake.candidate
    _normalization_cli(command, root, parent / "cli-plugin", "prepared")


def _check_destination_blocked(
    command: list[str], root: Path, parent: Path, api_name: str, cli_name: str
) -> PluginNormalizationReceipt:
    """Prove the same destination blocker from the API and CLI."""
    rejected = _normalization_api(command, parent / api_name)
    assert rejected.status == "blocked" and not rejected.candidate_created
    assert rejected.blocker is not None and rejected.blocker.code == "candidate_normalization_failed"
    cli = _normalization_cli(command, root, parent / cli_name, "blocked")
    _check_matched_blocker(cli, rejected)
    return rejected


def verify_normalization_file_capacity(command: list[str], root: Path, source: Path) -> None:
    """Reserve the manifest slot, then recover to exactly 1,024 complete plugin files."""
    created = [source / f"capacity-{index:04d}.bin" for index in range(1023)]
    try:
        for path in created:
            path.write_bytes(b"x")
        rejected = _check_file_capacity_rejection(command, root)
        created[-1].unlink()
        _check_file_capacity_recovery(command, root, rejected)
    finally:
        for path in created:
            path.unlink(missing_ok=True)


def _check_file_capacity_rejection(command: list[str], root: Path) -> PluginNormalizationReceipt:
    """Verify API and CLI reject the full source before creating another manifest."""
    rejected = _normalization_api(command, root / "capacity-api-blocked")
    assert rejected.status == "blocked" and not rejected.candidate_created
    assert rejected.blocker is not None and rejected.blocker.code == "standalone_source_capacity_exceeded"
    assert len(rejected.source_intake.validation.files) == 1024
    cli = _normalization_cli(command, root, root / "capacity-cli-blocked", "blocked")
    _check_matched_blocker(cli, rejected)
    assert not any((root / name).exists() for name in ("capacity-api-blocked", "capacity-cli-blocked"))
    return rejected


def _check_matched_blocker(cli: PluginNormalizationReceipt, api: PluginNormalizationReceipt) -> None:
    """Check the CLI rejected candidate creation with the API blocker code."""
    assert api.blocker is not None
    assert not cli.candidate_created and cli.blocker is not None and cli.blocker.code == api.blocker.code


def _check_file_capacity_recovery(command: list[str], root: Path, rejected: PluginNormalizationReceipt) -> None:
    """Verify both entrypoints bind the corrected source within capacity."""
    recovered = _normalization_api(command, root / "capacity-api-recovered")
    assert recovered.status == "prepared" and recovered.plugin_validation is not None
    assert len(recovered.plugin_validation.files) == 1024
    assert recovered.source_intake.candidate != rejected.source_intake.candidate
    assert recovered.plugin_validation.skills[0].validation.candidate == recovered.source_intake.candidate
    cli = _normalization_cli(command, root, root / "capacity-cli-recovered", "prepared")
    assert cli.source_intake.candidate == recovered.source_intake.candidate


def verify_normalization_alias(command: list[str], root: Path, source: Path) -> None:
    """Reject case-insensitive aliases of the source as destination parents."""
    alias = source.with_name(source.name.upper())
    if not alias.exists():
        return
    entrypoint = source / "SKILL.md"
    original = entrypoint.read_bytes()
    nested = source / "alias-nested"
    nested.mkdir()
    _check_alias_destinations(command, root, (alias, alias / nested.name), entrypoint, original)
    nested.rmdir()
    recovered = _normalization_api(command, root / "alias-outside-api")
    assert recovered.status == "prepared"
    _normalization_cli(command, root, root / "alias-outside-cli", "prepared")
    assert entrypoint.read_bytes() == original


def _check_alias_destinations(
    command: list[str], root: Path, parents: tuple[Path, Path], entrypoint: Path, original: bytes
) -> None:
    """Check both alias levels leave source and destination unchanged."""
    for parent in parents:
        _check_destination_blocked(command, root, parent, "alias-api-plugin", "alias-cli-plugin")
        assert not (parent / "alias-api-plugin").exists() and not (parent / "alias-cli-plugin").exists()
        assert entrypoint.read_bytes() == original


def _normalization_api(command: list[str], destination: Path) -> PluginNormalizationReceipt:
    """Call the installed public API with the controlled CLI fixture's identical inputs."""
    return normalize_standalone_skill_package(
        Path(command[2]),
        destination,
        SkillPackageIntakeContext.model_validate_json(Path(command[5]).read_bytes()),
        PluginNormalizationMetadata(name=command[7], version=command[9], description=command[11]),
    )


def _normalization_cli(command: list[str], root: Path, destination: Path, expected: str) -> PluginNormalizationReceipt:
    """Check installed JSON, exit codes and receipt binding without invoking a provider."""
    invocation = list(command)
    invocation[3] = str(destination)
    completed = subprocess.run(invocation, cwd=root, capture_output=True, text=True, check=False)
    assert completed.returncode == (0 if expected == "prepared" else 2), completed.stderr + completed.stdout
    assert not completed.stderr and "Traceback" not in completed.stdout
    receipt = PluginNormalizationReceipt.model_validate_json(completed.stdout)
    assert receipt.status == expected and not receipt.release_ready
    SchemaRegistry().validate(SCHEMA, receipt.model_dump(mode="json"))
    return receipt
