"""Synthetic provider records for the hosted review tests."""

import json

from scripts import review_readiness as gate

HEAD = "a" * 40
RECEIPT_FOOTER = (
    "<details> <summary>\u2139️ About Codex security reviews in GitHub</summary>\n"
    "<br/>\n"
    "\n"
    "This is an experimental Codex feature. Security reviews are triggered when:\n"
    '- You comment "@codex security review"\n'
    '- A regular code review gets triggered (for example, "@codex review" or when a PR is opened), '
    "and you\u2019re opted in so security review runs alongside code review\n"
    "\n"
    "Once complete, Codex will leave suggestions, or a comment if no findings are found.\n"
    "\n"
    "\n"
    "</details>"
)
RECEIPT_CASES = [
    "rerun",
    "clean",
    "app",
    "bot",
    "edited",
    "old",
    "duplicate",
    "head",
    "flag",
    "mixed",
    "dirty",
    "suffix",
    "sha",
    "editor",
]


def _comment(login: str, identity: int, app: int, body: str) -> gate.Row:
    return {
        "body": body,
        "user": {"id": identity, "type": "Bot", "login": login},
        "performed_via_github_app": {"id": app},
    }


def _codex(head: str = HEAD, findings: bool = False) -> gate.Row:
    state = {
        "commit_sha": head,
        "status": "completed",
        "has_any_findings": findings,
        "has_unresolved_findings": findings,
    }
    data = json.dumps({"code_review": state, "security_review": state})
    body = f"<!-- codex-pull-request-review-summary -->\n<!-- codex-review-state:v1 {data} -->"
    metadata = {"headSha": head, "repository": gate.REPO, "pullRequestNumber": 234, "status": "completed"}
    body += f"\n<!-- codex-security-review:v1 {json.dumps(metadata)} -->"
    body += _row("📝 **Code Review**", head) + _row("🔒 **Security Review**", head)
    return _comment(gate.CODEX, 199175422, 1144995, body)


def _row(label: str, head: str) -> str:
    stamp = "2026-02-01T00:00:00Z"
    return (
        f'\n| {label} | ✅ **Completed** <relative-time datetime="{stamp}">'
        f"{stamp}</relative-time> | `{head[:7]}` | New commits |"
    )


def _completed(time: str) -> gate.Row:
    report = _codex()
    report["updated_at"] = "2026-02-01T00:00:00Z"
    report["body"] = report["body"].replace("2026-02-01T00:00:00Z", time)
    return report


def _rabbit(head: str = HEAD) -> gate.Row:
    data = json.dumps({"kind": "reviewed", "sourceCommitId": head, "coveredCommitId": head})
    body = f"<!-- coderabbit-ai-generated:v1 -->\n<!-- final_review_risk_coverage:{data} -->"
    body += (
        f"\n<!-- recent_review_start -->\n- **Commit**: [{head[:7]}](<https://github.com/{gate.REPO}/commit/{head}>)"
        "\n- **Run ID**: `aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa`"
        f"\nReviewing files that changed from the base of the PR and between {'b' * 40} and {head}."
        "\n<summary><strong>Files selected for processing: 1</strong></summary>\n<dd>\n* `source.py`\n</dd>"
        "\n<!-- recent_review_end -->"
    )
    report = _comment(gate.RABBIT, 136622811, 347564, body)
    report["node_id"] = "comment"
    report["updated_at"] = "2026-12-27T01:42:45Z"
    return report


def _tessl() -> gate.Row:
    return {
        "id": 123,
        "user": {"login": "tessl-reviewer[bot]", "id": 325629464, "type": "Bot"},
        "state": "APPROVED",
        "body": (
            "<!-- tessl-code-review:workflow-run:v1 id=aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa -->\n"
            "<!-- tessl-code-review:result:v1 approved=true findings-total=0 findings-unplaced=0 -->"
        ),
        "submitted_at": "2026-02-01T00:00:00Z",
        "commit_id": HEAD,
    }


def _inventory(data: gate.Row, path: str) -> list[gate.Row]:
    if "/events?" in path:
        return _events(data)
    if "/files?" in path:
        return list(data["files"])
    if "app_id=4850038" in path:
        return list(data["tessl_checks"])
    if "/reviews?" in path:
        return [*data["pulls"], *data["approvals"]]
    return list(data[path.split("/")[0]])


def _events(data: gate.Row) -> list[gate.Row]:
    return list(data["events"] if "events" in data else data["issues"])


def _receipt(case: str) -> gate.Row:
    receipt = _codex()
    stamp = "2026-02-01T00:00:00Z"
    receipt.update(created_at=stamp, updated_at=stamp)
    receipt["body"] = (
        "<!-- codex-review-receipt:v1 -->\n\n### 🛡️ Codex Security Review\n\n"
        "Security review completed. No security issues were found in this pull request.\n\n"
        f"**Reviewed commit:** `{HEAD[:10]}`\n\n[View security finding report](https://chatgpt.com/codex/cloud/tasks/"
        f"task_e_{'a' * 32})\n\n_Only the user who started this review can view the report in Codex._\n\n"
        + RECEIPT_FOOTER
    )
    _alter_receipt(receipt, case)
    return receipt


def _alter_receipt(row: gate.Row, case: str) -> None:
    if case == "app":
        row["performed_via_github_app"] = None
    if case == "bot":
        row["user"]["id"] = 1
    if case == "edited":
        row["updated_at"] = "2026-02-01T00:00:01Z"
    if case == "old":
        row["created_at"] = row["updated_at"] = "2026-01-01T00:00:00Z"
    _alter_verdict(row, case)


def _alter_verdict(row: gate.Row, case: str) -> None:
    if case == "head":
        row["body"] = row["body"].replace(HEAD[:10], "b" * 10)
    if case == "dirty":
        row["body"] = row["body"].replace("No security", "Some security")
    if case == "suffix":
        row["body"] += "\nSecurity findings remain unresolved."
