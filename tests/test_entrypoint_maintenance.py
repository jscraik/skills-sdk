from __future__ import annotations

import builtins
import fcntl
import hashlib
import json
import os
import stat
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import pytest

from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import EntrypointMaintenanceBlocker, EntrypointMaintenanceResult, RuntimeCopyComparison


@pytest.fixture(autouse=True)
def isolated_lock_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep each test's lock namespace absent initially and independent of order."""
    from skills_sdk.host import entrypoint

    monkeypatch.setattr(entrypoint, "_LOCK_ROOT", tmp_path / "entrypoint-locks")


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path, list[str]]:
    """Create maintained source, runtime target, backup root, and CLI arguments."""
    source = tmp_path / "source" / "example" / "SKILL.md"
    target = tmp_path / "runtime" / "example" / "SKILL.md"
    backup = tmp_path / "backups"
    for parent in (source.parent, target.parent, backup):
        parent.mkdir(parents=True)
    backup.chmod(0o700)
    source.write_text("---\nname: example\ndescription: Fixed description.\n---\n\n# Example\n")
    target.write_text("---\nname: example\ndescription: Broken: metadata\n---\n\n# Example\n")
    return source, target, backup, _maintenance_arguments(source, target, backup)


def _maintenance_arguments(source: Path, target: Path, backup: Path) -> list[str]:
    return [
        "maintain-entrypoint",
        str(source),
        str(target),
        "--backup-root",
        str(backup),
        "--expected-source",
        hashlib.sha256(source.read_bytes()).hexdigest(),
        "--expected-current",
        hashlib.sha256(target.read_bytes()).hexdigest(),
    ]


def _backup_files(backup: Path) -> list[Path]:
    return [path for path in backup.iterdir() if not path.name.endswith(".lock")]


def test_real_cli_preview_apply_backup_and_idempotence(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()
    neighbor = target.parent / "guide.md"
    neighbor.write_text("Keep this file\n")
    _assert_preview_preserves_files(args, target, before, backup, capsys)
    backups = _assert_applied_repair(args, source, target, backup, before, capsys)
    assert neighbor.read_text() == "Keep this file\n"
    assert main([*args, "--apply"]) == 0
    assert _backup_files(backup) == backups
    assert sorted(path.name for path in target.parent.iterdir()) == ["SKILL.md", "guide.md"]


def _assert_preview_preserves_files(
    args: list[str], target: Path, before: bytes, backup: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(args) == 2
    assert "repairable" in capsys.readouterr().out
    assert target.read_bytes() == before
    assert not _backup_files(backup)


def _assert_applied_repair(
    args: list[str], source: Path, target: Path, backup: Path, before: bytes, capsys: pytest.CaptureFixture[str]
) -> list[Path]:
    assert main([*args, "--apply", "--json"]) == 0
    repaired = json.loads(capsys.readouterr().out)
    assert repaired["backup_name"] is not None
    assert repaired["recovery_name"] is not None
    assert target.read_bytes() == source.read_bytes()
    backups = _backup_files(backup)
    assert len(backups) == 2 and all(path.read_bytes() == before for path in backups)
    return backups


def test_entrypoint_alias_frontmatter_is_blocked_and_recovers(tmp_path: Path) -> None:
    source, target, backup, args = _fixture(tmp_path)
    valid = source.read_bytes()
    target_before = target.read_bytes()
    source.write_text(
        "---\nname: example\ndescription: Safe fixture.\nmetadata: {one: &shared value, two: *shared}\n---\nDo work.\n"
    )
    args[args.index("--expected-source") + 1] = hashlib.sha256(source.read_bytes()).hexdigest()
    assert main([*args, "--apply", "--json"]) == 2
    assert target.read_bytes() == target_before and _backup_files(backup) == []

    source.write_bytes(valid)
    args[args.index("--expected-source") + 1] = hashlib.sha256(valid).hexdigest()
    assert main([*args, "--apply", "--json"]) == 0
    assert target.read_bytes() == valid


@pytest.mark.parametrize("fault", ["source-drift", "target-drift", "malformed", "symlink", "missing"])
def test_real_cli_refuses_unapproved_or_invalid_state(tmp_path: Path, fault: str) -> None:
    source, target, backup, args = _fixture(tmp_path)
    _invalidate_repair(fault, source, target, args)
    before = target.read_bytes() if target.exists() else None
    assert main([*args, "--apply"]) == 2
    assert (target.read_bytes() if target.exists() else None) == before
    assert not _backup_files(backup)


def _invalidate_repair(fault: str, source: Path, target: Path, args: list[str]) -> None:
    if fault == "source-drift":
        source.write_text(source.read_text() + "Changed\n")
    elif fault == "target-drift":
        target.write_text("Active writer's work\n")
    elif fault == "malformed":
        source.write_text("---\nname: example\ndescription: Invalid: YAML\n---\n")
        args[args.index("--expected-source") + 1] = hashlib.sha256(source.read_bytes()).hexdigest()
    else:
        _invalidate_target_path(fault, source, target)


def _invalidate_target_path(fault: str, source: Path, target: Path) -> None:
    target.unlink()
    if fault == "symlink":
        target.symlink_to(source)


def _lock_path(target: Path) -> Path:
    from skills_sdk.host.entrypoint import _LOCK_ROOT, _lock_name

    _LOCK_ROOT.mkdir(mode=0o700)
    target_parent = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return _LOCK_ROOT / _lock_name(target_parent, target.name)
    finally:
        os.close(target_parent)


@contextmanager
def _exclusive_lock(path: Path) -> Generator[None]:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def test_live_advisory_lock_blocks_maintenance(tmp_path: Path) -> None:
    """Verify a live writer blocks while a stale lock pathname remains reusable."""
    _source, target, backup, args = _fixture(tmp_path)
    with _exclusive_lock(_lock_path(target)):
        assert main([*args, "--apply"]) == 2
        assert not _backup_files(backup)
    assert main([*args, "--apply"]) == 0


def test_non_regular_lock_is_rejected_without_blocking(tmp_path: Path) -> None:
    """Verify a FIFO lock path is rejected without waiting for a writer."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO creation is unavailable")
    _source, target, _backup, args = _fixture(tmp_path)
    lock_path = _lock_path(target)
    lock_path.unlink(missing_ok=True)
    os.mkfifo(lock_path)
    try:
        assert main([*args, "--apply", "--json"]) == 2
    finally:
        lock_path.unlink()


def test_lock_namespace_is_independent_of_alias_and_backup_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify target aliases and alternate backup roots serialize one repair."""
    _source, target, _backup, args = _fixture(tmp_path)
    alternate_backup = tmp_path / "alternate-backups"
    alternate_backup.mkdir(mode=0o700)
    monkeypatch.chdir(tmp_path)
    args[2] = str(target.relative_to(tmp_path))
    args[args.index("--backup-root") + 1] = str(alternate_backup)
    with _exclusive_lock(_lock_path(target)):
        assert main([*args, "--apply"]) == 2


def test_lock_root_is_created_private_beneath_shared_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify maintenance creates a private user lock directory beneath a shared root."""
    from skills_sdk.host import entrypoint

    _source, _target, _backup, args = _fixture(tmp_path)
    shared_lock_root = tmp_path / "shared-locks"
    shared_lock_root.mkdir(mode=0o777)
    shared_lock_root.chmod(0o777)
    private_lock_root = shared_lock_root / "skills-sdk-user"
    monkeypatch.setattr(entrypoint, "_LOCK_ROOT", private_lock_root)
    assert main([*args, "--apply", "--json"]) == 0
    assert stat.S_IMODE(private_lock_root.stat().st_mode) == 0o700


def test_existing_lock_root_must_be_private_and_user_owned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify maintenance refuses an existing lock namespace accessible to others."""
    from skills_sdk.host import entrypoint

    _source, target, backup, args = _fixture(tmp_path)
    unsafe_lock_root = tmp_path / "unsafe-locks"
    unsafe_lock_root.mkdir(mode=0o777)
    unsafe_lock_root.chmod(0o777)
    monkeypatch.setattr(entrypoint, "_LOCK_ROOT", unsafe_lock_root)
    assert main([*args, "--apply", "--json"]) == 2
    assert target.read_text().startswith("---\nname: example\ndescription: Broken")
    assert _backup_files(backup) == []


@pytest.mark.parametrize("mode", [0o770, 0o707, 0o1777])
@pytest.mark.parametrize("apply", [False, True])
def test_backup_root_must_not_be_accessible_to_other_users(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: int, apply: bool
) -> None:
    """Verify shared backup namespaces are rejected before runtime bytes are copied."""
    _source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()
    backup.chmod(mode)
    command = [*args, "--json"]
    if apply:
        command.append("--apply")
    assert main(command) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["blocker"]["message"] == ("backup root must be private and owned by the current effective user")
    assert target.read_bytes() == before
    assert _backup_files(backup) == []


def test_backup_root_must_be_owned_by_effective_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify a private directory owned by another user cannot receive recovery state."""
    _source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()
    monkeypatch.setattr(os, "fstat", _foreign_backup_owner(backup))
    _assert_private_backup_blocker(args, capsys)
    assert target.read_bytes() == before
    assert not _backup_files(backup)


def _foreign_backup_owner(backup: Path) -> Callable[[int], os.stat_result]:
    identity = backup.stat().st_dev, backup.stat().st_ino
    real_fstat = os.fstat

    def foreign_owner(descriptor: int) -> os.stat_result:
        observed = real_fstat(descriptor)
        if (observed.st_dev, observed.st_ino) != identity:
            return observed
        values = list(observed)
        values[4] = observed.st_uid + 1
        return os.stat_result(values)

    return foreign_owner


def _assert_private_backup_blocker(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main([*args, "--apply", "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["blocker"]["message"] == "backup root must be private and owned by the current effective user"


def test_backup_root_privacy_is_rechecked_before_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify repair rejects a backup root made shared after preflight validation."""
    _source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()
    _expose_backup_after_validation(monkeypatch)
    _assert_private_backup_blocker(args, capsys)
    assert target.read_bytes() == before
    assert not _backup_files(backup)


def _expose_backup_after_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    from skills_sdk.host import entrypoint

    validate_backup_root = entrypoint._validate_backup_root

    def expose_after_validation(request: entrypoint.EntrypointRequest) -> None:
        validate_backup_root(request)
        request.backup_root.chmod(0o777)

    monkeypatch.setattr(entrypoint, "_validate_backup_root", expose_after_validation)


def test_cross_device_backup_root_is_rejected_before_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _source, target, backup, args = _fixture(tmp_path)
    before = target.read_bytes()
    monkeypatch.setattr(os, "fstat", _cross_device_backup(backup))
    assert main([*args, "--apply", "--json"]) == 2
    assert target.read_bytes() == before


def _cross_device_backup(backup: Path) -> Callable[[int], os.stat_result]:
    inode = backup.stat().st_ino
    real_fstat = os.fstat

    def cross_device(descriptor: int) -> os.stat_result:
        observed = real_fstat(descriptor)
        if observed.st_ino != inode:
            return observed
        values = list(observed)
        values[2] = observed.st_dev + 1
        return os.stat_result(values)

    return cross_device


def test_preview_rejects_non_directory_backup_root(tmp_path: Path) -> None:
    _source, _target, backup, args = _fixture(tmp_path)
    backup.rmdir()
    backup.write_text("not a directory\n")
    assert main(args) == 2
    assert backup.read_text() == "not a directory\n"


@pytest.mark.parametrize("apply", [False, True])
def test_symlink_loop_backup_root_is_a_typed_blocker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], apply: bool
) -> None:
    """Verify a backup-root symlink loop cannot escape the typed CLI boundary."""
    _source, _target, backup, args = _fixture(tmp_path)
    backup.rmdir()
    backup.symlink_to(backup.name)
    command = [*args, "--json"]
    if apply:
        command.append("--apply")
    assert main(command) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


def _without_host_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def guarded_import(
        name: str,
        globals: dict[str, object] | None = None,
        locals: Mapping[str, object] | None = None,
        fromlist: Sequence[str] = (),
        level: int = 0,
    ) -> object:
        if name == "skills_sdk.host.entrypoint":
            raise ModuleNotFoundError("unsupported host")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)


def test_unsupported_host_adapter_import_is_a_typed_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _source, _target, _backup, args = _fixture(tmp_path)
    _without_host_adapter(monkeypatch)
    assert main([*args, "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


def test_maintenance_models_are_exported_from_facade() -> None:
    assert EntrypointMaintenanceBlocker.__name__ == "EntrypointMaintenanceBlocker"
    assert EntrypointMaintenanceResult.__name__ == "EntrypointMaintenanceResult"
    assert RuntimeCopyComparison.__name__ == "RuntimeCopyComparison"


class _ProxyMapping(Mapping[str, object]):
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    def __getitem__(self, key: str) -> object:
        return self.payload[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.payload)

    def __len__(self) -> int:
        return len(self.payload)


def test_registry_normalizes_mapping_before_model_validation() -> None:
    result = EntrypointMaintenanceResult(status="blocked", blocker=EntrypointMaintenanceBlocker(code="x", message="x"))
    SchemaRegistry().validate("entrypoint-maintenance-result.v1", _ProxyMapping(result.model_dump(mode="json")))


def test_maintenance_schema_rejects_line_break_in_blocker_code() -> None:
    with pytest.raises(ValueError):
        EntrypointMaintenanceBlocker(code="blocked\n", message="blocked")
    result = EntrypointMaintenanceResult(
        status="blocked",
        blocker=EntrypointMaintenanceBlocker(code="blocked", message="blocked"),
    ).model_dump(mode="json")
    blocker = result["blocker"]
    assert isinstance(blocker, dict)
    blocker["code"] = "blocked\n"
    with pytest.raises(ContractError):
        SchemaRegistry().validate("entrypoint-maintenance-result.v1", result)


@pytest.mark.parametrize("name", ["", ".", "..", "../backup", "ABSOLUTE", r"dir\backup", "nul\x00name"])
def test_maintenance_artifact_names_are_single_components(tmp_path: Path, name: str) -> None:
    if name == "ABSOLUTE":
        name = str(tmp_path / "backup")
    with pytest.raises(ValueError):
        EntrypointMaintenanceResult(status="repaired", backup_name=name)
    payload = EntrypointMaintenanceResult(status="repaired", backup_name="backup.bak").model_dump(mode="json")
    payload["backup_name"] = name
    with pytest.raises(ContractError):
        SchemaRegistry().validate("entrypoint-maintenance-result.v1", payload)


def test_json_failure_is_typed_and_versioned(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _source, _target, _backup, args = _fixture(tmp_path)
    args[args.index("--expected-current") + 1] = "0" * 64
    assert main([*args, "--apply", "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == "entrypoint-maintenance-result/v1"
    assert payload["status"] == "blocked"
    assert payload["blocker"]["code"] == "entrypoint_maintenance_blocked"
    SchemaRegistry().validate("entrypoint-maintenance-result.v1", payload)
    payload["blocker"] = None
    with pytest.raises(ContractError, match="contract_validation_failed"):
        SchemaRegistry().validate("entrypoint-maintenance-result.v1", payload)
