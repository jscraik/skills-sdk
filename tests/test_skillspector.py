"""Validate the SkillSpector JSON boundary without needing a Docker daemon."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import MagicMock

import pytest
from test_managed_plugin_report import AUTHORING, REVISION

from skills_sdk.host import skillspector
from skills_sdk.host.managed_report import POLICY
from skills_sdk.host.skillspector import SkillSpector, _report, scan_children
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


def _docker(command: list[str], stop: Event) -> int:
    assert {"--network=none", "--pull=never", "--read-only", "--no-llm", "--fail-on-incomplete"} <= set(command)
    assert "SKILLSPECTOR_OSV_DB_PATH=/opt/osv-db" in command
    assert not stop.is_set()
    mounts = [entry.split(",")[1][4:] for entry in command if entry.startswith("type=bind,")]
    child, output = map(Path, mounts)
    assert (child / "SKILL.md").is_file() and AUTHORING not in child.parents
    (output / "scan.json").write_text(json.dumps(_payload(child.name)))
    return 0


def test_authoring_inventory_uses_isolated_static_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    proof = validate_plugin_package(AUTHORING, source_revision=REVISION, policy=POLICY)
    monkeypatch.setattr("skills_sdk.host.skillspector._execute", _docker)
    scans = scan_children(AUTHORING, proof, _profile())
    assert scans
    assert [item.child for item in scans] == [item.path for item in proof.skills]
    assert all(item.issues == 0 and len(item.report_sha256) == 64 for item in scans)


@pytest.mark.parametrize("state", ["findings", "incomplete", "clean"])
def test_exit_one_requires_a_complete_report_with_findings(monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    def execute(command: list[str], stop: Event) -> int:
        _docker(command, stop)
        report = _output_report(command)
        data = json.loads(report.read_text())
        data["issues"] = [{"severity": "critical"}] if state == "findings" else []
        data["analysis_completeness"]["is_complete"] = state != "incomplete"
        report.write_text(json.dumps(data))
        return 1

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


@pytest.mark.parametrize("field", ["skill", "analysis_completeness", "execution_successful", "metadata", "suppressed"])
def test_incomplete_or_foreign_report(field: str) -> None:
    started = datetime.now(UTC)
    data = _payload("demo")
    data[field] = {"name": "foreign", "is_complete": False, "llm_requested": True}
    with pytest.raises((ValueError, KeyError)):
        _report(json.dumps(data).encode(), "skills/demo", started)


def test_duplicate_and_stale_scan_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        _report(b'{"issues":[],"issues":[]}', "skills/demo", datetime.now(UTC))
    raw = json.dumps(_payload("demo")).encode()
    with pytest.raises(ValueError, match="stale"):
        _report(raw, "skills/demo", datetime.now(UTC) + timedelta(minutes=1))


def _scanner_client(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock, MagicMock]:
    client = MagicMock()
    client.poll.return_value = None
    process = MagicMock()
    process.return_value.__enter__.return_value = client
    cleanup = MagicMock()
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
        skillspector._execute(["docker", "run", "--rm"], stop)
    client.kill.assert_called_once()
    client.wait.assert_called_once_with(timeout=5)
    _assert_removal(process.call_args.args[0], cleanup)
    stop.set()
    with pytest.raises(InterruptedError):
        skillspector._execute(["docker", "run"], stop)
    process.assert_called_once()


def _assert_removal(command: list[str], cleanup: MagicMock) -> None:
    assert command[2] == "--name" and command[3].startswith("sdk-scan-")
    assert cleanup.call_args.args[0] == ["docker", "rm", "--force", command[3]]
    assert cleanup.call_args.kwargs["check"]
