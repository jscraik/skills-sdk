"""Exercise the publisher's approval gate against a disposable Git remote."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts import circleci_publisher as publisher
from scripts import publisher_cleanup as cleanup

BRANCH = "codex/cloud-" + "a" * 32
HISTORY = f"pulls?state=all&head=jscraik%3A{BRANCH.replace('/', '%2F')}"
DEPENDENTS = f"pulls?state=open&base={BRANCH.replace('/', '%2F')}"


class _GitHubResponse(BytesIO):
    status = 200

    def __init__(self, payload: object) -> None:
        super().__init__(json.dumps(payload).encode())
        self.headers: dict[str, str] = {}


def _commit(repo: publisher.Runner, subject: str) -> str:
    repo.git("-c", "user.name=Fixture", "-c", "user.email=test@example.org", "commit", "--allow-empty", "-qm", subject)
    return repo.git("rev-parse", "HEAD").decode().strip()


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> publisher.Runner:
    """Use local transport for all Git operations, including the real delete."""
    repo = publisher.Runner(tmp_path)
    repo.git("init", "--quiet", "--template=", "--initial-branch=main")
    head = _commit(repo, "publisher")
    repo.git("branch", BRANCH)
    main = _commit(repo, "main")
    monkeypatch.setattr(publisher, "ORIGIN", str(tmp_path))
    monkeypatch.setattr(publisher, "ROOT", tmp_path)
    monkeypatch.setattr(cleanup, "TRUSTED", repo)
    monkeypatch.setenv("CIRCLE_BRANCH", "main")
    monkeypatch.setenv("CIRCLE_SHA1", main)
    monkeypatch.setenv("SDK_CLEANUP_TARGET", f"{BRANCH}@{head}")
    return repo


@pytest.fixture
def list_responses() -> dict[str, object]:
    return {HISTORY: [{"number": 10}], DEPENDENTS: []}


def _merged_pr() -> dict[str, Any]:
    repo = {"id": publisher.REPOSITORY_ID}
    return {
        "number": 10,
        "user": {"login": cleanup.BOT, "type": "Bot"},
        "head": {"ref": BRANCH, "repo": repo, "sha": cleanup._remote(BRANCH)},
        "base": {"ref": "main", "repo": repo},
        "state": "closed",
        "merged": True,
        "merge_commit_sha": cleanup._remote("main"),
    }


@pytest.fixture
def pr(remote: publisher.Runner, monkeypatch: pytest.MonkeyPatch, list_responses: dict[str, object]) -> dict[str, Any]:
    """Serve a merged PR without contacting GitHub or invoking the real App."""
    data = _merged_pr()

    def open_response(url: str, *, timeout: int) -> _GitHubResponse:
        prefix = f"https://api.github.com/{publisher.API}/"
        assert url.startswith(prefix) and timeout == 20
        path = url.removeprefix(prefix)
        return _GitHubResponse(data if path == "pulls/10" else list_responses[path])

    monkeypatch.setattr(cleanup, "build_opener", lambda *_: SimpleNamespace(open=open_response))
    monkeypatch.setattr(publisher, "_installation_token", lambda *_: pytest.fail("unexpected token exchange"))
    return data


def _receipt() -> dict[str, Any]:
    return json.loads((publisher.ROOT / ".tmp/publisher-cleanup.json").read_text())["results"][0]


def test_review_then_delete(pr: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Preview never mints an App token. Approval deletes only the selected branch."""
    assert cleanup.main([]) == 0
    assert _receipt()["status"] == "eligible"
    assert cleanup._remote(BRANCH) == pr["head"]["sha"]
    monkeypatch.setattr(publisher, "_installation_token", lambda *_: "fixture")
    assert cleanup.main(["--approved"]) == 0
    assert _receipt()["status"] == "deleted"
    assert cleanup._remote(BRANCH) == ""
    assert cleanup._remote("main") == pr["merge_commit_sha"]
    assert cleanup.main(["--approved"]) == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("merged", False),
        ("merged", 1),
        ("state", "open"),
        ("merge_commit_sha", "b" * 40),
        ("merge_commit_sha", None),
        ("number", 10.0),
        ("user", {"login": "other", "type": "Bot"}),
        ("user", None),
    ],
)
def test_unverified_pr(pr: dict[str, Any], field: str, value: object) -> None:
    """Missing or incompatible evidence must stop before token exchange."""
    pr[field] = value
    assert cleanup.main(["--approved"]) == 1
    assert _receipt()["status"] == "blocked"
    assert cleanup._remote(BRANCH) == pr["head"]["sha"]


def test_repository_id_must_be_an_integer(pr: dict[str, Any]) -> None:
    pr["head"]["repo"]["id"] = float(publisher.REPOSITORY_ID)
    assert cleanup.main(["--approved"]) == 1
    assert _receipt()["status"] == "blocked"
    assert cleanup._remote(BRANCH) == pr["head"]["sha"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("CIRCLE_BRANCH", "topic"),
        ("CIRCLE_SHA1", "d" * 40),
        ("SDK_CLEANUP_TARGET", "main@" + "a" * 40),
        ("SDK_CLEANUP_TARGET", BRANCH + "@" + "b" * 40),
    ],
)
def test_wrong_binding(pr: dict[str, Any], monkeypatch: pytest.MonkeyPatch, key: str, value: str) -> None:
    monkeypatch.setenv(key, value)
    assert cleanup.main(["--approved"]) == 1
    assert cleanup._remote(BRANCH) == pr["head"]["sha"]


@pytest.mark.parametrize(
    "endpoint,rows",
    [
        (HISTORY, []),
        (HISTORY, [{"number": 10}, {"number": 11}]),
        (HISTORY, [{"number": True}]),
        (DEPENDENTS, [{"number": 11}]),
        (DEPENDENTS, {"number": 11}),
    ],
)
def test_blocked_by_pr_list(pr: dict[str, Any], list_responses: dict[str, object], endpoint: str, rows: object) -> None:
    """History must be unique and complete, and there must be no dependent PR."""
    list_responses[endpoint] = rows
    assert cleanup.main(["--approved"]) == 1
    assert cleanup._remote(BRANCH) == pr["head"]["sha"]


def test_concurrent_update(remote: publisher.Runner, pr: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Move the remote after the last read to exercise Git's expected SHA check."""
    original = publisher.Runner.git
    new = pr["merge_commit_sha"]

    def race(worker: publisher.Runner, *args: str, **kwargs: Any) -> bytes:
        if "push" in args:
            original(remote, "branch", "-f", BRANCH, new)
        return original(worker, *args, **kwargs)

    monkeypatch.setattr(publisher.Runner, "git", race)
    monkeypatch.setattr(publisher, "_installation_token", lambda *_: "fixture")
    assert cleanup.main(["--approved"]) == 1
    assert _receipt()["status"] == "unconfirmed"
    assert cleanup._remote(BRANCH) == new


def test_cleanup_trigger() -> None:
    config = yaml.safe_load((publisher.ROOT / ".circleci/config.yml").read_text())
    workflows = config["workflows"]
    workflow = workflows["publisher-cleanup"]
    conditions = workflow["when"]["and"]
    assert conditions[-5:] == workflows["cloud-publisher"]["when"]["and"][-5:]
    assert {"equal": ["api", "<< pipeline.trigger.type >>"]} in conditions
    assert {"equal": ["", "<< pipeline.parameters.publisher_request_ref >>"]} in conditions


def test_cleanup_workflow() -> None:
    """Only the job after approval can access the publisher context."""
    config = yaml.safe_load((publisher.ROOT / ".circleci/config.yml").read_text())
    preview, approval, apply = config["workflows"]["publisher-cleanup"]["jobs"]
    assert preview == {"publisher-cleanup": {"name": "preview-cleanup"}}
    assert approval == {"approve-cleanup": {"type": "approval", "requires": ["preview-cleanup"]}}
    assert apply["publisher-cleanup"] == {
        "name": "retire-branch",
        "requires": ["approve-cleanup"],
        "context": "skills-sdk-cloud-publisher",
        "apply": True,
    }
    assert config["jobs"]["publisher-cleanup"]["parameters"]["apply"]["default"] is False


def test_cleanup_prepares_checkout_before_protected_install() -> None:
    """The apply job has its own checkout and cannot inherit preflight permissions."""
    config = yaml.safe_load((publisher.ROOT / ".circleci/config.yml").read_text())
    steps = config["jobs"]["publisher-cleanup"]["steps"]
    apply = next(step["when"] for step in steps if "when" in step)
    assert apply["condition"] == "<< parameters.apply >>"
    assert apply["steps"] == [
        {"run": "chmod go-w -- . && bash .tessl/install-pr-create-profile.sh"},
        {"run": "/usr/bin/python3 -I -B scripts/publisher_cleanup.py --approved"},
    ]
