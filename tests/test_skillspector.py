"""Validate the SkillSpector JSON boundary without needing a Docker daemon."""

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import MagicMock

import pytest
from test_managed_plugin_report import AUTHORING, REVISION

from skills_sdk.host import skillspector
from skills_sdk.host.managed_report import POLICY
from skills_sdk.host.skillspector import Scan, SkillSpector, _report, scan_children
from skills_sdk.validation.plugin_package import validate_plugin_package


def _profile() -> SkillSpector:
    return SkillSpector("sha256:" + "a" * 64, datetime.now(UTC) + timedelta(hours=1))


def _payload(name: str) -> dict[str, Any]:
    return {
        "metadata": {"skillspector_version": "2.14.0", "llm_requested": False},
        "skill": {"name": name, "scanned_at": datetime.now(UTC).isoformat()},
        "analysis_completeness": {"is_complete": True},
        "execution_successful": True,
        "risk_assessment": {"score": 0},
        "issues": [],
        "suppressed": [],
        "suppressed_count": 0,
    }


def _docker_report(command: list[str], stop: Event) -> None:
    required = {"--network=none", "--pull=never", "--read-only", "--no-llm", "--fail-on-incomplete"}
    required.update({"--cap-drop=ALL", "--security-opt=no-new-privileges", "--fail-on-findings"})
    assert required <= set(command)
    assert "SKILLSPECTOR_OSV_DB_PATH=/opt/osv-db" in command
    assert not stop.is_set()
    required.update({"--rm", "--pids-limit=64", "--memory=1g", "--cpus=1", "--tmpfs=/tmp:rw,noexec,nosuid,size=64m"})
    assert required <= set(command)
    assert command[command.index("--ulimit") + 1] == "fsize=2097152"
    assert command[command.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"
    mounts = [entry for entry in command if entry.startswith("type=bind,")]
    child, output = (Path(entry.split(",")[1][4:]) for entry in mounts)
    assert mounts == [f"type=bind,src={child},dst=/scan,readonly", f"type=bind,src={output},dst=/reports"]
    assert (child / "SKILL.md").is_file() and AUTHORING not in child.parents
    (output / "scan.json").write_text(json.dumps(_payload(child.name)))


def _docker(command: list[str], stop: Event, read_result: Callable[[int], Scan]) -> Scan:
    _docker_report(command, stop)
    return read_result(0)


def test_authoring_inventory_uses_isolated_static_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    proof = validate_plugin_package(AUTHORING, source_revision=REVISION, policy=POLICY)
    monkeypatch.setattr("skills_sdk.host.skillspector._execute", _docker)
    scans = scan_children(AUTHORING, proof, _profile())
    assert scans
    assert [item.child for item in scans] == [item.path for item in proof.skills]
    assert all(item.issues == 0 and len(item.report_sha256) == 64 for item in scans)


def test_scanner_rejects_copy_drift_even_with_a_valid_report(monkeypatch: pytest.MonkeyPatch) -> None:
    proof = validate_plugin_package(AUTHORING, source_revision=REVISION, policy=POLICY)

    def change_copy(command: list[str], stop: Event, read_result: Callable[[int], Scan]) -> Scan:
        result = _docker(command, stop, read_result)
        mount = next(arg for arg in command if arg.endswith(",dst=/scan,readonly"))
        copy = Path(mount.split(",")[1][4:])
        assert copy.resolve() != (AUTHORING / result.child).resolve()
        (copy / "extra").mkdir()
        return result

    monkeypatch.setattr(skillspector, "_execute", change_copy)
    with pytest.raises(ValueError, match="changed"):
        scan_children(AUTHORING, proof, _profile())


def test_scanner_keeps_strict_capture_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "plugin")
    proof = validate_plugin_package(root, source_revision=REVISION, policy=POLICY)
    monkeypatch.setattr(skillspector, "_execute", _docker)
    (root / ".git").mkdir()
    with pytest.raises(ValueError, match="unsafe plugin resource"):
        scan_children(root, proof, _profile())
    (root / ".git").rmdir()
    assert scan_children(root, proof, _profile())


@pytest.mark.parametrize("state", ["findings", "incomplete", "clean"])
def test_exit_one_requires_a_complete_report_with_findings(monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    def execute(command: list[str], stop: Event, read_result: Callable[[int], Scan]) -> Scan:
        _docker_report(command, stop)
        report = _output_report(command)
        data = json.loads(report.read_text())
        data["issues"] = [{"severity": "critical"}] if state == "findings" else []
        data["analysis_completeness"]["is_complete"] = state != "incomplete"
        report.write_text(json.dumps(data))
        return read_result(1)

    monkeypatch.setattr(skillspector, "_execute", execute)
    _assert_exit_one_result(state)


def _output_report(command: list[str]) -> Path:
    mount = next(item for item in command if item.endswith(",dst=/reports"))
    return Path(mount.split(",")[1][4:]) / "scan.json"


def _assert_exit_one_result(state: str) -> None:
    proof = validate_plugin_package(AUTHORING, source_revision=REVISION, policy=POLICY)
    if state == "findings":
        assert all(scan.issues == 1 for scan in scan_children(AUTHORING, proof, _profile()))
        return
    message = "incomplete inspection" if state == "incomplete" else "scanner failure without findings"
    with pytest.raises(ValueError, match=message):
        scan_children(AUTHORING, proof, _profile())


@pytest.mark.parametrize("field", ["skill", "analysis_completeness", "execution_successful", "suppressed"])
def test_incomplete_or_foreign_report(field: str) -> None:
    started = datetime.now(UTC)
    data = _payload("demo")
    data[field] = {"name": "foreign", "is_complete": False, "llm_requested": True}
    with pytest.raises(ValueError):
        _report(json.dumps(data).encode(), "skills/demo", started)


@pytest.mark.parametrize(
    "metadata",
    [
        {"skillspector_version": "2.13.0", "llm_requested": False},
        {"skillspector_version": "2.14.0", "llm_requested": True},
    ],
)
def test_report_requires_the_pinned_static_profile(metadata: dict[str, object]) -> None:
    started = datetime.now(UTC)
    data = _payload("demo")
    data["metadata"] = metadata
    with pytest.raises(ValueError, match="unexpected scanner profile"):
        _report(json.dumps(data).encode(), "skills/demo", started)


def test_duplicate_and_stale_scan_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        _report(b'{"issues":[],"issues":[]}', "skills/demo", datetime.now(UTC))
    raw = json.dumps(_payload("demo")).encode()
    with pytest.raises(ValueError, match="stale"):
        _report(raw, "skills/demo", datetime.now(UTC) + timedelta(minutes=1))


def _scanner_client(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock, MagicMock]:
    monkeypatch.setattr(skillspector, "_CAPACITY", skillspector._ScanCapacity())
    client = MagicMock()
    client.poll.return_value = None
    process = MagicMock()
    process.return_value.__enter__.return_value = client
    cleanup = MagicMock(return_value=subprocess.CompletedProcess([], 0, stderr=b""))
    monkeypatch.setattr(skillspector.subprocess, "Popen", process)
    monkeypatch.setattr(skillspector.subprocess, "run", cleanup)
    monkeypatch.setattr(skillspector, "monotonic", iter([0, 61]).__next__)
    return client, process, cleanup


@pytest.mark.parametrize("cancel", [True, False])
def test_scanner_reaps_container_on_abandonment(monkeypatch: pytest.MonkeyPatch, cancel: bool) -> None:
    client, process, cleanup = _scanner_client(monkeypatch)
    stop = Event()
    if cancel:
        client.poll.side_effect = stop.set
    with pytest.raises(InterruptedError if cancel else TimeoutError):
        skillspector._execute(["docker", "run", "--rm"], stop, lambda status: status)
    client.kill.assert_called_once()
    client.wait.assert_called_once_with(timeout=5)
    _assert_removal(process.call_args.args[0], cleanup)
    stop.set()
    with pytest.raises(InterruptedError):
        skillspector._execute(["docker", "run"], stop, lambda status: status)
    process.assert_called_once()


def _assert_removal(command: list[str], cleanup: MagicMock) -> None:
    assert command[2] == "--name" and command[3].startswith("sdk-scan-")
    assert cleanup.call_args.args[0] == ["docker", "rm", "--force", command[3]]
    assert cleanup.call_args.kwargs["timeout"] == 10


@pytest.mark.parametrize("exit_code", [1, 125])
def test_scanner_cleans_up_after_client_or_report_failure(monkeypatch: pytest.MonkeyPatch, exit_code: int) -> None:
    client, process, cleanup = _scanner_client(monkeypatch)
    client.poll.return_value = exit_code
    read = MagicMock(side_effect=FileNotFoundError)
    failure = FileNotFoundError if exit_code == 1 else subprocess.CalledProcessError
    with pytest.raises(failure):
        skillspector._execute(["docker", "run", "--rm"], Event(), read)
    _assert_removal(process.call_args.args[0], cleanup)


def test_removing_an_already_removed_container_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "sdk-scan-test"
    cleanup = MagicMock(
        return_value=subprocess.CompletedProcess(
            [], 1, stderr=f"Error response from daemon: No such container: {name}\n".encode()
        )
    )
    monkeypatch.setattr(skillspector.subprocess, "run", cleanup)
    skillspector._remove_container(name)
    cleanup.return_value.stderr = b"Error response from daemon: connection failed\n"
    with pytest.raises(subprocess.CalledProcessError):
        skillspector._remove_container(name)


def test_failed_cleanup_leaves_healthy_capacity_for_each_child(monkeypatch: pytest.MonkeyPatch) -> None:
    proof = validate_plugin_package(AUTHORING, source_revision=REVISION, policy=POLICY)
    client, process, cleanup = _scanner_client(monkeypatch)
    monkeypatch.setattr(skillspector, "monotonic", lambda: 0.0)
    cleanup.side_effect = subprocess.TimeoutExpired("docker rm", 10)
    client.poll.return_value = 125
    with pytest.raises(subprocess.TimeoutExpired):
        skillspector._execute(["docker", "run"], Event(), lambda status: status)
    client.poll.return_value = 0
    process.side_effect = lambda command, **_: _launch(command, process.return_value)
    for _ in range(2):
        scans = scan_children(AUTHORING, proof, _profile())
        assert [item.child for item in scans] == [item.path for item in proof.skills]
    cleanup.assert_called_once()
    _assert_removal(process.call_args_list[0].args[0], cleanup)


def _launch(command: list[str], process: MagicMock) -> MagicMock:
    _docker_report(command, Event())
    return process


def test_unrecovered_slot_cannot_launch_until_the_same_name_is_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    client, process, cleanup = _scanner_client(monkeypatch)
    client.poll.return_value = 125
    cleanup.side_effect = subprocess.TimeoutExpired("docker rm", 10)
    with skillspector._CAPACITY.claim():
        for _ in range(3):
            with pytest.raises(subprocess.TimeoutExpired):
                skillspector._execute(["docker", "run"], Event(), lambda status: status)
        name = process.call_args_list[0].args[0][3]
        assert process.call_count == 1 and all(call.args[0][-1] == name for call in cleanup.call_args_list)
        cleanup.side_effect = None
        client.poll.return_value = 0
        assert skillspector._execute(["docker", "run"], Event(), lambda status: status) == 0
        assert process.call_count == 2 and cleanup.call_args.args[0][-1] == name


def test_one_recoverable_container_restores_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    client, process, cleanup = _scanner_client(monkeypatch)
    with skillspector._CAPACITY.claim() as first, skillspector._CAPACITY.claim() as second:
        first.pending, second.pending = "first", "second"
    cleanup.side_effect = [OSError("unavailable"), subprocess.CompletedProcess([], 0, stderr=b"")]
    client.poll.return_value = 0
    assert skillspector._execute(["docker", "run"], Event(), lambda status: status) == 0
    assert {call.args[0][-1] for call in cleanup.call_args_list} == {"first", "second"}
    process.assert_called_once()
    cleanup.side_effect = None
    with skillspector._CAPACITY.claim(), skillspector._CAPACITY.claim():
        assert cleanup.call_count == 3
        assert cleanup.call_args.args[0][-1] == cleanup.call_args_list[0].args[0][-1]


def test_two_retained_containers_prevent_a_third_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    _, process, cleanup = _scanner_client(monkeypatch)
    capacity = skillspector._CAPACITY
    with capacity.claim() as first, capacity.claim() as second:
        first.pending, second.pending = "first", "second"
        with pytest.raises(ValueError, match="capacity exceeded"):
            skillspector._execute(["docker", "run"], Event(), lambda status: status)
    cleanup.side_effect = subprocess.CalledProcessError(1, "docker rm")
    with pytest.raises(subprocess.CalledProcessError):
        skillspector._execute(["docker", "run"], Event(), lambda status: status)
    process.assert_not_called()
    cleanup.side_effect = None
    with capacity.claim(), capacity.claim():
        assert {c.args[0][-1] for c in cleanup.call_args_list} == {"first", "second"}


def test_recovered_slot_checks_cancellation_before_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    _, process, cleanup = _scanner_client(monkeypatch)
    stop = Event()
    with skillspector._CAPACITY.claim() as slot:
        slot.pending = "abandoned"

    def recover(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        stop.set()
        return subprocess.CompletedProcess([], 0, stderr=b"")

    cleanup.side_effect = recover
    with skillspector._CAPACITY.claim(), pytest.raises(InterruptedError):
        skillspector._execute(["docker", "run"], stop, lambda status: status)
    process.assert_not_called()
