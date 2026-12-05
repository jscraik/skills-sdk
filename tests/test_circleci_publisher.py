from __future__ import annotations

import base64
import hashlib
import json
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import circleci_publisher as publisher

ROOT = Path(__file__).resolve().parents[1]
HEAD = "b" * 40
NEW_FILE = (
    b"diff --git a/note.md b/note.md\nnew file mode 100644\n"
    b"--- /dev/null\n+++ b/note.md\n@@ -0,0 +1 @@\n+Publisher test\n"
)
RECEIPT_EVENTS = [
    "prepare",
    "base",
    "push",
    "verify pushed head and signature",
    "Write Dots create receipt",
    "Verify Dots create receipt",
]


def _template_body() -> str:
    template = (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")
    completed = [f"{line} Fixture evidence." if line.endswith(":") else line for line in template.splitlines()]
    body = "\n".join(completed).replace("- [ ] ", "- [x] ")
    return body.replace(
        "Regression coverage: Fixture evidence.",
        "Regression coverage: Fixture evidence.\n- Command: `bash scripts/validate-repository.sh` -> pass",
    )


def _payload() -> dict[str, Any]:
    return {
        "schema": publisher.SCHEMA,
        "base_sha": "a" * 40,
        "scope": ["note.md"],
        "patch": base64.b64encode(NEW_FILE).decode(),
        "title": "Document the publisher",
        "body": _template_body(),
    }


@pytest.fixture
def checkout(tmp_path: Path) -> tuple[publisher.Runner, publisher.Runner, publisher.Request]:
    """Prepare a real trusted repository and an independent candidate directory."""
    trusted, candidate = (publisher.Runner(tmp_path / name) for name in ("trusted", "candidate"))
    trusted.directory.mkdir()
    candidate.directory.mkdir()
    shutil.copytree(ROOT / ".github", trusted.directory / ".github")
    trusted.git("init", "--quiet", "--template=")
    trusted.git("add", ".github")
    trusted.git("-c", "user.name=Publisher Test", "-c", "user.email=test@example.org", "commit", "-qm", "Base")
    request = publisher.parse_request(json.dumps(_payload()))
    base = trusted.git("rev-parse", "HEAD").decode().strip()
    return trusted, candidate, replace(request, base_sha=base)


def test_patch_is_applied_to_separate_candidate(
    tmp_path: Path, checkout: tuple[publisher.Runner, publisher.Runner, publisher.Request]
) -> None:
    """A valid request stages its exact paths in an isolated checkout."""
    trusted, candidate, request = checkout
    publisher.prepare(trusted, candidate, request, tmp_path)
    assert not (trusted.directory / "note.md").exists()
    assert (candidate.directory / "note.md").read_text(encoding="utf-8") == "Publisher test\n"
    assert candidate.git("branch", "--show-current").decode().strip() == request.branch


@pytest.mark.parametrize(
    "scope", [["../note.md"], [".tmp/receipt.json"], [".git/config"], ["a//b"], ["x\n"], ["x", "x"]]
)
def test_rejects_ambiguous_or_reserved_scope(scope: list[str]) -> None:
    """Untrusted scope stays within the candidate and out of receipt storage."""
    with pytest.raises(publisher.PublisherError, match="Scope"):
        publisher.parse_request(json.dumps({**_payload(), "scope": scope}))


def test_scope_mismatch_stops_before_provider_or_signing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    checkout: tuple[publisher.Runner, publisher.Runner, publisher.Request],
) -> None:
    """Reject an incomplete declaration before even looking up the remote base."""

    def unexpected(*_: Any) -> str:
        pytest.fail("scope mismatch reached the remote or signer")

    trusted, candidate, request = checkout
    monkeypatch.setattr(publisher, "_remote_ref", unexpected)
    monkeypatch.setattr(publisher, "_sign", unexpected)
    with pytest.raises(publisher.PublisherError, match="scope does not match"):
        publisher.publish(trusted, candidate, replace(request, scope=("other.md",)), tmp_path)


def test_rejects_untrusted_base_and_invalid_body(
    tmp_path: Path, checkout: tuple[publisher.Runner, publisher.Runner, publisher.Request]
) -> None:
    """Use the exact trusted commit and its template before applying the patch."""
    trusted, candidate, request = checkout
    with pytest.raises(publisher.PublisherError, match="differs from the trusted checkout"):
        publisher.prepare(trusted, candidate, replace(request, base_sha="0" * 40), tmp_path)
    with pytest.raises(publisher.PublisherError, match="Trusted PR template validation"):
        publisher.prepare(trusted, candidate, replace(request, body="Replaced template"), tmp_path)
    assert not (candidate.directory / "note.md").exists()


def test_rejects_staged_symlink(
    tmp_path: Path, checkout: tuple[publisher.Runner, publisher.Runner, publisher.Request]
) -> None:
    """Candidate scope approval cannot introduce a new symlink in the publisher."""
    trusted, candidate, request = checkout
    with pytest.raises(publisher.PublisherError, match="symlinks or submodules"):
        publisher.prepare(trusted, candidate, replace(request, patch=NEW_FILE.replace(b"100644", b"120000")), tmp_path)


def _fake_receipt(monkeypatch: pytest.MonkeyPatch, status: str, events: list[str]) -> None:
    def run(_runner: publisher.Runner, label: str, *args: str, **_: Any) -> bytes:
        assert "--phase" in args
        events.append(label)
        return json.dumps({"status": status, "repo": {"head_sha": HEAD, "base_sha": "a" * 40}}).encode()

    monkeypatch.setattr(publisher.Runner, "run", run)


def _record_draft(events: list[str]) -> dict[str, str]:
    events.append("draft")
    return {"pr_url": "fixture", "head_sha": HEAD}


def _fake_publication(monkeypatch: pytest.MonkeyPatch, status: str, events: list[str]) -> None:
    monkeypatch.setattr(publisher, "prepare", lambda *_: events.append("prepare"))
    monkeypatch.setattr(publisher, "_remote_ref", lambda *_: "")
    monkeypatch.setattr(publisher, "_require_remote_base", lambda *_: events.append("base"))
    monkeypatch.setattr(publisher, "_credential", lambda _: "fixture")
    monkeypatch.setattr(publisher, "_install_dots", lambda *_: Path("scope.json"))
    monkeypatch.setattr(publisher, "_sign", lambda *_: HEAD)
    monkeypatch.setattr(publisher, "_publish_branch", lambda *_: events.append("push"))
    monkeypatch.setattr(publisher, "_verify_pushed", lambda *_: events.append("verify pushed head and signature"))
    monkeypatch.setattr(publisher, "_open_draft", lambda *_: _record_draft(events))
    _fake_receipt(monkeypatch, status, events)


def _publish_fixture(tmp_path: Path) -> dict[str, str]:
    request = publisher.parse_request(json.dumps(_payload()))
    return publisher.publish(publisher.Runner(ROOT), publisher.Runner(tmp_path), request, tmp_path)


def test_creates_draft_after_verified_receipt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Creation follows pushed-head authentication and a verified receipt."""
    events: list[str] = []
    _fake_publication(monkeypatch, "pass", events)
    assert _publish_fixture(tmp_path) == {"pr_url": "fixture", "head_sha": HEAD}
    assert events == [*RECEIPT_EVENTS, "draft"]


def test_failed_receipt_stops_before_draft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The publisher leaves a failed receipt without a draft."""
    events: list[str] = []
    _fake_publication(monkeypatch, "blocked", events)
    with pytest.raises(publisher.PublisherError, match="receipt did not admit"):
        _publish_fixture(tmp_path)
    assert events == RECEIPT_EVENTS


def test_publisher_context_is_limited_to_trusted_main() -> None:
    """Only the Webhook workflow uses the context and checks the actual config ref."""
    config = yaml.safe_load((ROOT / ".circleci/config.yml").read_text(encoding="utf-8"))
    workflow = config["workflows"]["cloud-publisher"]
    assert workflow["jobs"] == [{"cloud-publisher": {"context": "skills-sdk-cloud-publisher"}}]
    rules = workflow["when"]["and"]
    guards = [item["equal"] for item in rules if "equal" in item]
    assert ["api", "<< pipeline.trigger.type >>"] in guards
    assert {"not": {"equal": ["", "<< pipeline.parameters.publisher_request_ref >>"]}} in rules
    assert ["jscraik/skills-sdk", "<< pipeline.config.repository.name >>"] in guards
    assert ["refs/heads/main", "<< pipeline.config.ref >>"] in guards
    assert ["main", "<< pipeline.git.branch >>"] in guards
    assert config["jobs"]["cloud-publisher"]["steps"][0] == {"checkout": {"method": "full"}}
    assert ["<< pipeline.config.sha >>", "<< pipeline.git.revision >>"] in guards


def _signing_fixture(monkeypatch: pytest.MonkeyPatch, runner: publisher.Runner, fixture: Path) -> None:
    runner.run("Generate fixture key", publisher.KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", str(fixture))
    monkeypatch.setenv("SDK_PUBLISHER_SIGNING_KEY", fixture.read_text(encoding="utf-8"))
    monkeypatch.setenv("SDK_PUBLISHER_SIGNING_NAME", "Fixture Publisher")
    monkeypatch.setenv("SDK_PUBLISHER_SIGNING_EMAIL", "fixture@example.org")


def test_signs_candidate_with_an_ephemeral_ssh_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    checkout: tuple[publisher.Runner, publisher.Runner, publisher.Request],
) -> None:
    """Create and verify a real SSH signature with a fixture key."""
    trusted, candidate, request = checkout
    publisher.prepare(trusted, candidate, request, tmp_path)
    _signing_fixture(monkeypatch, trusted, tmp_path / "fixture-key")
    head = publisher._sign(candidate, request.title, tmp_path)
    assert publisher.SHA.fullmatch(head)
    assert candidate.git("rev-parse", "HEAD^").decode().strip() == request.base_sha
    assert not (tmp_path / "signing-key").exists()


@pytest.mark.parametrize("ref,verified", [("c" * 40, True), (HEAD, False)])
def test_rejects_unverified_hosted_commit(monkeypatch: pytest.MonkeyPatch, ref: str, verified: bool) -> None:
    """Both the pushed ref and GitHub's signature verdict must match."""
    outputs = iter(
        [
            {"object": {"sha": ref}},
            {"sha": HEAD, "commit": {"verification": {"verified": verified, "reason": "valid"}}},
        ]
    )
    monkeypatch.setattr(publisher, "_github", lambda *_: next(outputs))
    with pytest.raises(publisher.PublisherError, match=r"exact pushed head|commit signature"):
        publisher._verify_pushed(publisher.Runner(ROOT), "codex/cloud-fixture", HEAD, "fixture")


def test_publisher_binds_api_reference_as_data() -> None:
    """Keep the request reference out of the shell and use a complete trusted clone."""
    config = yaml.safe_load((ROOT / ".circleci/config.yml").read_text(encoding="utf-8"))
    job = config["jobs"]["cloud-publisher"]
    assert config["parameters"]["publisher_request_ref"]["default"] == ""
    assert job["environment"] == {"SDK_PUBLISHER_REQUEST_REF": "<< pipeline.parameters.publisher_request_ref >>"}
    assert job["steps"][0] == {"checkout": {"method": "full"}}
    assert job["steps"][1]["run"]["command"] == "/usr/bin/python3 -I -B scripts/circleci_publisher.py"


GIST_ID, GIST_REVISION = "d" * 32, "e" * 40


def _gist_response(raw: str, owner: str = "jscraik", truncated: bool = False) -> dict[str, Any]:
    return {
        "id": GIST_ID,
        "owner": {"login": owner},
        "files": {"request.json": {"content": raw, "truncated": truncated}},
    }


def test_loads_exact_gist_revision_and_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the specific revision is requested and bind the exact returned bytes."""
    raw = json.dumps(_payload())
    seen: list[tuple[str, str]] = []

    def fetch(gist: str, revision: str) -> dict[str, Any]:
        seen.append((gist, revision))
        return _gist_response(raw)

    monkeypatch.setattr(publisher, "_fetch_gist", fetch)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    assert publisher.load_submission(f"{GIST_ID}:{GIST_REVISION}:{digest}") == publisher.parse_request(raw)
    assert seen == [(GIST_ID, GIST_REVISION)]


@pytest.mark.parametrize(
    ("owner", "truncated", "match"),
    [("other", False, "expected Gist and owner"), ("jscraik", True, "complete request"), ("jscraik", False, "digest")],
)
def test_rejects_unbound_or_truncated_gist(
    monkeypatch: pytest.MonkeyPatch, owner: str, truncated: bool, match: str
) -> None:
    """Reject an unsafe or altered remote submission before parsing it as a request."""
    monkeypatch.setattr(publisher, "_fetch_gist", lambda *_: _gist_response(json.dumps(_payload()), owner, truncated))
    with pytest.raises(publisher.PublisherError, match=match):
        publisher.load_submission(f"{GIST_ID}:{GIST_REVISION}:{'0' * 64}")


def test_rejects_arbitrary_url_in_submission_reference() -> None:
    """Only a fixed-shape immutable GitHub reference can reach the fetcher."""
    with pytest.raises(publisher.PublisherError, match="Submission reference"):
        publisher.load_submission("https://example.org/untrusted")
