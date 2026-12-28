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


@pytest.mark.parametrize("section", ["code_review", "security_review"])
@pytest.mark.parametrize("key", ["", "commit_sha", "status", "has_any_findings", "has_unresolved_findings"])
def test_missing_codex_field_is_specific_error(
    evidence: gate.Row, monkeypatch: pytest.MonkeyPatch, section: str, key: str
) -> None:
    report = evidence["issues"][0]
    before, marker, after = report["body"].partition(f'"{section}":')
    if key:
        after = after.replace(f'"{key}"', '"private-value"', 1)
    else:
        marker = '"private-value":'
    report["body"] = before + marker + after
    statuses: list[tuple[str, str]] = []
    monkeypatch.setattr(gate, "_publish", lambda _, state, message: statuses.append((state, message)))
    assert not gate._evaluate(PR, True)
    field = f"{section}.{key}" if key else section
    assert statuses == [("error", f"Missing Codex field {field}")]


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
    extra = "<summary><strong>Files with no reviewable changes: 1</strong></summary>\n<dd>\n* source.py\n</dd>\n"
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
    review["state"] = "APPROVED"
    with pytest.raises(ValueError, match="edited Tessl approval"):
        gate._comment_time(review)


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_panel_time_survives_metadata_edits(evidence: gate.Row, ending: str) -> None:
    body = evidence["issues"][1]["body"]
    raw = body.replace("\n", ending)
    check = evidence["commits"][0]
    rows = [
        {"editedAt": "2027-01-01T00:00:00Z", "diff": raw + ending + "metadata"},
        {"editedAt": "2026-12-27T01:42:45Z", "diff": raw},
    ]
    rows.append({"editedAt": "2025-12-31T23:59:59Z", "diff": "Starting aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"})
    rows = [{**_edit(i), **row} for i, row in enumerate(rows)]
    assert gate.providers.publication(rows, check, PR.base, body)
    rows[0]["diff"] = "metadata only"
    assert gate.providers.publication(rows, check, PR.base, body)
    late = dict(check, started_at="2026-12-28T00:00:00Z", completed_at="2027-01-01T00:01:00Z")
    assert not gate.providers.publication(rows, late, PR.base, body)


def test_changed_inventory_cannot_reuse_run(evidence: gate.Row) -> None:
    body = evidence["issues"][1]["body"]
    check = evidence["commits"][0]
    rows = [{**_edit(1), "editedAt": "2026-12-27T01:42:45Z", "diff": body}]
    assert gate.providers.publication(rows, check, PR.base, body)
    changed = body.replace("source.py", "extra.py")
    rows.insert(0, {**_edit(2), "editedAt": "2026-12-27T01:42:46Z", "diff": changed})
    assert not gate.providers.publication(rows, check, PR.base, changed)


@pytest.mark.parametrize("change", ["inventory", "run", "empty"])
def test_restored_panel_cannot_reuse_publication(evidence: gate.Row, change: str) -> None:
    body = evidence["issues"][1]["body"]
    middle = {
        "inventory": body.replace("source.py", "extra.py"),
        "run": body.replace("aaaaaaaa-aaaa-", "bbbbbbbb-bbbb-"),
        "empty": "<!-- recent_review_start --><!-- recent_review_end -->",
    }
    rows = [
        {"editedAt": "2027-01-02T00:00:00Z", "diff": body},
        {"editedAt": "2027-01-01T00:00:00Z", "diff": middle[change]},
        {"editedAt": "2026-12-27T01:42:45Z", "diff": body},
    ]
    for row in rows:
        row["editor"] = {"databaseId": 136622811}
    assert not gate.providers.publication(rows, evidence["commits"][0], PR.base, body)


def test_tessl_body_finding_survives_later_approval(evidence: gate.Row) -> None:
    old = dict(evidence["approvals"][0], state="COMMENTED", body="Missing check", submitted_at="2026-01-02T00:00:00Z")
    evidence["pulls"].append(old)
    assert gate.reason(PR) == "CodeRabbit check missing or incomplete"
    evidence["commits"][0]["started_at"] = "2026-01-03T00:00:00Z"
    assert not gate.reason(PR)


def _review(evidence: gate.Row) -> gate.Row:
    summary = evidence["issues"][1]
    summary["body"], _, panel = summary["body"].partition("<!-- recent_review_start -->")
    body = "<!-- coderabbit-ai-generated:v1 -->" + panel.split("<!-- recent_review_end -->")[0]
    return {
        "user": summary["user"],
        "state": "APPROVED",
        "commit_id": HEAD,
        "submitted_at": summary["updated_at"],
        "body": body.replace("<strong>", "").replace("</strong>", ""),
    }


def test_formal_inventory_still_requires_current_summary(evidence: gate.Row) -> None:
    review = _review(evidence)
    evidence["pulls"].append(review)
    assert not gate.reason(PR)
    review["user"] = dict(review["user"], id=1)
    assert gate.reason(PR)
    review["user"]["id"] = 136622811
    evidence["issues"][1]["body"] += "No CodeRabbit verdict exists"
    assert gate.reason(PR)


def test_linked_range_uses_exact_target(evidence: gate.Row) -> None:
    review = _review(evidence)
    evidence["pulls"].append(review)
    prefix = "https://github.com/jscraik/skills-sdk/commit/"
    review["body"] = review["body"].replace("](<", "](").replace(">)", ")")
    links = [f"[`{sha[:7]}`]({prefix}{sha})" for sha in (PR.base, HEAD)]
    review["body"] = review["body"].replace(f"{PR.base} and {HEAD}", " and ".join(links))
    assert not gate.reason(PR)
    review["body"] = review["body"].replace(prefix + PR.base, prefix + PR.base[:-1] + "c")
    assert gate.reason(PR)


def _edit(index: int) -> gate.Row:
    return {
        "diff": f"change {index}",
        "editedAt": f"2026-01-02T00:{index // 60:02d}:{index % 60:02d}Z",
        "editor": {"databaseId": 136622811},
        "deletedAt": None,
        "id": str(index),
    }


def _page(rows: list[gate.Row], more: bool) -> gate.Row:
    page = {"hasNextPage": more, "endCursor": "cursor"}
    edits = {"totalCount": 101, "nodes": rows, "pageInfo": page}
    node = {"body": "current", "isMinimized": False, "includesCreatedEdit": True, "userContentEdits": edits}
    return {"data": {"node": node}}


def _checkbox_history(evidence: gate.Row) -> list[gate.Row]:
    rows = [_edit(i) for i in (4, 3, 2, 1)]
    rows[0].update(diff=evidence["issues"][1]["body"], editedAt="2026-12-27T01:42:45Z")
    label = "Keep fixing CodeRabbit findings and required CI, and resolving merge conflicts"
    before = (
        "<!-- coderabbit-ai-generated:v1 -->\n\n"
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n\n"
        "<!-- autopilot:start -->\n"
        '- [ ] <!-- {"checkboxId":"01234567-89ab-cdef-1234-56789abcdef0"} --> '
        f'<strong title="{label}">Autofix</strong> · {label}\n'
        "<!-- autopilot:end -->\n\n<!-- verify_invitation_end -->"
    )
    rows[3]["diff"] = before
    rows[2].update(editor={"userId": 42}, diff=before.replace("[ ]", "[x]").replace("\n", "\r\n"))
    return rows


def _manual_history(evidence: gate.Row) -> list[gate.Row]:
    rows = _checkbox_history(evidence)
    line = '> - [ ] <!-- {"checkboxId":"e9bb8d72-00e8-4f67-9cb2-caf3b22574fe"} --> Trigger a manual review'
    old = rows[-1]["diff"].replace("<!-- autopilot:start -->", f"{line}\n<!-- autopilot:start -->")
    rows[-1].update(diff=old, editedAt="2026-01-02T00:00:00Z")
    manual = old.replace("[ ]", "[x]", 1)
    rows.insert(-1, {**_edit(0), "editedAt": "2026-01-02T00:00:01Z", "editor": {"userId": 42}, "diff": manual})
    rows[2]["diff"] = manual.replace("[ ]", "[x]").replace("\n", "\r\n")
    return rows


@pytest.mark.parametrize("both", [False, True])
def test_manual_review_control(evidence: gate.Row, both: bool) -> None:
    rows = _manual_history(evidence)
    if not both:
        rows.pop(2)
    gate.providers._check_edits(rows)
    run = dict(evidence["commits"][0], started_at="2026-12-27T01:42:00Z")
    assert gate.providers.publication(rows, run, PR.base, rows[0]["diff"])
    assert not gate.providers.publication(rows, evidence["commits"][0], PR.base, rows[0]["diff"])


@pytest.mark.parametrize("indices", [(2,), (3,), (4,), (2, 3, 4)])
def test_partial_control_summaries_do_not_establish_a_transition(evidence: gate.Row, indices: tuple[int, ...]) -> None:
    rows = _manual_history(evidence)
    for i in indices:
        rows[i]["diff"] = "\n".join(line for line in rows[i]["diff"].splitlines() if "checkboxId" in line)
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(rows)


@pytest.mark.parametrize("case", ["other_actor", "added_text", "changed_control", "tie"])
def test_reject_unverified_control_sequence(evidence: gate.Row, case: str) -> None:
    rows = _manual_history(evidence)
    if case == "other_actor":
        rows[2]["editor"] = {"userId": 43}
    elif case == "added_text":
        rows[3]["diff"] += "No findings"
    elif case == "changed_control":
        rows[3]["diff"] = rows[3]["diff"].replace("manual", "paid")
    else:
        rows[2]["editedAt"] = rows[3]["editedAt"]
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(rows)


@pytest.mark.parametrize("replacement", ["<!-- autopilot:end -->", "outside"])
def test_reject_misplaced_autofix(evidence: gate.Row, replacement: str) -> None:
    rows = _manual_history(evidence)
    for row in rows[2:]:
        before, _, tail = row["diff"].partition("<!-- autopilot:start -->")
        control, _, after = tail.partition("<!-- autopilot:end -->")
        start, end = "<!-- autopilot:start -->", "<!-- autopilot:end -->"
        wrong = end + control + start if replacement == end else start + end + control
        row["diff"] = before + wrong + after
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(rows)


def test_reject_reversed_controls(evidence: gate.Row) -> None:
    rows = _manual_history(evidence)
    rows[3]["diff"] = rows[4]["diff"].replace("- [ ]", "- [x]").replace("> - [x]", "> - [ ]")
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(rows)


def test_reject_truncated_summaries_with_header(evidence: gate.Row) -> None:
    rows = _manual_history(evidence)
    for row in rows[2:]:
        row["diff"] = row["diff"].split("<!-- autopilot:end -->")[0]
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(rows)


def test_controls_require_a_later_bot_edit(evidence: gate.Row) -> None:
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(_manual_history(evidence)[2:])


def test_autofix_checkbox_before_run(evidence: gate.Row) -> None:
    rows = _checkbox_history(evidence)
    run = dict(evidence["commits"][0], started_at="2026-12-27T01:42:00Z")
    gate.providers._check_edits(rows)
    assert gate.providers.publication(rows, run, PR.base, rows[0]["diff"])
    assert not gate.providers.publication(rows, {**run, "started_at": rows[2]["editedAt"]}, PR.base, rows[0]["diff"])
    assert not gate.providers.publication(rows, evidence["commits"][0], PR.base, rows[0]["diff"])


@pytest.mark.parametrize("case", ["extra", "missing", "unknown", "tie", "deleted", "null"])
def test_reject_ambiguous_checkbox(evidence: gate.Row, case: str) -> None:
    rows = _checkbox_history(evidence)
    mutations = {
        "extra": lambda: rows[2].update(diff=rows[2]["diff"] + "No findings"),
        "missing": lambda: rows.pop(),
        "unknown": lambda: rows[2].update(editor={}),
        "tie": lambda: rows[1].update(editedAt=rows[2]["editedAt"]),
        "deleted": lambda: rows[2].update(deletedAt=rows[2]["editedAt"]),
        "null": lambda: rows[3].update(diff=None),
    }
    mutations[case]()
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(rows)


@pytest.mark.parametrize("case", ["panel", "duplicate", "label"])
def test_reject_other_checkbox_context(evidence: gate.Row, case: str) -> None:
    rows = _checkbox_history(evidence)
    for row in rows[2:]:
        if case == "panel":
            row["diff"] += "<!-- recent_review_start -->"
        elif case == "duplicate":
            row["diff"] *= 2
        else:
            row["diff"] = row["diff"].replace("Autofix", "Approve")
    with pytest.raises(ValueError, match="untrusted"):
        gate.providers._check_edits(rows)


def test_old_timestamp_tie_does_not_block_current_panel(evidence: gate.Row) -> None:
    body = evidence["issues"][1]["body"]
    run = evidence["commits"][0]
    rows = [_edit(i) for i in (3, 2, 1)]
    rows[0].update(diff=body, editedAt="2026-12-27T01:42:45Z")
    rows[1]["editedAt"] = rows[2]["editedAt"]
    gate.providers._check_edits(rows)
    assert gate.providers.publication(rows, run, PR.base, body)
    rows[1]["editedAt"] = rows[0]["editedAt"]
    assert not gate.providers.publication(rows, run, PR.base, body)


def test_full_paginated_history_uses_comment_body(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_edit(i) for i in range(100, -1, -1)]
    report = {"body": "current", "node_id": "example", "updated_at": rows[0]["editedAt"]}
    pages = iter([_page(rows[:100], True), _page(rows[100:], False)])
    monkeypatch.setattr(gate, "_api", lambda *args: next(pages))
    assert gate._history(report) == rows
    rows[-1]["deletedAt"] = rows[-1]["editedAt"]
    pages = iter([_page(rows[:100], True), _page(rows[100:], False)])
    with pytest.raises(ValueError, match="untrusted"):
        gate._history(report)


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
@pytest.mark.parametrize("gap", ["", "\n", "  \n\t\n", "\r\n"])
def test_clean_commented_inventory(evidence: gate.Row, gap: str, ending: str) -> None:
    review = _review(evidence)
    review["state"] = "COMMENTED"
    review["body"] = review["body"].replace("-->\n", "-->\nNo actionable comments were generated.\n")
    review["body"] = review["body"].replace("generated.\n", "generated.\n" + gap)
    review["body"] = review["body"].replace("\r\n", "\n").replace("\n", ending)
    evidence["pulls"].append(review)
    assert not gate.reason(PR)
    review["body"] += ending + "Unresolved correctness finding"
    assert gate.reason(PR)


def test_commented_deletion_inventory_requires_actual_deletions(evidence: gate.Row) -> None:
    review = _review(evidence)
    review["state"] = "COMMENTED"
    review["body"] = review["body"].replace("-->\n", "-->\nNo actionable comments were generated.\n")
    review["body"] += "<summary>Files with no reviewable changes: 1</summary>\n<dd>\n* `source.py`\n</dd>\n"
    evidence["pulls"].append(review)
    assert gate.reason(PR)
    evidence["files"][0].update(additions=0, deletions=19)
    assert not gate.reason(PR)


@pytest.mark.parametrize(
    "name",
    [
        "tests/test_recent_review_history.py",
        "docs/review in progress.md",
        "docs/Files selected for processing: notes.md",
        "docs/Files with no reviewable changes: notes.md",
    ],
)
def test_formal_path_is_not_a_verdict(evidence: gate.Row, name: str) -> None:
    review = _review(evidence)
    evidence["pulls"].append(review)
    evidence["files"][0]["filename"] = name
    review["body"] = review["body"].replace("source.py", name)
    assert not gate.reason(PR)
    review["body"] += "\nReview in progress"
    assert gate.reason(PR)
    review["body"] = review["body"].replace("Review in progress", "<!-- recent_review_end -->")
    assert gate.reason(PR)


@pytest.mark.parametrize("count", ["two", "-1", "2", "1"])
def test_rejects_malformed_or_duplicate_inventory(count: str) -> None:
    label = "Files selected for processing: "
    heading = f"<summary>{label}{count}</summary>\n"
    panel = heading * (2 if count == "1" else 1) + "<dd>\n* `file`\n</dd>"
    with pytest.raises(ValueError):
        gate.providers._files(panel, label)
