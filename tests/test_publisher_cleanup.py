"""Exercise the publisher's approval gate against a disposable Git remote."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import circleci_publisher as publisher
from scripts import publisher_cleanup as cleanup

BRANCH = "codex/cloud-" + "a" * 32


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
def pr(remote: publisher.Runner, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Serve a merged PR without contacting GitHub or invoking the real App."""
    repo = {"id": publisher.REPOSITORY_ID}
    data = {
        "number": 10,
        "user": {"login": cleanup.BOT, "type": "Bot"},
        "head": {"ref": BRANCH, "repo": repo, "sha": cleanup._remote(BRANCH)},
        "base": {"ref": "main", "repo": repo},
        "state": "closed",
        "merged": True,
        "merge_commit_sha": cleanup._remote("main"),
    }
    monkeypatch.setattr(cleanup, "_get", lambda path: _response(path, data))
    monkeypatch.setattr(publisher, "_installation_token", lambda *_: pytest.fail("unexpected token exchange"))
    return data


def _response(path: str, pr: dict[str, Any]) -> Any:
    if path == "pulls/10":
        return pr
    if path == f"pulls?state=open&base={BRANCH.replace('/', '%2F')}":
        return []
    assert path == f"pulls?state=all&head=jscraik%3A{BRANCH.replace('/', '%2F')}"
    return [pr]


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


@pytest.mark.parametrize("count", [0, 1, 2])
def test_missing_dependent_or_ambiguous(pr: dict[str, Any], monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    """One matching head still blocks if a PR depends on the branch as its base."""
    monkeypatch.setattr(cleanup, "_pulls", lambda **_: [pr] * count)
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
