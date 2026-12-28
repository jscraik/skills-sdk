"""Validate provider evidence for the trusted SDK review publisher."""

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

Row = dict[str, Any]
TESSL = "tessl-reviewer[bot]"
RESULT = "<!-- tessl-code-review:result:v1 approved=true findings-total=0 findings-unplaced=0 -->"


def unique(pairs: list[tuple[str, Any]]) -> Row:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate evidence key")
    return result


def _clean(state: Row, head: str) -> bool:
    return (
        state["commit_sha"] == head
        and state["status"] == "completed"
        and state["has_any_findings"] is False
        and state["has_unresolved_findings"] is False
    )


def _rows(body: str, prefix: str) -> list[str]:
    return [line for line in body.splitlines() if line.startswith(prefix)]


def completed(body: str, label: str, head: str, after: str) -> bool:
    prefix = f"| {label} |"
    rows = _rows(body, prefix)
    pattern = (
        re.escape(prefix) + r' ✅ \*\*Completed\*\* <relative-time datetime="'
        r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z)">\1</relative-time> \| `([a-f0-9]{7,40})` \| [^|]+ \|'
    )
    match = re.fullmatch(pattern, rows[0]) if len(rows) == 1 else None
    if not (match and head.startswith(match[2])):
        return False
    completed = datetime.fromisoformat(match[1])
    return not after or completed >= datetime.fromisoformat(after) + timedelta(seconds=1)


def _marker(body: str, name: str) -> Row:
    prefix = f"<!-- {name}:v1 "
    rows = _rows(body, prefix)
    if body.count(f"{name}:") != 1 or len(rows) != 1 or not rows[0].endswith(" -->"):
        return {}
    value = json.loads(rows[0][len(prefix) : -4], object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("invalid review record")
    return value


def codex(body: str, head: str, after: str, number: int, repo: str) -> str:
    code = "Waiting for clean Codex code review"
    if not body.startswith("<!-- codex-pull-request-review-summary -->\n<!-- codex-review-state:v1 "):
        return code
    state = _marker(body, "codex-review-state")
    if not _clean(state["code_review"], head) or not completed(body, "📝 **Code Review**", head, after):
        return code
    return _security(body, head, after, number, repo)


def _security(body: str, head: str, after: str, number: int, repo: str) -> str:
    security = _marker(body, "codex-security-review")
    state = _marker(body, "codex-review-state")
    if not _security_matches(security, number, repo, head):
        return "Waiting for current Codex Security metadata"
    if not _clean(state["security_review"], head) or not completed(body, "🔒 **Security Review**", head, after):
        return "Waiting for clean Codex Security review"
    return ""


def _security_matches(record: Row, number: int, repo: str, head: str) -> bool:
    return (
        record.get("repository") == repo
        and type(record.get("pullRequestNumber")) is int
        and record["pullRequestNumber"] == number
        and record.get("headSha") == head
        and record.get("status") == "completed"
    )


def tessl(reviews: list[Row], head: str, after: str, check: Row, submitted: Callable[[Row], str]) -> bool:
    rows = [row for row in reviews if (row["user"]["login"], row["commit_id"]) == (TESSL, head)]
    if not rows:
        return False
    row = rows[-1]
    message = f"Review {row['id']} is available on this pull request."
    if check["output"]["summary"] != message:
        return False
    return _verified(row, check, after, submitted)


def _verified(row: Row, check: Row, after: str, submitted: Callable[[Row], str]) -> bool:
    token = check["external_id"].removeprefix("tessl-code-review-run:")
    marker = f"<!-- tessl-code-review:workflow-run:v1 id={token} -->"
    return (
        _approval(row, after)
        and submitted(row) == row["submitted_at"]
        and row["body"].count("tessl-code-review:workflow-run:") == 1
        and marker in row["body"].splitlines()
    )


def _approval(row: Row, after: str) -> bool:
    identity = (row["user"]["id"], row["user"]["type"], row["state"])
    return (
        identity == (325629464, "Bot", "APPROVED")
        and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", row["submitted_at"]) is not None
        and row["submitted_at"] > after
        and row["body"].count("tessl-code-review:result:") == 1
        and RESULT in row["body"].splitlines()
    )


def approved(check: Row, head: str, number: int) -> bool:
    identity = (check["head_sha"], check["name"], check["app"]["id"])
    return (
        identity == (head, "Tessl Reviewer", 4850038)
        and (check["status"], check["conclusion"]) == ("completed", "success")
        and _clean_output(check)
        and [pr["number"] for pr in check["pull_requests"]] in ([], [number])
    )


def _clean_output(check: Row) -> bool:
    output = check["output"]
    return (
        output["title"] == "Tessl Reviewer approved"
        and output["text"] is None
        and output["annotations_count"] == 0
        and re.fullmatch(r"tessl-code-review-run:[0-9a-f-]{36}", check["external_id"]) is not None
    )


EDITS = """query($id:ID!) {node(id:$id) {... on IssueComment {
    body isMinimized includesCreatedEdit userContentEdits(first:100) {
      totalCount pageInfo { hasNextPage }
      nodes { id editedAt deletedAt diff editor { ... on Bot { databaseId } } }
    }
}}}"""


def history(node: Row, report: Row) -> list[Row]:
    edits = node["userContentEdits"]
    rows: list[Row] = edits["nodes"]
    _complete(node, edits, rows)
    if not rows or not _same_source(rows[0], node, report):
        raise ValueError("CodeRabbit summary changed")
    _check_edits(rows)
    return rows


def _complete(node: Row, edits: Row, rows: list[Row]) -> None:
    if node["isMinimized"] is not False or node["includesCreatedEdit"] is not True:
        raise ValueError("incomplete CodeRabbit history")
    if edits["pageInfo"]["hasNextPage"] is not False or len(rows) != edits["totalCount"]:
        raise ValueError("truncated CodeRabbit history")


def _same_source(latest: Row, node: Row, report: Row) -> bool:
    return latest["diff"] == node["body"] == report["body"] and latest["editedAt"] == report["updated_at"]


def _check_edits(rows: list[Row]) -> None:
    for row in rows:
        _verify_editor(row)
    _edit_order(rows)


def _edit_order(rows: list[Row]) -> None:
    times = [row["editedAt"] for row in rows]
    if times != sorted(set(times), reverse=True):
        raise ValueError("ambiguous edit order")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("duplicate edit")


def _verify_editor(row: Row) -> None:
    if row["deletedAt"] is not None or row["editor"]["databaseId"] != 136622811 or not row["diff"]:
        raise ValueError("untrusted CodeRabbit edit")
    datetime.fromisoformat(row["editedAt"])


def _panel(body: str) -> str:
    return body.partition("<!-- recent_review_start -->")[2].partition("<!-- recent_review_end -->")[0]


def _introduced(rows: list[Row], panel: str) -> str:
    keys = re.findall(r"^- \*\*Run ID\*\*: `([0-9a-f-]{36})`$", panel, re.MULTILINE)
    if len(keys) != 1:
        return ""
    index = 0
    while index + 1 < len(rows) and _panel(rows[index + 1]["diff"]) == panel:
        index += 1
    return _first_use(rows, index, keys[0])


def _first_use(rows: list[Row], index: int, key: str) -> str:
    if any(key in _panel(row["diff"]) for row in rows[index + 1 :]):
        return ""
    return str(rows[index]["editedAt"])


def publication(rows: list[Row], run: Row, base: str) -> bool:
    # The check and review panel have different identifiers. Time the
    # introduction of this run, never a metadata refresh of the comment.
    head = run["head_sha"]
    span = f"Reviewing files that changed from the base of the PR and between {base} and {head}."
    panel = _panel(rows[0]["diff"])
    return (
        run["started_at"] < _introduced(rows, panel) <= run["completed_at"]
        and panel.splitlines().count(span) == 1
        and run["output"]["annotations_count"] == 0
    )


def _files(panel: str, label: str) -> set[str]:
    if label not in panel:
        return set()
    before, _, tail = panel.partition(label)
    count, _, section = tail.partition("</strong></summary>")
    if not before.endswith((" ", "<strong>")) or label in tail or not count.isdecimal():
        raise ValueError("ambiguous CodeRabbit file list")
    return _paths(section, int(count))


def _paths(section: str, count: int) -> set[str]:
    paths, end, _ = section.partition("</dd>")
    names = [line[2:].removeprefix("`").removesuffix("`") for line in paths.splitlines() if line.startswith("* ")]
    if not end:
        raise ValueError("truncated file list")
    return _distinct(names, count)


def _distinct(names: list[str], count: int) -> set[str]:
    if not 0 < len(set(names)) == len(names) == count:
        raise ValueError("incomplete CodeRabbit file list")
    return set(names)


def coverage(body: str, files: list[Row], head: str) -> bool:
    start, end = "<!-- recent_review_start -->", "<!-- recent_review_end -->"
    if body.count(start) != 1 or body.count(end) != 1 or body.index(end) < body.index(start):
        return False
    panel = body.split(start)[1].split(end)[0]
    selected = _files(panel, "Files selected for processing: ")
    skipped = _files(panel, "Files with no reviewable changes: ")
    return _checked_panel(files, selected, skipped, f"/commit/{head}>" in panel, body)


def _checked_panel(files: list[Row], selected: set[str], skipped: set[str], bound: bool, body: str) -> bool:
    if not bound or _conflict(body):
        return False
    return _matches_inventory(files, selected, skipped)


def _matches_inventory(files: list[Row], selected: set[str], skipped: set[str]) -> bool:
    names = {row["filename"] for row in files}
    if not 0 < len(names) == len(files) < 3000:
        return False
    return selected == names and skipped <= _deletions(files)


def _deletions(files: list[Row]) -> set[str]:
    return {row["filename"] for row in files if row["additions"] == 0 and row["deletions"] > 0}


def _conflict(body: str) -> bool:
    pattern = (
        r"no coderabbit verdict|(?:sdk|full|coderabbit) review[^\n]{0,160}\bpending\b|"
        r"files (?:skipped|ignored|excluded)|review (?:skipped|in progress)|"
        r"actionable comments (?:posted|generated):\s*[1-9]"
    )
    return re.search(pattern, body, re.IGNORECASE) is not None
