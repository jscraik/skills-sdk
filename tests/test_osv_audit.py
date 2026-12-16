"""Regression coverage for local and hosted OSV evidence consumption."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts import osv_audit


@pytest.fixture
def evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    lock = tmp_path / "uv.lock"
    lock.write_text('[[package]]\nname="example"\nversion="1"\nsource={registry="https://pypi.org/simple"}\n')
    candidate = {"candidate": "a" * 40, "revision": "b" * 40, "lock_sha256": osv_audit.digest(lock)}
    monkeypatch.setattr(osv_audit, "identity", lambda _lock: candidate)
    (tmp_path / "receipt.json").write_text(json.dumps(candidate | make_report(tmp_path, lock)))
    return tmp_path


def make_report(tmp_path: Path, lock: Path) -> dict[str, str | int]:
    report = tmp_path / "report.json"
    package = {"name": "example", "version": "1", "ecosystem": "PyPI"}
    source = {"path": str(lock), "type": "lockfile"}
    report.write_text(json.dumps({"results": [{"source": source, "packages": [{"package": package}]}]}))
    now = datetime.now(UTC).isoformat()
    return {
        "schema": 1,
        "scanner": osv_audit.OSV_VERSION,
        "database": osv_audit.DATABASE,
        "database_sha256": "0" * 64,
        "database_updated": now,
        "scanned": now,
        "report_sha256": osv_audit.digest(report),
    }


def test_accepts_complete_evidence(evidence: Path) -> None:
    assert osv_audit.verify(evidence / "uv.lock", evidence) == 1


@pytest.mark.parametrize("name", ["receipt.json", "report.json"])
def test_missing_evidence_blocks(evidence: Path, name: str) -> None:
    (evidence / name).unlink()
    with pytest.raises(FileNotFoundError):
        osv_audit.verify(evidence / "uv.lock", evidence)


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("candidate", "c" * 40, "does not match"),
        ("revision", "c" * 40, "does not match"),
        ("lock_sha256", "0" * 64, "does not match"),
        ("database_updated", (datetime.now(UTC) - timedelta(hours=25)).isoformat(), "stale"),
    ],
)
def test_invalid_receipt_blocks(evidence: Path, field: str, value: str, reason: str) -> None:
    path = evidence / "receipt.json"
    receipt = json.loads(path.read_text())
    receipt[field] = value
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match=reason):
        osv_audit.verify(evidence / "uv.lock", evidence)


def test_incomplete_report_blocks_even_with_recomputed_digest(evidence: Path) -> None:
    report, path = evidence / "report.json", evidence / "receipt.json"
    payload = json.loads(report.read_text())
    payload["results"][0]["packages"].clear()
    report.write_text(json.dumps(payload))
    receipt = json.loads(path.read_text())
    receipt["report_sha256"] = osv_audit.digest(report)
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="complete locked PyPI inventory"):
        osv_audit.verify(evidence / "uv.lock", evidence)
