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


class MissingCodexField(ValueError):
    """An absent review field identified by a fixed schema label."""


def error_message(error: Exception) -> str:
    if isinstance(error, MissingCodexField):
        return f"Missing Codex field {error}"
    return "Review evidence unavailable or malformed"


def _review_state(record: Row, section: str) -> Row:
    state = record.get(section)
    if not isinstance(state, dict):
        raise MissingCodexField(section)
    for key in ("commit_sha", "status", "has_any_findings", "has_unresolved_findings"):
        if key not in state:
            raise MissingCodexField(f"{section}.{key}")
    return state


def _clean(state: Row, head: str) -> bool:
    return (
        state["commit_sha"] == head
        and state["status"] == "completed"
        and state["has_any_findings"] is False
        and state["has_unresolved_findings"] is False
    )


def _rows(body: str, prefix: str) -> list[str]:
    return [line for line in body.splitlines() if line.startswith(prefix)]


def completion_time(body: str, label: str, head: str) -> datetime | None:
    prefix = f"| {label} |"
    rows = _rows(body, prefix)
    pattern = (
        re.escape(prefix) + r' ✅ \*\*Completed\*\* <relative-time datetime="'
        r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z)">\1</relative-time> \| `([a-f0-9]{7,40})` \| [^|]+ \|'
    )
    match = re.fullmatch(pattern, rows[0]) if len(rows) == 1 else None
    return datetime.fromisoformat(match[1]) if match and head.startswith(match[2]) else None


def completed(body: str, label: str, head: str, after: str) -> bool:
    stamp = completion_time(body, label, head)
    return stamp is not None and (not after or stamp >= datetime.fromisoformat(after) + timedelta(seconds=1))


def _marker(body: str, name: str) -> Row:
    prefix = f"<!-- {name}:v1 "
    rows = _rows(body, prefix)
    if body.count(f"{name}:") != 1 or len(rows) != 1 or not rows[0].endswith(" -->"):
        return {}
    value = json.loads(rows[0][len(prefix) : -4], object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("invalid review record")
    return value


def codex(body: str, head: str, after: str) -> str:
    code = "Waiting for clean Codex code review"
    if not body.startswith("<!-- codex-pull-request-review-summary -->\n<!-- codex-review-state:v1 "):
        return code
    record = _marker(body, "codex-review-state")
    state = _review_state(record, "code_review")
    if not _clean(state, head) or not completed(body, "📝 **Code Review**", head, after):
        return code
    return _security(record.get("security_review"))


def _security(review: object) -> str:
    """Optional evidence can raise a concern but never grants review credit."""
    if review is None:
        return ""
    if not isinstance(review, dict):
        raise ValueError("invalid security review")
    found = review.get("has_any_findings")
    unresolved = review.get("has_unresolved_findings")
    if _unresolved(found, unresolved):
        return "Unresolved Codex Security findings"
    return ""


def _unresolved(found: object, unresolved: object) -> bool:
    _validate_flag(found)
    _validate_flag(unresolved)
    return unresolved is True or (found is True and unresolved is not False)


def _validate_flag(flag: object) -> None:
    if flag is not None and type(flag) is not bool:
        raise ValueError("invalid security finding flag")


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


EDITS = """query($id:ID!, $cursor:String) {node(id:$id) {... on IssueComment {
    body createdAt lastEditedAt updatedAt isMinimized includesCreatedEdit userContentEdits(first:100,after:$cursor) {
      totalCount pageInfo { hasNextPage endCursor }
      nodes { id editedAt deletedAt diff editor { ... on Bot { databaseId } } }
    }
}}}"""


def _page(api: Callable[..., Any], report: Row, cursor: str = "") -> Row:
    args = ["graphql", "-f", f"query={EDITS}", "-f", f"id={report['node_id']}"]
    if cursor:
        args.extend(["-f", f"cursor={cursor}"])
    result = api(*args)
    if result.get("errors"):
        raise ValueError("missing CodeRabbit publication history")
    node: Row = result["data"]["node"]
    if node["isMinimized"] is not False or node["body"] != report["body"]:
        raise ValueError("CodeRabbit summary changed")
    return node


def fetch_history(api: Callable[..., Any], report: Row) -> list[Row]:
    return history(_all_edits(api, report), report)


def codex_edits(api: Callable[..., Any], report: Row) -> list[Row]:
    node = _all_edits(api, report)
    edits = node["userContentEdits"]
    rows: list[Row] = edits["nodes"]
    _complete(node, edits, rows)
    if (node["updatedAt"], node["body"]) != (report["updated_at"], report["body"]):
        raise ValueError("Codex summary changed")
    if not rows:
        return _original_codex(node, report)
    _check_edits(rows, 199175422)
    if rows[0]["editedAt"] != (node["lastEditedAt"] or node["createdAt"]):
        raise ValueError("Codex edit changed")
    # codex() checks the current body. Only edits witness publication of a verdict.
    return [dict(rows[0], current_body=node["body"]), *rows[1:]]


def _original_codex(node: Row, report: Row) -> list[Row]:
    created = node["createdAt"]
    if node["lastEditedAt"] is not None or not (created == report["created_at"] == node["updatedAt"]):
        raise ValueError("missing Codex history")
    return [{"editedAt": created, "diff": node["body"]}]


def has_security_marker(body: str) -> bool:
    return bool(re.search(r"codex-review-state|security_review|has_(?:any|unresolved)_findings", body))


def security_state(body: str) -> Row:
    # An edit summary may contain no change to the review marker.
    if not has_security_marker(body):
        return {}
    record = _marker(body.replace("\r\n", "\n"), "codex-review-state")
    if not record:
        raise ValueError("unreadable Codex history")
    state = record.get("security_review")
    _security(state)
    return state or {}


def _all_edits(api: Callable[..., Any], report: Row) -> Row:
    node = _page(api, report)
    edits = node["userContentEdits"]
    seen: set[str] = set()
    while edits["pageInfo"]["hasNextPage"] is True:
        cursor = edits["pageInfo"]["endCursor"]
        if not cursor or cursor in seen:
            raise ValueError("missing or repeated edit cursor")
        seen.add(cursor)
        page = _page(api, report, cursor)["userContentEdits"]
        _append_page(edits, page)
    return node


def _append_page(edits: Row, page: Row) -> None:
    if not page["nodes"] or page["totalCount"] != edits["totalCount"]:
        raise ValueError("edit history changed during pagination")
    edits["nodes"].extend(page["nodes"])
    edits["pageInfo"] = page["pageInfo"]
    if len(edits["nodes"]) > edits["totalCount"]:
        raise ValueError("extra edit records")


def history(node: Row, report: Row) -> list[Row]:
    edits = node["userContentEdits"]
    rows: list[Row] = edits["nodes"]
    _complete(node, edits, rows)
    if not rows or not _same_source(rows[0], node, report):
        raise ValueError("CodeRabbit summary changed")
    _check_edits(rows)
    return rows


def _complete(node: Row, edits: Row, rows: list[Row]) -> None:
    if node["isMinimized"] is not False or node["includesCreatedEdit"] is not bool(rows):
        raise ValueError("incomplete provider history")
    if edits["pageInfo"]["hasNextPage"] is not False or len(rows) != edits["totalCount"]:
        raise ValueError("truncated CodeRabbit history")


def _same_source(latest: Row, node: Row, report: Row) -> bool:
    # GitHub describes diff as a change summary. Only the current body
    # comes from the comment itself. Edits witness publication of its panel.
    return node["body"] == report["body"] and latest["editedAt"] == report["updated_at"]


def _check_edits(rows: list[Row], identity: int = 136622811) -> None:
    for row in rows:
        _verify_editor(row, identity)
    _edit_order(rows)


def _edit_order(rows: list[Row]) -> None:
    times = [row["editedAt"] for row in rows]
    if times != sorted(times, reverse=True):
        raise ValueError("ambiguous edit order")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("duplicate edit")


def _verify_editor(row: Row, identity: int) -> None:
    if row["deletedAt"] is not None or row["editor"]["databaseId"] != identity or not row["diff"]:
        raise ValueError("untrusted provider edit")
    datetime.fromisoformat(row["editedAt"])


def _panel(body: str) -> str:
    body = body.replace("\r\n", "\n")
    return body.partition("<!-- recent_review_start -->")[2].partition("<!-- recent_review_end -->")[0]


def _introduced(rows: list[Row], panel: str) -> str:
    keys = re.findall(r"^- \*\*Run ID\*\*: `([0-9a-f-]{36})`$", panel, re.MULTILINE)
    if len(keys) != 1:
        return ""
    for index in reversed(range(len(rows))):
        if keys[0] in _panel(rows[index]["diff"]):
            return _continuous(rows, index, panel)
    return ""


def _continuous(rows: list[Row], index: int, panel: str) -> str:
    # Newest first. A restored panel cannot borrow its previous timestamp.
    stamp = str(rows[index]["editedAt"])
    if index + 1 < len(rows) and rows[index + 1]["editedAt"] == stamp:
        return ""
    for row in rows[: index + 1]:
        if _panel_changed(row["diff"], panel):
            return ""
    return stamp


def _panel_changed(diff: str, panel: str) -> bool:
    start, end = "<!-- recent_review_start -->", "<!-- recent_review_end -->"
    if start not in diff and end not in diff:
        return False
    return (diff.count(start), diff.count(end)) != (1, 1) or _panel(diff) != panel


def publication(rows: list[Row], run: Row, base: str, body: str) -> bool:
    # The check and review panel have different identifiers. Time the
    # introduction of this run, never a metadata refresh of the comment.
    head = run["head_sha"]
    span = f"Reviewing files that changed from the base of the PR and between {base} and {head}."
    panel = _panel(body)
    return (
        run["started_at"] < _introduced(rows, panel) <= run["completed_at"]
        and _range(panel, span, base, head)
        and run["output"]["annotations_count"] == 0
    )


def _range(panel: str, span: str, base: str, head: str) -> bool:
    rows = _rows(panel, "Reviewing files")
    if len(rows) != 1:
        return False
    return _links(rows[0], base, head) == span


def _links(line: str, base: str, head: str) -> str:
    for sha in (base, head):
        url = f"https://github.com/jscraik/skills-sdk/commit/{sha}"
        for target in (url, f"<{url}>"):
            pattern = r"\[(`?)([a-f0-9]{7,40})\1\]\(" + re.escape(target) + r"\)"
            line = _expand(pattern, line, sha)
    return line


def _expand(pattern: str, line: str, sha: str) -> str:
    return re.sub(pattern, lambda m: sha if sha.startswith(m[2]) else m[0], line)


def clean_inventory(verdict: str, base: str, head: str) -> bool:
    # Only the explicit no-findings verdict plus inventory is informational.
    clean, _, inventory = verdict.partition("\n")
    if clean != "No actionable comments were generated.":
        return False
    span = f"Reviewing files that changed from the base of the PR and between {base} and {head}."
    if not _commit(inventory, head) or not _range(inventory, span, base, head):
        return False
    return all(_inventory_line(line) for line in inventory.splitlines())


def _inventory_line(line: str) -> bool:
    pattern = (
        r"- \*\*Run ID\*\*: `[a-f0-9-]{36}`|\* `[^`]+`|"
        r"<summary>(?:<strong>)?Files (?:selected for processing|with no reviewable changes): "
        r"\d+(?:</strong>)?</summary>|</?dd>"
    )
    if not line.strip():
        return True
    return line.startswith(("- **Commit**: ", "Reviewing files")) or re.fullmatch(pattern, line) is not None


def _formal_target(review: Row, run: Row) -> bool:
    user = review["user"]
    return (
        (user.get("login"), user.get("id"), user.get("type")) == ("coderabbitai[bot]", 136622811, "Bot")
        and review["state"] in ("APPROVED", "COMMENTED")
        and review["commit_id"] == run["head_sha"]
        and run["started_at"] < review["submitted_at"] <= run["completed_at"]
    )


def formal(reviews: list[Row], run: Row, base: str, verify: Callable[[Row], str]) -> str:
    reports = [review for review in reviews if _formal_target(review, run)]
    if len(reports) != 1:
        return ""
    return _formal_body(reports[0], run, base, verify)


def _formal_body(report: Row, run: Row, base: str, verify: Callable[[Row], str]) -> str:
    body = report["body"].replace("\r\n", "\n")
    if verify(report) != report["submitted_at"] or not _unwrapped(body):
        return ""
    wrapped = f"<!-- recent_review_start -->{body}<!-- recent_review_end -->"
    rows = [{"editedAt": report["submitted_at"], "diff": wrapped}]
    return wrapped if publication(rows, run, base, wrapped) else ""


def _unwrapped(body: str) -> bool:
    return (
        body.startswith("<!-- coderabbit-ai-generated:v1 -->")
        and "<!-- recent_review_start -->" not in body
        and "<!-- recent_review_end -->" not in body
    )


def _files(panel: str, label: str) -> tuple[set[str], str]:
    headings = [m for m in re.finditer(r"(?m)^[ \t]*<summary>[^\n]*", panel) if label in m[0]]
    if not headings:
        return set(), panel
    if len(headings) != 1:
        raise ValueError("ambiguous CodeRabbit file list")
    heading = headings[0]
    count = _file_count(heading[0].strip(), label)
    names, prose = _paths(panel[heading.end() :], count)
    return names, panel[: heading.end()] + prose


def _file_count(heading: str, label: str) -> int:
    before, _, tail = heading.partition(label)
    if not before.endswith((" ", "<strong>", "<summary>")) or not tail.endswith("</summary>"):
        raise ValueError("ambiguous CodeRabbit file list")
    count = tail.removesuffix("</summary>").removesuffix("</strong>")
    if not count.isdecimal():
        raise ValueError("invalid CodeRabbit file count")
    return int(count)


def _paths(section: str, count: int) -> tuple[set[str], str]:
    paths, end, rest = section.partition("</dd>")
    if not end:
        raise ValueError("truncated file list")
    names, prose = [], []
    for line in paths.splitlines():
        if line.startswith("* "):
            names.append(line[2:].removeprefix("`").removesuffix("`"))
        else:
            prose.append(line)
    return _distinct(names, count), "\n".join(prose) + end + rest


def _distinct(names: list[str], count: int) -> set[str]:
    if not 0 < len(set(names)) == len(names) == count:
        raise ValueError("incomplete CodeRabbit file list")
    return set(names)


def coverage(body: str, files: list[Row], head: str) -> bool:
    start, end = "<!-- recent_review_start -->", "<!-- recent_review_end -->"
    if (body.count(start), body.count(end)) != (1, 1) or body.index(end) < body.index(start):
        return False
    before, _, tail = body.partition(start)
    panel, _, after = tail.partition(end)
    selected, prose = _files(panel, "Files selected for processing: ")
    skipped, prose = _files(prose, "Files with no reviewable changes: ")
    if not _commit(panel, head):
        return False
    if not _matches_inventory(files, selected, skipped):
        return False
    return not conflict("\n".join((before, prose, after)))


def _commit(panel: str, head: str) -> bool:
    prefix = "- **Commit**: "
    rows = _rows(panel, prefix)
    return len(rows) == 1 and _links(rows[0], head, head) == prefix + head


def _matches_inventory(files: list[Row], selected: set[str], skipped: set[str]) -> bool:
    names = {row["filename"] for row in files}
    if not 0 < len(names) == len(files) < 3000:
        return False
    return selected == names and skipped <= _deletions(files)


def _deletions(files: list[Row]) -> set[str]:
    return {row["filename"] for row in files if row["additions"] == 0 and row["deletions"] > 0}


def conflict(body: str) -> bool:
    pattern = (
        r"no coderabbit verdict|(?:sdk|full|coderabbit) review[^\n]{0,160}\bpending\b|"
        r"files (?:skipped|ignored|excluded)|review (?:skipped|in progress)|"
        r"actionable comments (?:posted|generated):\s*[1-9]"
    )
    return re.search(pattern, body, re.IGNORECASE) is not None
