"""Independent cases for the Skills SDK hosted review policy, without network access."""

import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from review_fixtures import _codex, _completed, _inventory, _rabbit, _tessl

from scripts import review_readiness as gate

HEAD = "a" * 40
BASE = "b" * 40
PR = gate.Candidate(234, HEAD, BASE, False, "writer")


def _check() -> gate.Row:
    summary = f"Result: Success - Review completed\nhttps://app.coderabbit.ai/change-stack/{gate.REPO}/pull/234?"
    return {
        "head_sha": HEAD,
        "app": {"id": 347564},
        "status": "completed",
        "conclusion": "success",
        "name": "CodeRabbit",
        "pull_requests": [{"number": 234}],
        "started_at": "2026-01-01T00:00:00Z",
        "completed_at": "2026-12-27T01:42:49Z",
        "output": {"summary": summary, "annotations_count": 0},
    }


def _threads() -> gate.Row:
    return {
        "state": "OPEN",
        "baseRefOid": BASE,
        "headRefOid": HEAD,
        "isDraft": False,
        "reviewDecision": None,
        "reviewThreads": {"nodes": [], "pageInfo": {"hasNextPage": False}},
    }


@pytest.fixture
def evidence(monkeypatch: pytest.MonkeyPatch) -> gate.Row:
    output: gate.Row = {"title": "Tessl Reviewer approved", "annotations_count": 0, "text": None}
    output["summary"] = "Review 123 is available on this pull request."
    check = dict(_check(), app={"id": 4850038}, name="Tessl Reviewer", output=output)
    check["external_id"] = "tessl-code-review-run:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    data: gate.Row = {"issues": [_codex(), _rabbit()], "commits": [_check()], "pulls": []}
    data.update(approvals=[_tessl()], tessl_checks=[check], files=[{"filename": "docs/source.md", "additions": 1}])
    monkeypatch.setattr(gate.providers, "codex_edits", lambda api, row: [])
    monkeypatch.setattr(gate, "_pages", lambda path, field="": iter(_inventory(data, path)))
    monkeypatch.setattr(gate, "_discussion", lambda pr, cursor: _threads())
    monkeypatch.setattr(gate, "_current", lambda pr: True)
    monkeypatch.setattr(gate, "_history", lambda row: [{"editedAt": row["updated_at"], "diff": row["body"]}])
    monkeypatch.setattr(gate, "_editor_matches", lambda comment, identity: True)
    monkeypatch.setattr(gate, "_comment_time", lambda review: review["submitted_at"])
    return data


@pytest.mark.parametrize(
    "comments", [[], [_codex()], [_rabbit()], [_codex(BASE), _rabbit()], [_codex(), _rabbit(BASE)]]
)
def test_wait_for_both_current_reviewers(evidence: gate.Row, comments: list[gate.Row]) -> None:
    evidence["issues"] = comments
    assert gate.reason(PR)


@pytest.mark.parametrize("conclusion", ["neutral", "skipped", "cancelled", "failure", "timed_out", None])
def test_incomplete_check_never_passes(evidence: gate.Row, conclusion: str | None) -> None:
    evidence["commits"][0]["conclusion"] = conclusion
    assert gate.reason(PR)


def test_check_success_without_review_is_insufficient(evidence: gate.Row) -> None:
    evidence["commits"][0]["output"]["summary"] = "Review skipped"
    assert gate.reason(PR)


@pytest.mark.parametrize("field", ["id", "login", "type"])
def test_untrusted_source(evidence: gate.Row, field: str) -> None:
    evidence["issues"][0]["user"][field] = "other"
    assert gate.reason(PR)


def test_clean_reviews_pass(evidence: gate.Row) -> None:
    assert gate._decision(PR)[0] == "success"


@pytest.mark.parametrize("body", ["", f"No findings for {HEAD}.", "No actionable comments were generated."])
def test_clean_review_does_not_expire_its_own_check(evidence: gate.Row, body: str) -> None:
    review = {"user": {"login": gate.RABBIT}, "commit_id": HEAD, "state": "COMMENTED", "body": body}
    review["submitted_at"] = "2026-01-02T00:00:00Z"
    evidence["pulls"] = [review]
    evidence["commits"][0]["started_at"] = "2026-01-01T00:00:00Z"
    assert gate._decision(PR)[0] == "success"
    review["body"] = body + "\nUnresolved finding"
    assert gate.reason(PR) == "CodeRabbit check missing or incomplete"


def _review_workflows() -> tuple[gate.Row, gate.Row]:
    root = Path(__file__).parents[1] / ".github/workflows"
    signal = yaml.load((root / "review-signal.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    publisher = yaml.load((root / "review-readiness.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    return signal, publisher


def test_pr_events_use_only_the_unprivileged_signal() -> None:
    signal, publisher = _review_workflows()
    assert "pull_request_target" not in signal["on"] and "pull_request_target" not in publisher["on"]
    assert "pull_request" not in publisher["on"]
    assert "github.event_name == 'pull_request' ||" in signal["run-name"]
    assert "permissions" not in signal["jobs"]["signal"]
    assert publisher["jobs"]["evaluate"]["steps"][0]["with"]["ref"] == "refs/heads/main"


def test_main_pr_activity_requests_refresh() -> None:
    signal, _ = _review_workflows()
    assert signal["on"]["pull_request"]["branches"] == ["main"]
    assert set(signal["on"]["pull_request"]["types"]) == {
        "opened",
        "reopened",
        "synchronize",
        "ready_for_review",
        "converted_to_draft",
        "edited",
        "review_requested",
        "review_request_removed",
    }


def test_review_signal_only_wakes_trusted_publisher() -> None:
    signal, publisher = _review_workflows()
    assert signal["permissions"] == {}
    assert set(signal["on"]) == {"pull_request", "pull_request_review", "pull_request_review_comment"}
    assert signal["jobs"]["signal"]["steps"] == [{"run": 'echo "Review activity received"'}]
    assert publisher["on"]["workflow_run"] == {"workflows": [signal["name"]], "types": ["completed"]}
    condition = publisher["jobs"]["inventory"]["if"]
    assert "github.ref == 'refs/heads/main'" in condition
    assert "/scripts/review_risk.py" in publisher["jobs"]["evaluate"]["steps"][0]["with"]["sparse-checkout"]
    for identity in (199175422, 136622811, 154467285):
        assert f"github.event.comment.user.id == {identity}" in condition
    _assert_refresh_routes(signal["run-name"], condition)


def _assert_refresh_routes(run_name: str, condition: str) -> None:
    assert "github.event.review.state == 'changes_requested'" in run_name
    assert "|| 'Ordinary review activity'" in run_name
    assert (
        "(github.event_name != 'workflow_run' || github.event.workflow_run.event == 'pull_request' || "
        "github.event.workflow_run.display_title == 'Refresh review evidence')"
    ) in " ".join(condition.split())
    assert "github.event.action != 'edited'" not in condition


@pytest.mark.parametrize(
    "login,body",
    [
        (gate.CODEX, "<!-- codex-review-receipt:v1 -->\nHere are some automated review suggestions"),
        (gate.RABBIT, "<!-- coderabbit-ai-generated:v1 -->\nPre-merge checks: Governance Parity warning"),
    ],
)
def test_provider_wrapper_does_not_clear_findings(evidence: gate.Row, login: str, body: str) -> None:
    review = {"user": {"login": login}, "commit_id": HEAD, "state": "COMMENTED", "body": body}
    review["submitted_at"] = "2026-01-02T00:00:00Z"
    evidence["pulls"] = [review]
    evidence["commits"][0]["started_at"] = "2026-01-01T00:00:00Z"
    assert gate.reason(PR) == "CodeRabbit check missing or incomplete"


def test_empty_check_association_only_for_bound_fork(evidence: gate.Row) -> None:
    fork = gate.Candidate(234, HEAD, BASE, False, "writer", fork=True)
    run = evidence["commits"][0]
    run["pull_requests"] = []
    assert gate.reason(PR)
    assert not gate.reason(fork)
    run["pull_requests"] = [{"number": 235}]
    assert gate.reason(fork)
    run["pull_requests"] = []
    run["output"]["summary"] = run["output"]["summary"].replace("234?", "235?")
    assert gate.reason(fork)


def test_review_arriving_during_evaluation(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    def changed(pr: gate.Candidate) -> bool:
        evidence["pulls"].append(
            {"state": "CHANGES_REQUESTED", "user": {"login": "alice"}, "submitted_at": "2026-01-01T00:00:00Z"}
        )
        return True

    monkeypatch.setattr(gate, "_current", changed)
    assert gate._decision(PR)[0] == "failure"


def test_resolved_thread_missing_history(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    row = _threads()
    row["reviewThreads"]["nodes"] = [{"isResolved": True}]
    monkeypatch.setattr(gate, "_discussion", lambda pr, cursor: row)
    publish = Mock()
    monkeypatch.setattr(gate, "_publish", publish)
    assert not gate._evaluate(PR, True)
    publish.assert_called_once_with(PR, "error", "Review evidence unavailable or malformed")


def test_findings_block_even_after_resolution(evidence: gate.Row) -> None:
    evidence["issues"][0] = _codex(findings=True)
    assert gate.reason(PR)


def test_unresolved_later_page(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = _threads(), _threads()
    first["reviewThreads"]["pageInfo"] = {"hasNextPage": True, "endCursor": "next"}
    second["reviewThreads"]["nodes"] = [{"isResolved": False}]
    monkeypatch.setattr(gate, "_discussion", Mock(side_effect=[first, second]))
    assert gate.reason(PR)


def test_thread_opened_during_last_inventory(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    row = _threads()
    inventory = gate._outstanding

    def read_reviews(pr: gate.Candidate, findings: list[str]) -> bool:
        if reads.call_count == 2:
            row["reviewThreads"]["nodes"] = [{"isResolved": False}]
        return inventory(pr, findings)

    reads = Mock(side_effect=read_reviews)
    monkeypatch.setattr(gate, "_outstanding", reads)
    monkeypatch.setattr(gate, "_discussion", lambda pr, cursor: row)
    assert gate._decision(PR) == ("failure", "Open discussion, review decision or changed revision")


def test_push_during_evaluation(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "_current", lambda pr: False)
    assert gate._decision(PR)[0] != "success"


def test_outage(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "_discussion", Mock(side_effect=subprocess.TimeoutExpired("gh", 1)))
    publish = Mock()
    monkeypatch.setattr(gate, "_publish", publish)
    assert not gate._evaluate(PR, True)
    assert publish.call_args.args[1] == "error"


def test_new_review_blocks(evidence: gate.Row) -> None:
    evidence["pulls"] = [
        {
            "state": "CHANGES_REQUESTED",
            "commit_id": HEAD,
            "user": {"login": "alice"},
            "submitted_at": "2026-01-02T00:00:00Z",
            "body": "Fix the missing check",
        }
    ]
    assert gate.reason(PR) == "Review needs reconciliation"


def test_evaluation_timeout_preserves_time_to_publish(monkeypatch: pytest.MonkeyPatch) -> None:
    request = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="{}"))
    monkeypatch.setattr(gate, "monotonic", Mock(side_effect=[0, 119, 120]))
    monkeypatch.setattr(gate.subprocess, "run", request)

    def slow_decision(pr: gate.Candidate) -> tuple[str, str]:
        gate._api("first")
        gate._api("past-deadline")
        raise AssertionError("Expired evidence collection should have stopped")

    monkeypatch.setattr(gate, "_decision", slow_decision)
    assert not gate._evaluate(PR, True)
    assert [call.kwargs["timeout"] for call in request.call_args_list] == [1, 12, 12]
    assert "state=error" in request.call_args.args[0]


def test_wrapped_rabbit_verdict() -> None:
    wrapper = (
        "<!-- coderabbit-ai-generated:v1 -->\n{}\n"
        "<!-- This is an auto-generated comment by CodeRabbit for review status -->"
    )
    verdict = "No actionable comments were generated."
    review = {"user": {"login": gate.RABBIT}, "body": wrapper.format(verdict)}
    assert gate._clean_comment(review, PR)
    review["body"] = wrapper.format(verdict + "\nPre-merge warning")
    assert not gate._clean_comment(review, PR)


def test_draft_never_publishes_success(evidence: gate.Row) -> None:
    assert gate.reason(gate.Candidate(234, HEAD, BASE, True, "writer"))


def test_workflow_checks_out_only_main() -> None:
    path = Path(__file__).parents[1] / ".github/workflows/review-readiness.yml"
    job = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["evaluate"]
    checkout, run = job["steps"]
    assert checkout["with"]["ref"] == "refs/heads/main"
    assert checkout["with"]["persist-credentials"] is False
    assert run["run"] == 'python3 -I -B scripts/review_readiness.py --pr "$NUMBER" --publish'
    assert [key for key, value in job["permissions"].items() if value == "write"] == ["statuses"]


@pytest.mark.parametrize("field", ["headRefOid", "baseRefOid"])
def test_revision_drift(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    row = _threads()
    row[field] = "c" * 40
    monkeypatch.setattr(gate, "_discussion", lambda pr, cursor: row)
    assert gate.reason(PR)


def test_duplicate_summary_is_ambiguous(evidence: gate.Row) -> None:
    evidence["issues"].append(_codex())
    assert gate.reason(PR)


def test_ambiguous_json_blocks(evidence: gate.Row) -> None:
    comment = evidence["issues"][0]
    comment["body"] = comment["body"].replace('"status":', '"status":"running","status":')
    assert not gate._evaluate(PR, False)


def test_publisher_identity(evidence: gate.Row) -> None:
    evidence["issues"][1]["performed_via_github_app"]["id"] = 1
    assert gate.reason(PR)


def test_repeated_status_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    row = {"context": gate.CONTEXT, "state": "pending", "creator": {"login": "github-actions[bot]"}}
    row["description"] = f"PR #234 on {BASE[:12]}: Waiting"
    api = Mock(return_value=[row])
    monkeypatch.setattr(gate, "_api", api)
    gate._publish(PR, "pending", "Waiting")
    api.assert_called_once()


def test_status_targets_pr_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    api = Mock(return_value=[])
    monkeypatch.setattr(gate, "_api", api)
    gate._publish(PR, "pending", "Waiting")
    args = api.call_args.args
    assert args[0] == f"repos/jscraik/skills-sdk/statuses/{HEAD}"
    assert "context=review-readiness" in args
    assert "state=pending" in args


def test_untrusted_workflow_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", gate.REPO)
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", f"{gate.REPO}/.github/workflows/review-readiness.yml@refs/heads/test")
    assert not gate._publisher()


def test_shared_commit_is_ambiguous(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"number": number, "head": {"sha": HEAD}} for number in (234, 235)]
    monkeypatch.setattr(gate, "_pages", lambda path: iter(rows))
    assert not gate._current(PR)


@pytest.mark.parametrize("failure", ["schedule", "inventory", "pending"])
def test_inventory_failure_invalidates_status(monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule" if failure == "schedule" else "workflow_run")
    monkeypatch.setenv("EXPECTED_HEAD", HEAD)
    monkeypatch.setattr(gate, "_api", Mock(side_effect=subprocess.TimeoutExpired("gh", 1)))
    publish = Mock(side_effect=[subprocess.TimeoutExpired("gh", 1), None] if failure == "pending" else None)
    monkeypatch.setattr(gate, "_publish", publish)
    with pytest.raises(subprocess.TimeoutExpired):
        gate._load(234, True)
    states = ["error"] if failure == "schedule" else ["pending", "error"]
    assert [call.args[1] for call in publish.call_args_list] == states
    assert publish.call_args.args[0].head == HEAD


@pytest.mark.parametrize("source", ["alice", gate.RABBIT])
def test_superseded_review(evidence: gate.Row, source: str) -> None:
    original = {
        "state": "CHANGES_REQUESTED",
        "user": {"login": source},
        "commit_id": HEAD,
        "submitted_at": "2026-01-02T00:00:00Z",
    }
    approval = dict(original, state="APPROVED", submitted_at="2026-01-03T00:00:00Z")
    evidence["pulls"] = [original, dict(approval, user={"login": "bob"})]
    assert gate.reason(PR)
    evidence["pulls"].append(approval)
    _assert_freshness_required(evidence)
    evidence["pulls"].append(original)
    assert gate.reason(PR)


def _assert_freshness_required(evidence: gate.Row) -> None:
    evidence["issues"][0] = _completed("2026-01-01T00:00:00Z")
    evidence["commits"][0]["started_at"] = "2026-01-01T00:00:00Z"
    assert gate.reason(PR) == "CodeRabbit check missing or incomplete"
    evidence["commits"][0]["started_at"] = "2026-01-04T00:00:00Z"
    assert gate.reason(PR) == "Waiting for clean Codex code review"
    evidence["issues"][0] = _completed("2026-01-04T00:00:00Z")
    assert not gate.reason(PR)


def test_late_finding_needs_fresh_evidence(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    row = _threads()
    comment: gate.Row = {"createdAt": "2026-01-02T00:00:00Z", "lastEditedAt": None}
    comments = {"nodes": [comment], "pageInfo": {"hasNextPage": False}}
    row["reviewThreads"]["nodes"] = [{"isResolved": True, "comments": comments}]
    monkeypatch.setattr(gate, "_discussion", lambda pr, cursor: row)
    evidence["issues"][0] = _completed(comment["createdAt"])
    evidence["commits"][0]["started_at"] = "2026-01-03T00:00:00Z"
    assert gate.reason(PR) == "Waiting for clean Codex code review"
    evidence["issues"][0] = _completed("2026-01-03T00:00:00Z")
    evidence["commits"][0]["started_at"] = comment["createdAt"]
    assert gate.reason(PR) == "CodeRabbit check missing or incomplete"
    evidence["commits"][0]["started_at"] = "2026-01-03T00:00:00Z"
    assert not gate.reason(PR)


@pytest.mark.parametrize("login", [gate.CODEX, gate.RABBIT])
def test_comment_needs_fresh_reviews_without_formal_approval(evidence: gate.Row, login: str) -> None:
    review = {"commit_id": HEAD, "user": {"login": login}, "state": "COMMENTED", "submitted_at": "2026-01-02T00:00:00Z"}
    evidence["pulls"] = [review]
    evidence["issues"][0] = _completed("2026-01-03T00:00:00Z")
    evidence["commits"][0]["started_at"] = "2026-01-01T00:00:00Z"
    assert gate.reason(PR)
    evidence["commits"][0]["started_at"] = "2026-01-03T00:00:00Z"
    assert gate._decision(PR)[0] == "success"
    evidence["pulls"].insert(0, dict(review, state="CHANGES_REQUESTED"))
    assert gate.reason(PR) == "Review needs reconciliation"


@pytest.mark.parametrize("login", [gate.CODEX, gate.RABBIT])
@pytest.mark.parametrize("requested", [True, False])
def test_approval_keeps_comment_freshness(evidence: gate.Row, login: str, requested: bool) -> None:
    review = {"commit_id": HEAD, "user": {"login": login}, "state": "COMMENTED", "submitted_at": "2026-01-02T00:00:00Z"}
    if requested:
        evidence["pulls"].append(dict(review, state="CHANGES_REQUESTED"))
    evidence["pulls"].extend([review, dict(review, state="APPROVED", submitted_at="2026-01-03T00:00:00Z")])
    _assert_freshness_required(evidence)


@pytest.mark.parametrize("editor_id,edited", [(None, True), (42, True), (199175422, True), (None, False), (42, False)])
def test_latest_editor(monkeypatch: pytest.MonkeyPatch, editor_id: int | None, edited: bool) -> None:
    stamp = "2026-01-01T00:00:00Z" if edited else None
    node = {"body": "report", "lastEditedAt": stamp, "editor": None if editor_id is None else {"databaseId": editor_id}}
    response: gate.Row = {"data": {"node": node}}
    monkeypatch.setattr(gate, "_api", Mock(return_value=response))
    comment = {"body": "report", "node_id": "test"}
    assert gate._editor_matches(comment, 199175422) is (editor_id == 199175422 if edited else editor_id is None)
    assert not gate._editor_matches(dict(comment, body="changed"), 199175422)
    response["errors"] = [{"message": "partial query response"}]
    assert not gate._editor_matches(comment, 199175422)


def test_dismissal_preserves_change_request(evidence: gate.Row) -> None:
    review = {"id": 7, "state": "DISMISSED", "user": {"login": "alice"}, "submitted_at": "2026-01-02T00:00:00Z"}
    evidence["pulls"] = [review]
    event = {"review_id": 7, "state": "changes_requested"}
    evidence["issues"].append({"event": "review_dismissed", "dismissed_review": event})
    evidence["issues"] = [dict(row, event=row.get("event", "other")) for row in evidence["issues"]]
    assert gate.reason(PR) == "Review needs reconciliation"
    event["review_id"] = 8
    with pytest.raises(ValueError, match="dismissal history"):
        gate._outstanding(PR, [])


def test_earlier_comment_edit_sets_cutoff() -> None:
    first = {"createdAt": "2026-01-01T00:00:00Z", "lastEditedAt": "2026-01-04T00:00:00Z"}
    second = {"createdAt": "2026-01-02T00:00:00Z", "lastEditedAt": None}
    comments: gate.Row = {"nodes": [first, second], "pageInfo": {"hasNextPage": False}}
    threads = {"nodes": [{"comments": comments}]}
    assert max(gate._timestamps(threads)) == first["lastEditedAt"]
    comments["pageInfo"]["hasNextPage"] = True
    with pytest.raises(ValueError):
        gate._timestamps(threads)


def test_review_edit_time(monkeypatch: pytest.MonkeyPatch) -> None:
    node = {"body": "finding", "submittedAt": "2026-01-01T00:00:00Z", "lastEditedAt": "2026-01-04T00:00:00Z"}
    monkeypatch.setattr(gate, "_api", Mock(return_value={"data": {"node": node}}))
    review = {"node_id": "review", "submitted_at": node["submittedAt"], "body": "finding"}
    assert gate._comment_time(review) == node["lastEditedAt"]
    node["body"] = "changed"
    with pytest.raises(ValueError):
        gate._comment_time(review)


def test_duplicate_head_during_final_pass(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "_current", Mock(side_effect=[True, False]))
    assert gate._decision(PR) == ("failure", "Candidate changed during evaluation")


def test_final_pass_preserves_waiting_reason(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    message = gate.Pending("Awaiting a new review")
    assert gate._blocked_state("Waiting for unrecognised evidence") == "failure"
    monkeypatch.setattr(gate, "reason", Mock(side_effect=["", message]))
    assert gate._decision(PR) == ("pending", message)


def test_dismissed_comment_preserves_original_finding(evidence: gate.Row, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "_dismissed_reviews", lambda pr: [{"review_id": 7, "state": "commented"}])
    review = {"id": 7, "state": "DISMISSED", "user": {"login": gate.RABBIT}, "commit_id": HEAD}
    evidence["pulls"] = [dict(review, submitted_at="2026-01-02T00:00:00Z", body="finding")]
    _assert_freshness_required(evidence)
