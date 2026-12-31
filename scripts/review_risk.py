"""Verify the maintainer's acceptance of an independent risk assessment."""

import re
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from scripts import review_providers as providers

if TYPE_CHECKING:
    from scripts.review_readiness import Candidate

Row = dict[str, Any]
OWNER = 154467285
WAITING = "Waiting for independent trust-boundary review"
QUERY = """query($id:ID!) { node(id:$id) { ... on IssueComment {
  id body createdAt lastEditedAt isMinimized editor { login }
  author { __typename login ... on User { databaseId } }
  userContentEdits(first:1) { totalCount }
  pullRequest { number repository { nameWithOwner } headRefOid baseRefOid }
} } }"""


def codex_review(report: Row, head: str, after: str, api: Callable[..., Any]) -> tuple[str, str, str]:
    body = report["body"].replace("\r\n", "\n")
    reason = providers.codex(body, head, after)
    if reason:
        return reason, after, after
    finding, acceptance = security_after(providers.codex_edits(api, report), after)
    if not providers.completed(body, "📝 **Code Review**", head, finding):
        return "Waiting for clean Codex code review", finding, acceptance
    return "", finding, acceptance


def security_after(rows: list[Row], after: str) -> tuple[str, str]:
    """Open findings invalidate code review. Resolution also invalidates acceptance."""
    history = _SecurityHistory()
    seen: dict[str, Row] = {}
    finding = after
    for row in reversed(rows):
        if _record_security(row, seen, history):
            after = max(after, row["editedAt"])
            finding = max([finding, *history.pending.values()])
    if history.inconsistent:
        raise ValueError("future completion in security history")
    return _security_result(history.pending, finding, after)


def _record_security(row: Row, seen: dict[str, Row], history: "_SecurityHistory") -> bool:
    state = providers.security_state(row["diff"])
    if not _has_result(state, history):
        return _refresh_pending(row, state, history)
    revision = state["commit_sha"]
    later = history.later(row, revision)
    previous = seen.get(revision)
    # Remember even a rejected verdict so a marker-only copy cannot revive it.
    seen[revision] = state
    if not _new_result(row, state, previous, history.waiting(revision), later):
        return False
    _reconcile(history.pending, state, row["editedAt"])
    if later and revision not in history.pending:
        history.inconsistent.pop(revision, None)
    return True


def _new_result(row: Row, state: Row, previous: Row | None, pending: bool, later: bool | None) -> bool:
    """A changed verdict cannot reuse a completion from before a finding reopened."""
    if pending and state.get("has_unresolved_findings") is False and not _confirmed(row, state, later):
        return False
    return state != previous or later is True


def _confirmed(row: Row, state: Row, later: bool | None) -> bool:
    if later is False:
        return False
    return "current_body" not in row or providers.security_state(row["current_body"]) == state


def _refresh_pending(row: Row, state: Row, history: "_SecurityHistory") -> bool:
    """A panel without a verdict may age reviews but cannot clear a finding."""
    revision = state.get("commit_sha")
    targets = (revision,) if isinstance(revision, str) else history.pending.keys() | history.inconsistent.keys()
    changed = False
    for target in targets:
        if history.later(row, target) and target in history.pending:
            history.pending[target] = row["editedAt"]
            changed = True
    return changed


class _SecurityHistory:
    def __init__(self) -> None:
        self.pending: dict[str, str] = {}
        self.inconsistent: dict[str, str] = {}
        self.rejected: set[tuple[str, datetime]] = set()

    def waiting(self, revision: str) -> bool:
        return revision in self.pending or revision in self.inconsistent

    def later(self, row: Row, revision: str) -> bool | None:
        """The live panel can contradict an edit but cannot supply missing evidence."""
        edited = row.get("editedAt", "")
        result = self._panel(row["diff"], revision, edited)
        if "current_body" in row and self._panel(row["current_body"], revision, edited) is False:
            return False
        return result

    def _panel(self, body: str, revision: str, edited: str) -> bool | None:
        """Require a distinct completion after a contradictory edit, even for marker copies."""
        label = "🔒 **Security Review**"
        if label not in body:
            return False if revision in self.inconsistent else None
        stamp = providers.completion_time(body, label, revision)
        if stamp is None:
            return False
        return self._consistent(revision, stamp.replace(microsecond=0), edited)

    def _consistent(self, revision: str, second: datetime, edited: str) -> bool:
        # Retain rejected seconds across recovery so a copied panel never becomes evidence.
        if second > datetime.fromisoformat(edited):
            self.rejected.add((revision, second))
            self.inconsistent[revision] = edited
        if (revision, second) in self.rejected:
            return False
        cutoff = max(self.pending.get(revision, ""), self.inconsistent.get(revision, ""))
        return bool(cutoff) and second > datetime.fromisoformat(cutoff)


def _security_result(pending: dict[str, str], finding: str, after: str) -> tuple[str, str]:
    if pending:
        raise ValueError("unresolved historical Codex Security finding")
    return finding, after


def _has_result(state: Row, history: _SecurityHistory) -> bool:
    """Remember open findings immediately. Only completed scans can close them."""
    unresolved = state.get("has_unresolved_findings")
    found = state.get("has_any_findings")
    if unresolved is not False:
        return unresolved is True or found is True
    if state.get("status") != "completed":
        return False
    if found is False:
        return history.waiting(state.get("commit_sha", ""))
    return found is True


def _reconcile(pending: dict[str, str], state: Row, stamp: str) -> None:
    revision = state["commit_sha"]
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("invalid security revision")
    if state.get("has_unresolved_findings") is not False:
        pending[revision] = stamp
    elif stamp > pending.get(revision, ""):
        pending.pop(revision, None)


def risk_required(files: list[Row]) -> bool:
    """Keep unknown paths and both sides of a rename in the reviewed scope."""
    return any(_sensitive_change(row) for row in files)


def _sensitive_change(row: Row) -> bool:
    if row.get("status") == "renamed" and not row.get("previous_filename"):
        return True
    paths = (row["filename"], row.get("previous_filename", row["filename"]))
    return any(not isinstance(path, str) or not _routine(path) for path in paths)


def _routine(path: str) -> bool:
    if path in {"README.md", "CHANGELOG.md", "GLOSSARY.md", "SUPPORT.md"}:
        return True
    if path in {"docs/standards.md", "docs/compatibility.md", "docs/workflow.md", "docs/product-acceptance.md"}:
        return False
    if path.startswith("gitbook/skills-sdk-sop-library/") or path.endswith("/AGENTS.md"):
        return False
    return _prose(path)


def _prose(path: str) -> bool:
    return path.startswith(("docs/", "gitbook/")) and path.endswith((".md", ".mdx", ".rst", ".adoc"))


def attestation(number: int, base: str, head: str) -> str:
    return (
        f"I reviewed the independent trust-boundary assessment for jscraik/skills-sdk#{number} "
        f"(base {base}, head {head}). I accept its conclusion that no findings remain unresolved."
    )


def _target(number: int, base: str, head: str) -> Row:
    repo = {"nameWithOwner": "jscraik/skills-sdk"}
    return {"number": number, "headRefOid": head, "baseRefOid": base, "repository": repo}


def _personal(row: Row, body: str, after: str) -> bool:
    if row.get("body") != body or row.get("performed_via_github_app", False) is not None:
        return False
    user = row.get("user") or {}
    identity = (user.get("type"), user.get("id"), user.get("login"))
    return identity == ("User", OWNER, "jscraik") and _fresh(row, after)


def _fresh(row: Row, after: str) -> bool:
    created = row["created_at"]
    return (
        created == row["updated_at"]
        and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", created) is not None
        and created > after
    )


def _original(node: Row, row: Row) -> bool:
    expected = {
        "id": row["node_id"],
        "body": row["body"],
        "createdAt": row["created_at"],
        "lastEditedAt": None,
        "editor": None,
        "author": {"__typename": "User", "login": "jscraik", "databaseId": OWNER},
    }
    if node["isMinimized"] is not False or node["userContentEdits"]["totalCount"] != 0:
        return False
    return all(node[key] == value for key, value in expected.items())


def _verify(row: Row, target: Row, api: Callable[..., Any]) -> bool:
    reply = api("graphql", "-f", f"query={QUERY}", "-f", f"id={row['node_id']}")
    node = reply["data"]["node"]
    return not reply.get("errors") and node["pullRequest"] == target and _original(node, row)


def _matching(comments: list[Row], body: str, after: str) -> list[Row]:
    return [row for row in comments if _personal(row, body, after)]


def reason(files: list[Row], comments: list[Row], after: str, pr: "Candidate", api: Callable[..., Any]) -> str:
    if not risk_required(files):
        return ""
    body = attestation(pr.number, pr.base, pr.head)
    rows = _matching(comments, body, after)
    if len(rows) != 1:
        return WAITING
    target = _target(pr.number, pr.base, pr.head)
    return "" if _verify(rows[0], target, api) else WAITING
