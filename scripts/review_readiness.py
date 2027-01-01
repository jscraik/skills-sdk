"""Check required hosted reviews for one Skills SDK candidate. Local runs only inspect."""

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import review_providers as providers

Row = dict[str, Any]
REPO = "jscraik/skills-sdk"
CONTEXT = "review-readiness"
CODEX = "chatgpt-codex-connector[bot]"
RABBIT = "coderabbitai[bot]"
API_TIMEOUT = 12
EVALUATION_BUDGET = 120
_deadline: ContextVar[float | None] = ContextVar("evaluation_deadline", default=None)
COVERAGE = re.compile(r"^<!-- final_review_risk_coverage:([^\n]+) -->$", re.M)
THREADS = """query($number:Int!, $cursor:String) {
  repository(owner:"jscraik", name:"skills-sdk") {
    pullRequest(number:$number) {
      headRefOid baseRefOid isDraft state reviewDecision
      reviewThreads(first:100, after:$cursor) {
        nodes { isResolved comments(first:100) { nodes { createdAt lastEditedAt } pageInfo { hasNextPage } } }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}"""


@dataclass(frozen=True)
class Candidate:
    number: int
    head: str
    base: str
    draft: bool
    author: str
    fork: bool = False


def _targets_main(row: Row) -> bool:
    return (row["base"]["repo"]["full_name"], row["base"]["ref"]) == (REPO, "main")


def candidate(row: Row) -> Candidate:
    if not _targets_main(row):
        raise ValueError("unexpected target")
    if row["state"] != "open" or type(row["draft"]) is not bool:
        raise ValueError("expected open PR")
    fork = _from_fork(row["head"])
    return Candidate(row["number"], _sha(row["head"]), _sha(row["base"]), row["draft"], row["user"]["login"], fork)


def _from_fork(ref: Row) -> bool:
    return (ref.get("repo") or {}).get("fork") is True


def _sha(ref: Row) -> str:
    if not re.fullmatch("[a-f0-9]{40}", ref["sha"]):
        raise ValueError("invalid revision")
    return str(ref["sha"])


def _api(*arguments: str) -> Any:
    command = ["gh", "api", "--hostname", "github.com", *arguments]
    deadline = _deadline.get()
    timeout = API_TIMEOUT if deadline is None else min(API_TIMEOUT, deadline - monotonic())
    if timeout <= 0:
        raise subprocess.TimeoutExpired(command, EVALUATION_BUDGET)
    result = subprocess.run(command, check=True, capture_output=True, timeout=timeout)
    return json.loads(result.stdout)


def _pages(path: str, field: str = "") -> Iterator[Row]:
    pages = _api("--paginate", "--slurp", f"repos/{REPO}/{path}")
    if not pages:
        raise ValueError("missing inventory")
    for page in pages:
        records = page[field] if field else page
        if not isinstance(records, list):
            raise ValueError("incomplete inventory")
        yield from records


def _current(pr: Candidate) -> bool:
    # GitHub commit statuses are shared by all PRs using a SHA.
    rows = _pages("pulls?base=main&state=open&per_page=100")
    numbers = [row["number"] for row in rows if row["head"]["sha"] == pr.head]
    return numbers == [pr.number] and candidate(_api(f"repos/{REPO}/pulls/{pr.number}")) == pr


def _discussion(pr: Candidate, cursor: str) -> Row:
    args = ["graphql", "-f", f"query={THREADS}", "-F", f"number={pr.number}"]
    if cursor:
        args.extend(["-f", f"cursor={cursor}"])
    result = _api(*args)
    if result.get("errors"):
        raise ValueError("incomplete thread query")
    return result["data"]["repository"]["pullRequest"]


def _matches(pr: Candidate, row: Row) -> bool:
    return (
        row["state"] == "OPEN"
        and row["isDraft"] is False
        and row["headRefOid"] == pr.head
        and row["baseRefOid"] == pr.base
        and row["reviewDecision"] in (None, "APPROVED")
    )


def _clear(pr: Candidate, row: Row) -> bool:
    return _matches(pr, row) and all(t["isResolved"] is True for t in row["reviewThreads"]["nodes"])


def _changed(row: Row, original: str) -> str:
    timestamp = row[original]
    edited = row["lastEditedAt"]
    if not _fresh(timestamp, ""):
        raise ValueError("invalid finding timestamp")
    if edited is None:
        return str(timestamp)
    if not _fresh(edited, ""):
        raise ValueError("invalid edit timestamp")
    return str(max(timestamp, edited))


def _timestamps(threads: Row) -> list[str]:
    times: list[str] = []
    for thread in threads["nodes"]:
        comments = thread["comments"]
        if not comments["nodes"] or comments["pageInfo"]["hasNextPage"] is not False:
            raise ValueError("incomplete comment history")
        times.extend(_changed(c, "createdAt") for c in comments["nodes"])
    return times


def _threads_clear(pr: Candidate, findings: list[str]) -> bool:
    cursor = ""
    while True:
        row = _discussion(pr, cursor)
        threads = row["reviewThreads"]
        if not _clear(pr, row):
            return False
        findings.extend(_timestamps(threads))
        page = threads["pageInfo"]
        if page["hasNextPage"] is False:
            return True
        if page["endCursor"] in (None, "", cursor):
            raise ValueError("missing thread cursor")
        cursor = page["endCursor"]


def _rabbit(body: str, head: str) -> bool:
    records = COVERAGE.findall(body)
    if len(records) != 1 or not body.startswith("<!-- coderabbit-ai-generated:v1 -->"):
        return False
    coverage = json.loads(records[0], object_pairs_hook=providers.unique)
    return coverage == {"kind": "reviewed", "sourceCommitId": head, "coveredCommitId": head}


def _editor_matches(comment: Row, identity: int) -> bool:
    query = """query($id:ID!) { node(id:$id) { ... on IssueComment {
      body lastEditedAt editor { ... on Bot { databaseId } }
    } } }"""
    result = _api("graphql", "-f", f"query={query}", "-f", f"id={comment['node_id']}")
    node = result["data"]["node"]
    if result.get("errors") or node["body"] != comment["body"]:
        return False
    if node["lastEditedAt"] is None:
        return node["editor"] is None
    return (node["editor"] or {}).get("databaseId") == identity


def _reports(comments: list[Row], source: tuple[str, int, int], marker: str) -> list[Row]:
    rows = [c for c in comments if providers.trusted(c, *source) and marker in c["body"]]
    return _verified_report(rows, source[1])


def _verified_report(rows: list[Row], identity: int) -> list[Row]:
    return rows if len(rows) == 1 and _editor_matches(rows[0], identity) else []


def _fresh(timestamp: str, after: str) -> bool:
    return bool(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", timestamp)) and timestamp > after


class Pending(str):
    """A transient blocker. Other nonempty reasons fail closed."""


def _codex(pr: Candidate, comments: list[Row], after: str) -> str:
    source = (CODEX, 199175422, 1144995)
    reports = _reports(comments, source, "codex-review-state:")
    if len(reports) != 1:
        return Pending("Waiting for clean Codex code review")

    def receipt() -> bool:
        trusted = [c for c in comments if providers.trusted(c, *source)]
        row = providers.security_receipt(trusted, pr.head, after, reports[0]["body"])
        if not row or not _editor_matches(row, source[1]):
            return False
        return bool(_api(f"repos/{REPO}/commits/{pr.head[:10]}")["sha"] == pr.head)

    body = reports[0]["body"].replace("\r\n", "\n")
    return providers.codex(body, pr.head, after, (pr.number, REPO), receipt)


def _summaries(pr: Candidate, comments: list[Row], run: Row, after: str) -> str:
    reason = _codex(pr, comments, after)
    if reason:
        return Pending(reason)
    rabbit = _reports(comments, (RABBIT, 136622811, 347564), "final_review_risk_coverage:")
    if len(rabbit) != 1 or not _rabbit(rabbit[0]["body"].replace("\r\n", "\n"), pr.head):
        return Pending("Waiting for CodeRabbit coverage")
    return _coverage(pr, rabbit[0], run)


def _history(report: Row) -> list[Row]:
    return providers.fetch_history(_api, report)


def _coverage(pr: Candidate, report: Row, run: Row) -> str:
    body = report["body"].replace("\r\n", "\n")
    if "<!-- recent_review_start -->" in body:
        if not providers.publication(_history(report), run, pr.base, body):
            return "CodeRabbit report does not match the current check"
    elif not providers.conflict(body):
        reviews = list(_pages(f"pulls/{pr.number}/reviews?per_page=100"))
        body = providers.formal(reviews, run, pr.base, _comment_time)
    files = list(_pages(f"pulls/{pr.number}/files?per_page=100"))
    if not providers.coverage(body, files, pr.head):
        return "CodeRabbit coverage incomplete or contradictory"
    return ""


def _bound(run: Row, pr: Candidate) -> bool:
    link = f"https://app.coderabbit.ai/change-stack/{REPO}/pull/{pr.number}?"
    numbers = [item["number"] for item in run["pull_requests"]]
    associated = numbers == [pr.number] or (pr.fork and not numbers)
    return associated and link in run["output"]["summary"]


def _finished(run: Row, pr: Candidate) -> bool:
    return (
        run["head_sha"] == pr.head
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and run["output"]["summary"].startswith("Result: Success - Review completed\n")
        and _bound(run, pr)
    )


def _check_run(pr: Candidate, after: str) -> Row | None:
    path = f"commits/{pr.head}/check-runs?check_name=CodeRabbit&app_id=347564&filter=latest&per_page=100"
    runs = list(_pages(path, "check_runs"))
    if len(runs) != 1 or not _valid_check(runs[0], pr, after):
        return None
    return runs[0]


def _valid_check(run: Row, pr: Candidate, after: str) -> bool:
    if after and not _fresh(run["started_at"], after):
        return False
    return run["app"]["id"] == 347564 and run["name"] == "CodeRabbit" and _finished(run, pr)


def _provider_comment(review: Row, pr: Candidate, login: str) -> bool:
    if login not in (CODEX, RABBIT, providers.TESSL) or review["commit_id"] != pr.head:
        return False
    return review["state"] == "COMMENTED" and not _clean_comment(review, pr)


def _clean_comment(review: Row, pr: Candidate) -> bool:
    # Inline findings are tracked independently through reviewThreads.
    body = review.get("body")
    if not isinstance(body, str):
        return False
    if review["user"]["login"] == RABBIT:
        body = _rabbit_verdict(body.replace("\r\n", "\n"))
        if providers.clean_inventory(body, pr.base, pr.head):
            return True
    return body.strip() in ("", f"No findings for {pr.head}.", "No actionable comments were generated.")


def _rabbit_verdict(body: str) -> str:
    marker = "<!-- coderabbit-ai-generated:v1 -->"
    footer = "<!-- This is an auto-generated comment by CodeRabbit for review status -->"
    verdict = body.strip().removeprefix(marker).strip().removesuffix(footer).strip()
    if not verdict:
        return body
    return verdict


def _reconcile(blockers: set[str], review: Row, pr: Candidate, login: str, findings: list[str]) -> None:
    if review["state"] == "CHANGES_REQUESTED":
        blockers.add(login)
        findings.append(_comment_time(review))
    elif review["state"] == "APPROVED" and review["commit_id"] == pr.head:
        blockers.discard(login)
    elif _provider_comment(review, pr, login):
        findings.append(_comment_time(review))


def _comment_time(review: Row) -> str:
    query = """query($id:ID!) { node(id:$id) { ... on PullRequestReview {
      submittedAt lastEditedAt body
    } } }"""
    result = _api("graphql", "-f", f"query={query}", "-f", f"id={review['node_id']}")
    node = result["data"]["node"]
    if result.get("errors") or node["body"] != review["body"] or node["submittedAt"] != review["submitted_at"]:
        raise ValueError("review changed during evaluation")
    return _verified_time(review, node)


def _verified_time(review: Row, node: Row) -> str:
    login = (review.get("user") or {}).get("login")
    if login == providers.TESSL and node["lastEditedAt"] is not None and review.get("state") == "APPROVED":
        raise ValueError("edited Tessl approval")
    return _changed(node, "submittedAt")


def _dismissed_reviews(pr: Candidate) -> list[Row]:
    events = _pages(f"issues/{pr.number}/events?per_page=100")
    return [e["dismissed_review"] for e in events if e["event"] == "review_dismissed"]


def _dismissed_states(pr: Candidate, review: Row) -> list[str]:
    return [d["state"] for d in _dismissed_reviews(pr) if d["review_id"] == review["id"]]


def _original_review(pr: Candidate, review: Row) -> Row:
    if review["state"] != "DISMISSED":
        return review
    states = _dismissed_states(pr, review)
    if states == ["approved"]:
        return review
    if states == ["changes_requested"]:
        return dict(review, state="CHANGES_REQUESTED")
    if states == ["commented"]:
        return dict(review, state="COMMENTED")
    raise ValueError("missing or ambiguous dismissal history")


def _outstanding(pr: Candidate, findings: list[str]) -> bool:
    # The reviews endpoint returns reviews in chronological order.
    blockers: set[str] = set()
    for review in _pages(f"pulls/{pr.number}/reviews?per_page=100"):
        login = (review.get("user") or {}).get("login")
        if not login:
            return True
        _reconcile(blockers, _original_review(pr, review), pr, login, findings)
    return bool(blockers)


def reason(pr: Candidate) -> str:
    if pr.draft or pr.author in (CODEX, RABBIT, providers.TESSL):
        return Pending("Draft or reviewer is the author")
    findings: list[str] = []
    if _outstanding(pr, findings):
        return "Review needs reconciliation"
    if not _threads_clear(pr, findings):
        return "Open discussion, review decision or changed revision"
    return _evidence(pr, max(findings, default=""))


def _evidence(pr: Candidate, after: str) -> str:
    run = _check_run(pr, after)
    if not run:
        return Pending("CodeRabbit check missing or incomplete")
    reason = _summaries(pr, list(_pages(f"issues/{pr.number}/comments?per_page=100")), run, after)
    if reason:
        return reason
    return _tessl(pr, after)


def _tessl(pr: Candidate, after: str) -> str:
    reviews = list(_pages(f"pulls/{pr.number}/reviews?per_page=100"))
    path = f"commits/{pr.head}/check-runs?app_id=4850038&check_name=Tessl%20Reviewer&filter=latest&per_page=100"
    checks = list(_pages(path, "check_runs"))
    if len(checks) != 1 or not providers.approved(checks[0], pr.head, pr.number):
        return Pending("Waiting for successful Tessl check")
    if not providers.tessl(reviews, pr.head, after, checks[0], _comment_time):
        return Pending("Waiting for current Tessl approval")
    return ""


def _same_status(pr: Candidate, state: str, description: str) -> bool:
    try:
        rows = _api(f"repos/{REPO}/commits/{pr.head}/statuses?per_page=100")
        last = next(row for row in rows if row["context"] == CONTEXT)
        return (last["state"], last["description"], last["creator"]["login"]) == (
            state,
            description,
            "github-actions[bot]",
        )
    except (StopIteration, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        return False


def _publish(pr: Candidate, state: str, description: str) -> None:
    description = f"PR #{pr.number} on {pr.base[:12]}: {description}"
    if _same_status(pr, state, description):
        return
    fields = ("-f", f"state={state}", "-f", f"context={CONTEXT}", "-f", f"description={description}")
    _api(f"repos/{REPO}/statuses/{pr.head}", *fields)


def _blocked_state(message: str) -> str:
    return "pending" if isinstance(message, Pending) else "failure"


def _decision(pr: Candidate) -> tuple[str, str]:
    message = reason(pr)
    if message:
        return _blocked_state(message), message
    if not _current(pr):
        return "failure", "Candidate changed during evaluation"
    message = reason(pr)
    if not _current(pr):
        return "failure", "Candidate changed during evaluation"
    if message:
        return _blocked_state(message), message
    return "success", "Required reviews passed"


def _evaluate(pr: Candidate, publish: bool) -> bool:
    token = _deadline.set(monotonic() + EVALUATION_BUDGET)
    try:
        state, message = _decision(pr)
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"Review evidence error: {type(exc).__name__}", file=sys.stderr)
        state, message = "error", providers.error_message(exc)
    finally:
        _deadline.reset(token)
    print(f"{pr.number} {pr.head} {message}")
    if publish:
        _publish(pr, state, message)
    return state == "success"


def _publisher() -> bool:
    expected = f"{REPO}/.github/workflows/review-readiness.yml@refs/heads/main"
    return os.getenv("GITHUB_WORKFLOW_REF") == expected and os.getenv("GITHUB_REPOSITORY") == REPO


def _inventory_candidate(number: int, head: str) -> Candidate | None:
    row = _api(f"repos/{REPO}/pulls/{number}")
    if row["number"] != number or _sha(row["head"]) != head:
        raise ValueError("PR or head moved since inventory")
    if row["state"] == "closed" and _targets_main(row):
        return None
    return candidate(row)


def _load(number: int, publish: bool) -> Candidate | None:
    if not publish:
        return candidate(_api(f"repos/{REPO}/pulls/{number}"))
    head = _sha({"sha": os.environ["EXPECTED_HEAD"]})
    inventory = Candidate(number, head, "unknown", True, "")
    try:
        pr = _inventory_candidate(number, head)
        if pr is not None and os.getenv("GITHUB_EVENT_NAME") != "schedule":
            _publish(inventory, "pending", "Refreshing review evidence")
        return pr
    except (KeyError, TypeError, ValueError, subprocess.SubprocessError):
        _publish(inventory, "error", "Refresh PR inventory")
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.publish and not _publisher():
        parser.error("publication requires the trusted main workflow")
    pr = _load(args.pr, args.publish)
    if pr is None:
        print(f"Skipping closed PR #{args.pr}")
        return 0
    passed = _evaluate(pr, args.publish)
    return int(not any((passed, args.publish)))


if __name__ == "__main__":
    raise SystemExit(main())
