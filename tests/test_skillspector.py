"""Validate the SkillSpector JSON boundary without needing a Docker daemon."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_managed_plugin_report import AUTHORING, REVISION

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


def _docker(command: list[str], **options: object) -> None:
    assert {"--network=none", "--pull=never", "--read-only", "--no-llm", "--fail-on-incomplete"} <= set(command)
    assert "SKILLSPECTOR_OSV_DB_PATH=/opt/osv-db" in command
    assert options["timeout"] == 60
    mounts = [entry.split(",")[1][4:] for entry in command if entry.startswith("type=bind,")]
    child, output = map(Path, mounts)
    assert (child / "SKILL.md").is_file() and AUTHORING not in child.parents
    (output / "scan.json").write_text(json.dumps(_payload(child.name)))


def test_authoring_inventory_uses_isolated_static_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    proof = validate_plugin_package(AUTHORING, source_revision=REVISION, policy=POLICY)
    monkeypatch.setattr("skills_sdk.host.skillspector.subprocess.run", _docker)
    scans = scan_children(AUTHORING, proof, _profile())
    assert scans
    assert [item.child for item in scans] == [item.path for item in proof.skills]
    assert all(item.issues == 0 and len(item.report_sha256) == 64 for item in scans)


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
