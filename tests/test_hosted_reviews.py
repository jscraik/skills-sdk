"""Reduced incident inputs, plus controls that differ by one fact."""

import pytest
import test_review_readiness
from test_review_readiness import HEAD, PR, _threads

from scripts import review_readiness as gate

evidence = test_review_readiness.evidence


def test_256_check_started_before_last_edit(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    # Check 160904405498 ran across the last edit of an already resolved conversation.
    thread = _threads()
    comment = {"createdAt": "2026-12-27T01:40:40Z", "lastEditedAt": "2026-12-27T01:40:46Z"}
    comments = {"nodes": [comment], "pageInfo": {"hasNextPage": False}}
    thread["reviewThreads"]["nodes"] = [{"isResolved": True, "comments": comments}]
    monkeypatch.setattr(gate, "_discussion", lambda pr, cursor: thread)
    evidence["commits"][0]["started_at"] = "2026-12-27T01:40:44Z"
    evidence["approvals"][0]["submitted_at"] = "2026-12-27T01:50:14Z"
    report = evidence["issues"][0]
    report["body"] = report["body"].replace("2026-02-01T00:00:00Z", "2026-12-27T01:50:00Z")
    assert gate._decision(PR) == ("pending", "CodeRabbit check missing or incomplete")
    evidence["commits"][0]["started_at"] = "2026-12-27T01:40:47Z"
    assert gate._decision(PR)[0] == "success"


def test_259_stale_security_with_clean_code(evidence: gate.Row) -> None:
    report = evidence["issues"][0]
    prefix, marker, security = report["body"].partition('"security_review":')
    previous = "67f72e11b2ea442c3571724ecfd4327ab326345c"
    report["body"] = prefix + marker + security.replace(HEAD, previous).replace("false", "null")
    assert gate._decision(PR) == ("pending", "Waiting for current Codex Security metadata")


def test_259_conflict_with_complete_inventory(evidence: gate.Row) -> None:
    evidence["issues"][1]["body"] += "\n- SDK review is pending. No CodeRabbit verdict exists for this head."
    assert gate._decision(PR) == ("failure", "CodeRabbit coverage incomplete or contradictory")


@pytest.mark.parametrize("change", ["missing", "null", "wrong_pr", "findings", "stale_row"])
def test_security_evidence_never_borrows_code_verdict(evidence: gate.Row, change: str) -> None:
    report = evidence["issues"][0]
    code, marker, security = report["body"].partition('"security_review":')
    cases = {
        "missing": security.replace("codex-security-review", "missing"),
        "null": security.replace("false", "null"),
        "wrong_pr": security.replace("234", "235"),
        "findings": security.replace("false", "true"),
        "stale_row": security.replace("🔒 **Security Review**", "missing"),
    }
    report["body"] = code + marker + cases[change]
    assert gate._decision(PR)[0] != "success"


@pytest.mark.parametrize("change", ["dismissed", "old", "forged", "empty", "neutral", "wrong_pr"])
def test_tessl_requires_current_approval_and_check(evidence: gate.Row, change: str) -> None:
    review = evidence["approvals"][0]
    check = evidence["tessl_checks"][0]
    cases = {
        "dismissed": (review, "state", "DISMISSED"),
        "old": (review, "commit_id", "c" * 40),
        "forged": (review["user"], "id", 1),
        "empty": (review, "body", ""),
        "neutral": (check, "conclusion", "neutral"),
        "wrong_pr": (check, "pull_requests", [{"number": 1}]),
    }
    obj, field, value = cases[change]
    obj[field] = value
    evidence["events"] = [{"event": "review_dismissed", "dismissed_review": {"review_id": 123, "state": "approved"}}]
    assert gate._decision(PR)[0] != "success"


def test_coverage_requires_every_path(evidence: gate.Row) -> None:
    evidence["files"].append({"filename": "uv.lock", "additions": 1})
    assert gate._decision(PR)[0] == "failure"


def test_only_verified_deletions_may_lack_reviewable_changes(evidence: gate.Row) -> None:
    report = evidence["issues"][1]
    extra = "<strong>Files with no reviewable changes: 1</strong></summary>\n<dd>\n* source.py\n</dd>\n"
    report["body"] = report["body"].replace("<!-- recent_review_end", extra + "<!-- recent_review_end")
    assert gate._decision(PR)[0] == "failure"
    evidence["files"][0].update(additions=0, deletions=19)
    assert gate._decision(PR)[0] == "success"


def test_old_panel_cannot_clear_another_run(evidence: gate.Row) -> None:
    evidence["issues"][1]["updated_at"] = "2026-01-01T00:00:00Z"
    assert gate._decision(PR)[0] == "failure"


@pytest.mark.parametrize("field,value", [("text", "finding"), ("annotations_count", 1)])
def test_tessl_conflicting_output(evidence: gate.Row, field: str, value: object) -> None:
    evidence["tessl_checks"][0]["output"][field] = value
    assert gate._decision(PR)[0] != "success"


def test_tessl_must_match_its_own_run(evidence: gate.Row) -> None:
    check = evidence["tessl_checks"][0]
    check["external_id"] = check["external_id"].replace("aaaa", "bbbb")
    assert gate._decision(PR)[0] != "success"


def test_tessl_cannot_review_own_change(evidence: gate.Row) -> None:
    candidate = gate.Candidate(PR.number, HEAD, PR.base, False, "tessl-reviewer[bot]")
    assert gate._decision(candidate)[0] != "success"


def test_tessl_edited_approval_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = "2026-01-01T00:00:00Z"
    node = {"body": "approved", "submittedAt": stamp, "lastEditedAt": stamp}
    review = {"node_id": "example", "user": {"login": "tessl-reviewer[bot]"}, "body": "approved", "submitted_at": stamp}
    monkeypatch.setattr(gate, "_api", lambda *args: {"data": {"node": node}})
    with pytest.raises(ValueError, match="edited Tessl approval"):
        gate._comment_time(review)


def test_panel_time_survives_metadata_edits(evidence: gate.Row) -> None:
    body = evidence["issues"][1]["body"]
    check = evidence["commits"][0]
    rows = [
        {"editedAt": "2027-01-01T00:00:00Z", "diff": body + "\nmetadata"},
        {"editedAt": "2026-12-27T01:42:45Z", "diff": body},
    ]
    assert gate.providers.publication(rows, check, PR.base)
    check["started_at"] = "2026-12-28T00:00:00Z"
    check["completed_at"] = "2027-01-01T00:01:00Z"
    assert not gate.providers.publication(rows, check, PR.base)
    rows[0]["diff"] = body.replace("source.py", "extra.py")
    assert not gate.providers.publication(rows, check, PR.base)
