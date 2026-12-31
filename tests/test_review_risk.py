"""Personal review acceptance stays bound to its original GitHub evidence."""

import json

import pytest
import test_review_readiness
from test_review_readiness import BASE, HEAD, PR

from scripts import review_readiness as gate

evidence = test_review_readiness.evidence
STAMP = "2026-03-01T00:00:00Z"
BODY = (
    f"I reviewed the independent trust-boundary assessment for jscraik/skills-sdk#234 "
    f"(base {BASE}, head {HEAD}). I accept its conclusion that no findings remain unresolved."
)


def _row() -> gate.Row:
    return {
        "body": BODY,
        "user": {"login": "jscraik", "id": 154467285, "type": "User"},
        "node_id": "node1",
        "performed_via_github_app": None,
        "created_at": STAMP,
        "updated_at": STAMP,
    }


@pytest.fixture
def node(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> gate.Row:
    path = "src/skills_sdk/models/lifecycle.py"
    evidence["files"][0]["filename"] = path
    report = evidence["issues"][1]
    report["body"] = report["body"].replace("docs/source.md", path)
    evidence["issues"].append(_row())
    reply = _node()
    monkeypatch.setattr(gate, "_api", lambda *args: {"data": {"node": reply}})
    return reply


def _node() -> gate.Row:
    target = {"number": 234, "headRefOid": HEAD, "baseRefOid": BASE, "repository": {"nameWithOwner": gate.REPO}}
    return {
        "id": "node1",
        "body": BODY,
        "createdAt": STAMP,
        "lastEditedAt": None,
        "editor": None,
        "isMinimized": False,
        "userContentEdits": {"totalCount": 0},
        "author": {"login": "jscraik", "databaseId": 154467285, "__typename": "User"},
        "pullRequest": target,
    }


def test_attestation_only_clears_risk(evidence: gate.Row, node: gate.Row) -> None:
    assert gate._decision(PR)[0] == "success"
    evidence["approvals"].clear()
    assert gate._decision(PR)[0] != "success"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "other"),
        ("body", BODY + " withdrawn"),
        ("editor", {"login": "jscraik"}),
        ("lastEditedAt", STAMP),
        ("userContentEdits", {"totalCount": 1}),
        ("isMinimized", True),
        ("author", {"login": "jscraik", "databaseId": 1, "__typename": "User"}),
    ],
)
def test_original_comment_required(node: gate.Row, field: str, value: object) -> None:
    node[field] = value
    assert gate._decision(PR) == ("pending", gate.risk.WAITING)


@pytest.mark.parametrize("field", ["number", "baseRefOid", "headRefOid", "repository"])
def test_changed_target(node: gate.Row, field: str) -> None:
    node["pullRequest"][field] = "other"
    assert gate._decision(PR)[0] != "success"


@pytest.mark.parametrize(
    "change", ["author", "app", "duplicate", "edited", "quoted", "old_base", "old_head", "other_pr"]
)
def test_acceptance_cannot_transfer(evidence: gate.Row, node: gate.Row, change: str) -> None:
    row = evidence["issues"][-1]
    if change == "duplicate":
        evidence["issues"].append(_row())
    else:
        row.update(_changes()[change])
    assert gate._decision(PR)[0] != "success"


def _changes() -> gate.Row:
    return {
        "author": {"user": {"login": "other", "type": "User", "id": 1}},
        "app": {"performed_via_github_app": {"id": 1}},
        "edited": {"updated_at": "2026-03-01T00:00:01Z"},
        "quoted": {"body": "> " + BODY},
        "old_base": {"body": BODY.replace(BASE, HEAD)},
        "old_head": {"body": BODY.replace(HEAD, BASE)},
        "other_pr": {"body": BODY.replace("#234", "#235")},
    }


def test_attestation_must_follow_last_finding() -> None:
    assert not gate.risk._personal(_row(), BODY, STAMP)
    assert not gate.risk._personal(_row(), BODY, "2026-03-02T00:00:00Z")


def test_app_provenance_must_be_present(evidence: gate.Row, node: gate.Row) -> None:
    del evidence["issues"][-1]["performed_via_github_app"]
    assert gate._decision(PR)[0] == "pending"


def _edit(stamp: str, flags: str, head: str = HEAD) -> gate.Row:
    state: gate.Row = {
        "commit_sha": head,
        "status": "completed",
        "has_any_findings": True,
        "has_unresolved_findings": True,
    }
    if flags == "resolved":
        state.update(has_unresolved_findings=False)
    if flags == "clean":
        state.update(has_any_findings=False, has_unresolved_findings=False)
    if flags == "unknown":
        state.update(has_any_findings=None, has_unresolved_findings=None)
    data = json.dumps({"security_review": state})
    return {"diff": f"<!-- codex-review-state:v1 {data} -->", "editedAt": stamp}


@pytest.mark.parametrize("flags", ["unknown", "other_revision", "same_second"])
def test_prior_finding_survives_ambiguous_update(flags: str) -> None:
    previous = _edit(STAMP, "open")
    latest = _edit("2026-03-02T00:00:00Z", "resolved", BASE)
    if flags == "same_second":
        latest = _edit(STAMP, "resolved")
    if flags == "unknown":
        latest = _edit("2026-03-02T00:00:00Z", "unknown")
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after([latest, previous], "")


def _refresh_required_reviews(evidence: gate.Row) -> None:
    assert gate._decision(PR) == ("pending", "CodeRabbit check missing or incomplete")
    evidence["commits"][0]["started_at"] = "2026-03-02T01:00:00Z"
    assert gate._decision(PR) == ("pending", "Waiting for clean Codex code review")
    report = evidence["issues"][0]
    report["body"] = report["body"].replace("2026-02-01T00:00:00Z", "2026-03-02T01:00:00Z")
    assert gate._decision(PR) == ("pending", "Waiting for current Tessl approval")
    evidence["approvals"][0]["submitted_at"] = "2026-03-02T01:00:00Z"


def test_security_resolution_requires_fresh_acceptance(
    evidence: gate.Row, node: gate.Row, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_edit("2026-03-03T00:00:00Z", "resolved"), _edit("2026-03-02T00:00:00Z", "open")]
    monkeypatch.setattr(gate.providers, "codex_edits", lambda api, report: rows)
    assert gate._decision(PR)[0] == "pending"
    node["createdAt"] = "2026-03-04T00:00:00Z"
    evidence["issues"][-1].update(created_at=node["createdAt"], updated_at=node["createdAt"])
    _refresh_required_reviews(evidence)
    assert gate._decision(PR)[0] == "success"
    node["createdAt"] = "2026-03-02T02:00:00Z"
    evidence["issues"][-1].update(created_at=node["createdAt"], updated_at=node["createdAt"])
    assert gate._decision(PR) == ("pending", gate.risk.WAITING)


def test_unrelated_edit_preserves_acceptance(
    evidence: gate.Row, node: gate.Row, monkeypatch: pytest.MonkeyPatch
) -> None:
    latest = _edit("2026-03-05T00:00:00Z", "resolved")
    rows = [latest, _edit("2026-03-03T00:00:00Z", "resolved"), _edit("2026-03-02T00:00:00Z", "open")]
    monkeypatch.setattr(gate.providers, "codex_edits", lambda api, report: rows)
    node["createdAt"] = "2026-03-04T00:00:00Z"
    evidence["issues"][-1].update(created_at=node["createdAt"], updated_at=node["createdAt"])
    _refresh_required_reviews(evidence)
    assert gate._decision(PR)[0] == "success"


def test_duplicate_cannot_disambiguate_same_second_resolution() -> None:
    rows = [_edit("2026-03-03T00:00:00Z", "resolved"), _edit(STAMP, "resolved"), _edit(STAMP, "open")]
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after(rows, "")


def _completion_panel(edited: str, flags: str, case: str) -> gate.Row:
    when = {"same": STAMP, "future": "2026-03-05T00:00:00Z"}.get(case, "2026-03-04T00:00:00.123Z")
    revision = "badcafe" if case == "wrong" else HEAD[:7]
    panel = (
        f'\n| 🔒 **Security Review** | ✅ **Completed** <relative-time datetime="{when}">{when}</relative-time>'
        f" | `{revision}` | New commits |"
    )
    latest = _edit(edited, flags)
    latest["diff"] += panel * {"missing": 0, "duplicate": 2}.get(case, 1)
    return latest


@pytest.mark.parametrize("case", ["later", "same", "wrong", "missing", "duplicate"])
def test_repeated_open_advances_cutoff_only_for_a_new_completion(case: str) -> None:
    edited, resolved = "2026-03-04T00:00:00Z", "2026-03-06T00:00:00Z"
    rerun = _completion_panel(edited, "open", case)
    copy = dict(rerun, editedAt="2026-03-05T00:00:00Z")
    rows = [_edit(resolved, "resolved"), copy, rerun, _edit(STAMP, "open")]
    assert gate.risk.security_after(rows, "") == (edited if case == "later" else STAMP, resolved)


def test_repeated_open_invalidates_intervening_reviews(
    evidence: gate.Row, node: gate.Row, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_edit("2026-03-06T00:00:00Z", "resolved"), _edit(STAMP, "open")]
    monkeypatch.setattr(gate.providers, "codex_edits", lambda api, report: rows)
    node["createdAt"] = "2026-03-07T00:00:00Z"
    evidence["issues"][-1].update(created_at=node["createdAt"], updated_at=node["createdAt"])
    _refresh_required_reviews(evidence)
    assert gate._decision(PR)[0] == "success"
    rows.insert(1, _completion_panel("2026-03-04T00:00:00Z", "open", "later"))
    assert gate._decision(PR) == ("pending", "CodeRabbit check missing or incomplete")


@pytest.mark.parametrize("flags", ["clean", "resolved"])
@pytest.mark.parametrize("gap", ["unknown", "missing", "running", "running_resolved"])
def test_interrupted_resolution_still_requires_a_new_completion(flags: str, gap: str) -> None:
    middle = _edit("2026-03-02T00:00:00Z", "resolved" if gap == "running_resolved" else "unknown")
    if gap == "missing":
        middle["diff"] = middle["diff"].replace("security_review", "code_review")
    if gap.startswith("running"):
        middle["diff"] = middle["diff"].replace("completed", "running")
    history = [middle, _edit(STAMP, flags), _edit(STAMP, "open")]
    copy = _edit("2026-03-03T00:00:00Z", flags)
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after([copy, *history], "")
    later = _completion_panel("2026-03-04T00:00:00Z", flags, "later")
    assert gate.risk.security_after([later, copy, *history], "") == (STAMP, later["editedAt"])


@pytest.mark.parametrize("case", ["later", "same", "wrong", "duplicate"])
def test_completion_only_edit_cannot_resolve_a_finding(case: str) -> None:
    edited, resolved = "2026-03-04T00:00:00Z", "2026-03-06T00:00:00Z"
    panel = _completion_panel(edited, "open", case)
    panel["diff"] = panel["diff"].split("\n", 1)[1]
    rows = [dict(panel, editedAt="2026-03-05T00:00:00Z"), panel, _edit(STAMP, "open")]
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after(rows, "")
    result = gate.risk.security_after([_edit(resolved, "resolved"), *rows], "")
    assert result == (edited if case == "later" else STAMP, resolved)
    assert gate.risk.security_after([panel], "") == ("", "")


@pytest.mark.parametrize("flags", ["clean", "resolved"])
@pytest.mark.parametrize("case", ["later", "same", "future", "wrong", "missing", "duplicate"])
def test_repeated_resolution_needs_an_independent_completion_time(flags: str, case: str) -> None:
    edited = "2026-03-04T00:00:00Z"
    latest = _completion_panel(edited, flags, case)
    rows = [latest, _edit(STAMP, flags), _edit(STAMP, "open")]
    if case == "later":
        repeat = dict(latest, editedAt="2026-03-06T00:00:00Z")
        assert gate.risk.security_after([repeat, *rows], "") == (STAMP, edited)
    else:
        with pytest.raises(ValueError, match=r"future completion|unresolved historical"):
            gate.risk.security_after(rows, "")


def test_future_completion_panel_without_marker_cannot_age_into_evidence() -> None:
    bad = _completion_panel("2026-03-04T23:59:59Z", "clean", "future")
    edited = "2026-03-06T00:00:00Z"
    copy = dict(bad, editedAt=edited, diff=bad["diff"].replace("2026-03-05T00:00:00Z", edited))
    panel = {"diff": copy["diff"].split("\n", 1)[1], "editedAt": "2026-03-05T23:59:59Z"}
    with pytest.raises(ValueError, match="future completion"):
        gate.risk.security_after([copy, panel, bad], "")


def test_future_completion_recovery_ignores_clean_marker_without_revision() -> None:
    missing = _edit("2026-03-04T00:00:00Z", "clean")
    missing["diff"] = missing["diff"].replace(f'"commit_sha": "{HEAD}", ', "")
    assert gate.risk.security_after([missing], "") == ("", "")
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after([missing, _edit(STAMP, "open")], "")


@pytest.mark.parametrize("flags", ["clean", "resolved"])
@pytest.mark.parametrize("prior", ["open", "clean"])
def test_future_completion_requires_independent_recovery(flags: str, prior: str) -> None:
    bad = _completion_panel("2026-03-04T23:59:59Z", flags, "future")
    rows = [bad, _edit(STAMP, prior)]
    edited = "2026-03-06T00:00:00Z"
    fresh = dict(bad, editedAt=edited, diff=bad["diff"].replace("2026-03-05T00:00:00Z", edited))
    for invalid in (
        _edit(edited, flags),
        dict(bad, editedAt=edited),
        dict(fresh, diff=fresh["diff"].replace(HEAD, BASE).replace(HEAD[:7], BASE[:7])),
        dict(fresh, diff=fresh["diff"].split("\n", 1)[1]),
        dict(fresh, diff=fresh["diff"].replace(edited, "2026-03-05T00:00:00.123Z")),
    ):
        with pytest.raises(ValueError, match="future completion"):
            gate.risk.security_after([invalid, *rows], "")
    assert gate.risk.security_after([fresh, *rows], "") == (STAMP if prior == "open" else "", edited)


@pytest.mark.parametrize("flags", ["clean", "resolved", "open"])
@pytest.mark.parametrize("first", [STAMP, "2026-03-04T00:00:00Z"])
def test_copied_future_completion_cannot_age_into_evidence(flags: str, first: str) -> None:
    panel = _completion_panel(first, flags, "future")
    repeat = dict(panel, editedAt="2026-03-06T00:00:00Z")
    rows = [repeat, panel, _edit(STAMP, flags), _edit(STAMP, "open")]
    with pytest.raises(ValueError, match="future completion"):
        gate.risk.security_after(rows, "")


@pytest.mark.parametrize("flags", ["clean", "resolved"])
@pytest.mark.parametrize("case", ["same", "wrong", "duplicate", "later"])
def test_reopened_finding_rejects_copied_resolution(flags: str, case: str) -> None:
    reopened, edited = "2026-03-03T00:00:00Z", "2026-03-04T00:00:00Z"
    previous = _completion_panel(STAMP, flags, "same")
    rows = [_edit(reopened, "open"), previous, _edit("2026-02-28T00:00:00Z", "open")]
    latest = _completion_panel(edited, flags, case)
    if case == "later":
        assert gate.risk.security_after([latest, *rows], "") == (reopened, edited)
    else:
        with pytest.raises(ValueError, match="unresolved historical"):
            gate.risk.security_after([latest, *rows], "")


@pytest.mark.parametrize("flags", ["clean", "resolved"])
@pytest.mark.parametrize("case", ["same", "wrong", "duplicate"])
def test_marker_copy_cannot_revive_a_rejected_resolution(flags: str, case: str) -> None:
    rejected = _completion_panel(STAMP, flags, case)
    copy = _edit("2026-03-03T00:00:00Z", flags)
    rows = [copy, rejected, _edit(STAMP, "open")]
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after(rows, "")
    cleared = "2026-03-04T00:00:00Z"
    assert gate.risk.security_after([_completion_panel(cleared, flags, "later"), *rows], "") == (STAMP, cleared)
    assert gate.risk.security_after([copy, rows[-1]], "") == (STAMP, copy["editedAt"])


def test_reopened_finding_requires_new_resolution_and_acceptance() -> None:
    reopened, cleared = "2026-03-03T00:00:00Z", "2026-03-04T00:00:00Z"
    rows = [_edit(reopened, "open"), _edit("2026-03-02T00:00:00Z", "resolved"), _edit(STAMP, "open")]
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after(rows, "")
    assert gate.risk.security_after([_edit(cleared, "resolved"), *rows], "") == (reopened, cleared)


@pytest.mark.parametrize("case", ["clean", "open", "edited", "created", "changed", "hidden", "truncated", "page"])
def test_original_codex_report_requires_complete_unedited_source(case: str) -> None:
    from review_fixtures import _codex

    report = dict(_codex(), created_at=STAMP, updated_at=STAMP, node_id="original")
    if case == "open":
        code, security = report["body"].split('"security_review":', 1)
        report["body"] = code + '"security_review":' + security.replace(": false", ": true")
    node = _original_source(report, case)
    if case in {"clean", "open"}:
        result = gate.risk.codex_review(report, HEAD, "", lambda *args: {"data": {"node": node}})
        assert result == ("Unresolved Codex Security findings" if case == "open" else "", "", "")
    else:
        with pytest.raises(ValueError):
            gate.risk.codex_review(report, HEAD, "", lambda *args: {"data": {"node": node}})


def _original_source(report: gate.Row, case: str) -> gate.Row:
    page = {"hasNextPage": case == "page", "endCursor": None}
    edits = {"nodes": [], "totalCount": int(case == "truncated"), "pageInfo": page}
    return {
        "body": report["body"],
        "isMinimized": case == "hidden",
        "lastEditedAt": STAMP if case == "edited" else None,
        "createdAt": STAMP,
        "updatedAt": "2026-03-02T00:00:00Z" if case == "changed" else STAMP,
        "includesCreatedEdit": case == "created",
        "userContentEdits": edits,
    }


def _security_source(stamp: str, flags: str, change: str) -> tuple[gate.Row, list[gate.Row]]:
    latest = _completion_panel(stamp, flags, "same" if change == "stale" else "later")
    report = {"body": latest["diff"], "updated_at": stamp, "node_id": "summary"}
    if change == "stale":
        return report, [_edit(stamp, flags), _edit("2026-03-03T00:00:00Z", "open")]
    if change == "panel":
        latest["diff"] = latest["diff"].split("\n", 1)[1]
    if change == "fragment":
        latest["diff"] = '"has_unresolved_findings": true'
    return report, [latest, _edit(STAMP, flags), _edit(STAMP, "open")]


def _security_edits(stamp: str, flags: str, change: str) -> list[gate.Row]:
    report, rows = _security_source(stamp, flags, change)
    if change == "unknown":
        report["body"] = _completion_panel(stamp, "unknown", "later")["diff"]
    if change == "other":
        report["body"] = report["body"].replace(HEAD, BASE)
    for index, row in enumerate(rows):
        row.update(id=str(index), editor={"databaseId": 199175422}, deletedAt=None)
    node = _original_source(report, "created")
    node.update(lastEditedAt=stamp, updatedAt=stamp)
    node["userContentEdits"].update(nodes=rows, totalCount=len(rows))
    return gate.providers.codex_edits(lambda *args: {"data": {"node": node}}, report)


@pytest.mark.parametrize("flags", ["clean", "resolved"])
@pytest.mark.parametrize("change", ["panel", "verdict", "fragment", "stale", "unknown", "other"])
def test_latest_security_edit_must_publish_the_verdict(flags: str, change: str) -> None:
    stamp = "2026-03-04T00:00:00Z"
    edits = _security_edits(stamp, flags, change)
    if change == "verdict":
        assert gate.risk.security_after(edits, "") == (STAMP, stamp)
    else:
        with pytest.raises(ValueError, match="unreadable" if change == "fragment" else "unresolved historical"):
            gate.risk.security_after(edits, "")


def test_codex_edit_and_update_are_distinct(monkeypatch: pytest.MonkeyPatch) -> None:
    row = _edit(STAMP, "unknown")
    row.update(id="e", editor={"databaseId": 199175422}, deletedAt=None)
    report = {"body": row["diff"], "updated_at": "2026-03-01T00:00:01Z"}
    edits = {"totalCount": 1, "nodes": [row], "pageInfo": {"hasNextPage": False}}
    node: gate.Row = {"lastEditedAt": STAMP, "updatedAt": report["updated_at"], "userContentEdits": edits}
    node.update(isMinimized=False, includesCreatedEdit=True, body=report["body"])
    row["diff"] = "Review time changed"
    monkeypatch.setattr(gate.providers, "_all_edits", lambda api, item: node)
    assert gate.providers.codex_edits(gate._api, report) == [dict(row, current_body=report["body"])]
    row["editor"] = {"databaseId": 1}
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers.codex_edits(gate._api, report)


@pytest.mark.parametrize("flags", ["resolved", "clean"])
def test_completed_rerun_resolves_same_revision_only(flags: str) -> None:
    stamp = "2026-03-02T00:00:00Z"
    rows = [_edit(stamp, flags), {"diff": "Code review status updated"}, _edit(STAMP, "open")]
    assert gate.risk.security_after(rows, "") == (STAMP, stamp)


def test_unrelated_latest_edit_does_not_hide_a_new_open_finding() -> None:
    latest = dict(_edit("2026-03-03T00:00:00Z", "open"), source_diff="Code review status updated")
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after([latest, _edit("2026-03-02T00:00:00Z", "resolved")], "")


@pytest.mark.parametrize("change", ["other", "concurrent", "running", "null", "absent", "summary"])
def test_inconclusive_clean_rerun_retains_finding(change: str) -> None:
    latest = _edit("2026-03-02T00:00:00Z", "clean")
    replacements = {
        "running": latest["diff"].replace("completed", "running"),
        "null": latest["diff"].replace("false", "null"),
        "absent": latest["diff"].replace("has_any_findings", "missing"),
        "summary": "Review status updated",
        "other": latest["diff"].replace(HEAD, BASE),
    }
    latest["diff"] = replacements.get(change, latest["diff"])
    if change == "concurrent":
        latest["editedAt"] = STAMP
    with pytest.raises(ValueError, match="unresolved historical"):
        gate.risk.security_after([latest, _edit(STAMP, "open")], "")


def test_marker_fragment_does_not_discard_a_finding() -> None:
    with pytest.raises(ValueError, match="unreadable Codex history"):
        gate.providers.security_state("<!-- codex-review-state:v1 {")


@pytest.mark.parametrize(
    "fragment", ['"has_unresolved_findings": true', '"has_any_findings": true', '"security_review": {']
)
def test_partial_security_change_cannot_be_lost(fragment: str) -> None:
    rows = [_edit("2026-03-02T00:00:00Z", "unknown"), {"diff": fragment, "editedAt": STAMP}]
    with pytest.raises(ValueError, match="unreadable Codex history"):
        gate.risk.security_after(rows, "")
