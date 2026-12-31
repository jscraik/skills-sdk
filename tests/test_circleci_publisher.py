from __future__ import annotations

import base64
import hashlib
import json
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request as HttpRequest

import pytest
import yaml
from installed_observed_calibration_smoke import _fixture_present

from scripts import circleci_publisher as publisher

ROOT = Path(__file__).resolve().parents[1]
HEAD = "b" * 40
NEW_FILE = (
    b"diff --git a/note.md b/note.md\nnew file mode 100644\n"
    b"--- /dev/null\n+++ b/note.md\n@@ -0,0 +1 @@\n+Publisher test\n"
)
PUBLICATION_EVENTS = ["prepare", "base", "mint token", "sign", "verify tree", "push"]
RECEIPT_EVENTS = [
    *PUBLICATION_EVENTS,
    "verify pushed head and signature",
    "verify tree",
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


def _unexpected_scope_side_effect(*_: Any) -> None:
    pytest.fail("scope mismatch reached publication")


@pytest.mark.parametrize("patch_path", [b"note.md", b".github/workflows/ci.yml"])
def test_scope_mismatch_stops_before_provider_or_signing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    checkout: tuple[publisher.Runner, publisher.Runner, publisher.Request],
    patch_path: bytes,
) -> None:
    """Reject an incomplete declaration before even looking up the remote base."""
    trusted, candidate, request = checkout
    for step in ("_remote_ref", "_installation_token", "_sign", "_publish_branch", "_open_draft"):
        monkeypatch.setattr(publisher, step, _unexpected_scope_side_effect)
    request = replace(request, patch=NEW_FILE.replace(b"note.md", patch_path), scope=("other.md",))
    with pytest.raises(publisher.PublisherError, match="scope does not match"):
        publisher.publish(trusted, candidate, request, tmp_path)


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
    def verify(*_: Any) -> None:
        events.append("verify tree")
        if status != "pass" and events.count("verify tree") == 2:
            raise publisher.PublisherError("receipt did not admit head")

    monkeypatch.setattr(publisher, "_verify_receipt", verify)


def _step[T](events: list[str], name: str, result: T) -> T:
    events.append(name)
    return result


def _fake_publication(monkeypatch: pytest.MonkeyPatch, status: str, log: list[str]) -> None:
    monkeypatch.setattr(publisher, "prepare", lambda *_: log.append("prepare"))
    monkeypatch.setattr(publisher, "_remote_ref", lambda *_: "")
    monkeypatch.setattr(publisher, "_require_remote_base", lambda *_: log.append("base"))
    monkeypatch.setattr(publisher, "_installation_token", lambda *_: _step(log, "mint token", "fixture"))
    monkeypatch.setattr(publisher, "_admitted_tree", lambda *_: "c" * 40)
    monkeypatch.setattr(publisher, "_sign", lambda *_: _step(log, "sign", HEAD))
    monkeypatch.setattr(publisher, "_publish_branch", lambda *_: log.append("push"))
    monkeypatch.setattr(publisher, "_verify_pushed", lambda *_: log.append("verify pushed head and signature"))
    monkeypatch.setattr(
        publisher, "_open_draft", lambda *_: _step(log, "draft", {"pr_url": "fixture", "head_sha": HEAD})
    )
    _fake_receipt(monkeypatch, status, log)


def _publish_fixture(tmp_path: Path) -> dict[str, str]:
    request = publisher.parse_request(json.dumps(_payload()))
    return publisher.publish(publisher.Runner(ROOT), publisher.Runner(tmp_path), request, tmp_path)


def test_creates_draft_after_verified_receipt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Creation follows pushed-head authentication and a verified receipt."""
    events: list[str] = []
    _fake_publication(monkeypatch, "pass", events)
    assert _publish_fixture(tmp_path) == {"pr_url": "fixture", "head_sha": HEAD}
    assert events == [*RECEIPT_EVENTS, "base", "draft"]


def test_failed_receipt_stops_before_draft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The publisher leaves a failed receipt without a draft."""
    events: list[str] = []
    _fake_publication(monkeypatch, "blocked", events)
    with pytest.raises(publisher.PublisherError, match="receipt did not admit"):
        _publish_fixture(tmp_path)
    assert events == RECEIPT_EVENTS


def test_failed_exchange_stops_before_signing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A token exchange failure cannot sign, push or open a draft."""

    def reject(*_: Any) -> str:
        raise publisher.PublisherError("GitHub App token exchange failed")

    events: list[str] = []
    _fake_publication(monkeypatch, "pass", events)
    monkeypatch.setattr(publisher, "_installation_token", reject)
    with pytest.raises(publisher.PublisherError, match="token exchange failed"):
        _publish_fixture(tmp_path)
    assert events == ["prepare", "base"]


def _github_app_fixture(monkeypatch: pytest.MonkeyPatch, runner: publisher.Runner, key: Path) -> None:
    runner.run("Generate fixture RSA key", publisher.OPENSSL, "genrsa", "-out", str(key), "2048")
    monkeypatch.setenv("SDK_PUBLISHER_GITHUB_APP_PRIVATE_KEY", key.read_text(encoding="utf-8"))
    monkeypatch.setenv("SDK_PUBLISHER_GITHUB_APP_ID", "123")
    monkeypatch.setenv("SDK_PUBLISHER_GITHUB_APP_INSTALLATION_ID", "456")


def _verify_assertion(runner: publisher.Runner, key: Path, assertion: str) -> None:
    header, claims, signature = assertion.split(".")
    assert json.loads(base64.urlsafe_b64decode(header + "==")) == {"alg": "RS256", "typ": "JWT"}
    assert json.loads(base64.urlsafe_b64decode(claims + "==")) == {"iat": 940, "exp": 1540, "iss": "123"}
    public, signed = runner.directory / "public.pem", runner.directory / "signature"
    public.write_bytes(runner.run("Read fixture public key", publisher.OPENSSL, "rsa", "-in", str(key), "-pubout"))
    signed.write_bytes(base64.urlsafe_b64decode(signature + "=="))
    command = (publisher.OPENSSL, "dgst", "-sha256", "-verify", str(public), "-signature", str(signed))
    result = runner.run("Verify assertion", *command, data=f"{header}.{claims}".encode())
    assert result.strip() == b"Verified OK"


def _capture_exchanges(monkeypatch: pytest.MonkeyPatch, requests: list[HttpRequest]) -> None:
    def exchange(request: HttpRequest) -> bytes:
        requests.append(request)
        return json.dumps({"token": f"fixture-{len(requests)}"}).encode()

    monkeypatch.setattr(publisher, "_exchange_token", exchange)


def _verify_exchange(runner: publisher.Runner, key: Path, request: HttpRequest) -> None:
    assert request.method == "POST"
    assert request.full_url == "https://api.github.com/app/installations/456/access_tokens"
    assert request.data is not None
    assert isinstance(request.data, bytes)
    assert json.loads(request.data) == {
        "repository_ids": [1345531189],
        "permissions": {"contents": "write", "pull_requests": "write"},
    }
    _verify_assertion(runner, key, _fixture_present(request.get_header("Authorization")).removeprefix("Bearer "))


def test_mints_fresh_repo_scoped_installation_tokens(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Repeated runs exchange real RSA assertions for separate, repository-scoped tokens."""
    runner, key = publisher.Runner(tmp_path), tmp_path / "fixture.pem"
    _github_app_fixture(monkeypatch, runner, key)
    monkeypatch.setattr(publisher.time, "time", lambda: 1000)
    requests: list[HttpRequest] = []
    _capture_exchanges(monkeypatch, requests)
    assert [publisher._installation_token(runner, tmp_path) for _ in range(2)] == ["fixture-1", "fixture-2"]
    assert list(tmp_path.iterdir()) == [key]
    for request in requests:
        _verify_exchange(runner, key, request)


@pytest.mark.parametrize("installation", ["", "456/extra"])
def test_app_requires_installation_id(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, installation: str) -> None:
    """A static token or invalid installation cannot stand in for the App configuration."""
    monkeypatch.setenv("SDK_PUBLISHER_GITHUB_TOKEN", "legacy-fixture")
    monkeypatch.setenv("SDK_PUBLISHER_GITHUB_APP_INSTALLATION_ID", installation)
    with pytest.raises(publisher.PublisherError, match=r"context is incomplete|Invalid CircleCI publisher setting"):
        publisher._installation_token(publisher.Runner(tmp_path), tmp_path)


@pytest.mark.parametrize("response", [b"{}", b'{"token":null}', b'{"token":"value\\nsecond"}'])
def test_rejects_invalid_minted_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, response: bytes) -> None:
    """An invalid response token cannot reach publication tooling."""
    monkeypatch.setenv("SDK_PUBLISHER_GITHUB_APP_INSTALLATION_ID", "456")
    monkeypatch.setattr(publisher, "_app_assertion", lambda *_: "fixture")
    monkeypatch.setattr(publisher, "_exchange_token", lambda *_: response)
    with pytest.raises(publisher.PublisherError, match="invalid token"):
        publisher._installation_token(publisher.Runner(tmp_path), tmp_path)


def test_exchange_hides_provider_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Network failures report the operation without revealing request or response text."""

    class FailedExchange:
        def open(self, request: HttpRequest, timeout: int) -> None:
            assert timeout == 15
            raise URLError(_fixture_present(request.get_header("Authorization")))

    monkeypatch.setattr(publisher, "build_opener", lambda *_: FailedExchange())
    with pytest.raises(publisher.PublisherError, match=r"^GitHub App token exchange failed$"):
        publisher._exchange_token(publisher._token_request("456", "fixture-secret"))


@pytest.mark.parametrize(
    ("workflow_name", "trigger"), [("cloud-publisher", "api"), ("cloud-publisher-webhook", "webhook")]
)
def test_publisher_context_is_limited_to_trusted_main(workflow_name: str, trigger: str) -> None:
    """Both publishing workflows check the actual config and checkout refs."""
    config = yaml.safe_load((ROOT / ".circleci/config.yml").read_text(encoding="utf-8"))
    workflow = config["workflows"][workflow_name]
    assert workflow["jobs"][0]["cloud-publisher"]["context"] == "skills-sdk-cloud-publisher"
    rules = workflow["when"]["and"]
    guards = [item["equal"] for item in rules if "equal" in item]
    assert [trigger, "<< pipeline.trigger.type >>"] in guards
    assert ["jscraik/skills-sdk", "<< pipeline.config.repository.name >>"] in guards
    assert ["refs/heads/main", "<< pipeline.config.ref >>"] in guards
    assert [".circleci/config.yml", "<< pipeline.config.file_path >>"] in guards
    assert ["main", "<< pipeline.git.branch >>"] in guards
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


def test_publisher_binds_trigger_inputs_as_data() -> None:
    """Keep webhook and API inputs out of shell commands and use a complete clone."""
    config = yaml.safe_load((ROOT / ".circleci/config.yml").read_text(encoding="utf-8"))
    job = config["jobs"]["cloud-publisher"]
    assert job["environment"] == {
        "SDK_PUBLISHER_REQUEST_REF": "<< parameters.request_ref >>",
        "SDK_PUBLISHER_WEBHOOK_BODY": "<< parameters.webhook_body >>",
        "SDK_PUBLISHER_WEBHOOK_EVENT_TRIGGER_ID": "<< parameters.webhook_trigger_id >>",
    }
    assert job["steps"][0] == {"checkout": {"method": "full"}}
    assert job["steps"][1]["run"] == "chmod go-w -- . && bash scripts/publisher-preflight.sh"
    assert job["steps"][2]["run"]["command"] == "/usr/bin/python3 -I -B scripts/circleci_publisher.py"


def test_publisher_routes_api_and_custom_webhook_separately() -> None:
    """A custom webhook receives only its own payload and CircleCI trigger ID."""
    workflows = yaml.safe_load((ROOT / ".circleci/config.yml").read_text(encoding="utf-8"))["workflows"]
    api = workflows["cloud-publisher"]
    webhook = workflows["cloud-publisher-webhook"]
    assert {"not": {"equal": ["", "<< pipeline.parameters.publisher_request_ref >>"]}} in api["when"]["and"]
    assert {"equal": ["custom_webhook", "<< pipeline.event.name >>"]} in webhook["when"]["and"]
    assert api["jobs"][0]["cloud-publisher"]["request_ref"] == "<< pipeline.parameters.publisher_request_ref >>"
    assert webhook["jobs"][0]["cloud-publisher"] == {
        "context": "skills-sdk-cloud-publisher",
        "webhook_body": "<< pipeline.trigger_parameters.webhook.body >>",
        "webhook_trigger_id": "<< pipeline.trigger.id >>",
    }


def test_only_the_dedicated_publisher_webhook_skips_validation() -> None:
    workflows = yaml.safe_load((ROOT / ".circleci/config.yml").read_text(encoding="utf-8"))["workflows"]
    publisher_event = workflows["cloud-publisher-webhook"]["when"]
    assert {"equal": ["c7678a58-95d7-4d5f-893e-f25d5187357b", "<< pipeline.trigger.id >>"]} in publisher_event["and"]
    assert {"equal": ["webhook", "<< pipeline.trigger.type >>"]} in publisher_event["and"]
    cleanup = workflows["publisher-cleanup"]["when"]
    no_preflight = {"equal": [False, "<< pipeline.parameters.publisher_preflight >>"]}
    assert workflows["validation"]["when"] == {"not": {"or": [publisher_event, {"and": [cleanup, no_preflight]}]}}
    assert workflows["validation"]["jobs"] == [
        "prepare",
        {"tests": {"requires": ["prepare"]}},
        {"installed": {"requires": ["prepare"]}},
        {"osv-audit": {"requires": ["prepare"]}},
        {"validate": {"requires": ["tests", "installed", "osv-audit"]}},
    ]


@pytest.fixture
def webhook_payload(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Supply a webhook request for the trusted main checkout."""
    payload = _payload()
    monkeypatch.setenv("CIRCLE_BRANCH", "main")
    monkeypatch.setenv("CIRCLE_SHA1", payload["base_sha"])
    monkeypatch.delenv("SDK_PUBLISHER_REQUEST_REF", raising=False)
    monkeypatch.setenv("SDK_PUBLISHER_WEBHOOK_BODY", json.dumps(payload))
    monkeypatch.setenv("SDK_PUBLISHER_WEBHOOK_TRIGGER_ID", "trusted-trigger")
    monkeypatch.setenv("SDK_PUBLISHER_WEBHOOK_EVENT_TRIGGER_ID", "trusted-trigger")
    return payload


def test_admits_webhook_body_without_reading_a_gist(webhook_payload: dict[str, Any]) -> None:
    """The same normalized request drives both transports."""
    assert publisher._request_for_main() == publisher.parse_request(json.dumps(webhook_payload))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SDK_PUBLISHER_WEBHOOK_EVENT_TRIGGER_ID", "other-trigger"),
        ("SDK_PUBLISHER_WEBHOOK_EVENT_TRIGGER_ID", ""),
        ("SDK_PUBLISHER_WEBHOOK_TRIGGER_ID", ""),
        ("SDK_PUBLISHER_REQUEST_REF", "conflicting-reference"),
    ],
)
def test_rejects_unbound_or_ambiguous_webhook(
    monkeypatch: pytest.MonkeyPatch, webhook_payload: dict[str, Any], name: str, value: str
) -> None:
    """Reject an unintended trigger or mixed input before publication."""
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(publisher, "publish", lambda *_: pytest.fail("unbound webhook reached publication"))
    with pytest.raises(publisher.PublisherError, match="does not match the configured trigger"):
        publisher._run_on_main()


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"base_sha": "c" * 40}, "base differs from the CircleCI revision"),
        ({"scope": [".github/workflows/ci.yml"]}, "unsupported GitHub Actions workflow paths"),
    ],
)
def test_webhook_cannot_skip_request_admission(
    monkeypatch: pytest.MonkeyPatch, webhook_payload: dict[str, Any], updates: dict[str, object], message: str
) -> None:
    """A valid trigger cannot bypass base and file restrictions."""
    monkeypatch.setenv("SDK_PUBLISHER_WEBHOOK_BODY", json.dumps({**webhook_payload, **updates}))
    monkeypatch.setattr(publisher, "publish", lambda *_: pytest.fail("invalid webhook reached publication"))
    with pytest.raises(publisher.PublisherError, match=message):
        publisher._run_on_main()


GIST_ID, GIST_REVISION = "d" * 32, "e" * 40


def _gist_response(raw: str, owner: str = "jscraik", truncated: bool = False) -> dict[str, Any]:
    return {
        "id": GIST_ID,
        "owner": {"login": owner},
        "files": {"request.json": {"content": raw, "truncated": truncated}},
    }


@pytest.mark.parametrize(
    "path", [".github/workflows/ci.yml", ".github/workflows/nested/ci.yml", ".GitHub/WorkFlows/ci.yml"]
)
def test_workflow_scope_stops_before_publication(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    """Reject workflow submissions through the CircleCI job's admission path."""
    payload = _payload()
    payload["patch"] = base64.b64encode(NEW_FILE.replace(b"note.md", path.encode())).decode()
    raw = json.dumps({**payload, "scope": [path]})
    digest = hashlib.sha256(raw.encode()).hexdigest()
    monkeypatch.setenv("CIRCLE_BRANCH", "main")
    monkeypatch.setenv("CIRCLE_SHA1", payload["base_sha"])
    monkeypatch.setenv("SDK_PUBLISHER_REQUEST_REF", f"{GIST_ID}:{GIST_REVISION}:{digest}")
    monkeypatch.setattr(publisher, "_fetch_gist", lambda *_: _gist_response(raw))
    monkeypatch.setattr(publisher, "publish", lambda *_: pytest.fail("workflow scope reached publication"))
    with pytest.raises(publisher.PublisherError, match="GitHub Actions workflow paths"):
        publisher._run_on_main()


@pytest.mark.parametrize("path", ["README.md", ".github/workflows-guide.md", "docs/.github/workflows/example.yml"])
def test_admits_scope_outside_github_workflows(path: str) -> None:
    """Allow ordinary files and near-neighbours outside the workflow directory."""
    payload = {**_payload(), "scope": [path]}
    assert publisher.parse_request(json.dumps(payload)).scope == (path,)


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


def test_real_receipt(tmp_path: Path, checkout: tuple[publisher.Runner, publisher.Runner, publisher.Request]) -> None:
    """Bind the exact branch, parent, tree and scope to an isolated candidate."""
    trusted, candidate, request = checkout
    publisher.prepare(trusted, candidate, request, tmp_path)
    tree = publisher._admitted_tree(candidate)
    candidate.git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "Test")
    head = candidate.git("rev-parse", "HEAD").decode().strip()
    publisher._verify_receipt(candidate, tree, request, head)
    with pytest.raises(publisher.PublisherError, match="scope"):
        publisher._verify_receipt(candidate, tree, replace(request, scope=("other.md",)), head)
    with pytest.raises(publisher.PublisherError, match="admission"):
        publisher._verify_receipt(candidate, "a" * 40, request, head)
    candidate.git("remote", "set-url", "origin", "https://example.invalid")
    with pytest.raises(publisher.PublisherError, match="destination"):
        publisher._verify_receipt(candidate, tree, request, head)


def test_api_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the fixed repository draft endpoint admits a POST."""
    runner = publisher.Runner(ROOT)
    with pytest.raises(publisher.PublisherError, match="target"):
        publisher._github(runner, "fixture", f"{publisher.API}/issues", {"draft": True})
    with pytest.raises(publisher.PublisherError, match="target"):
        publisher._github(runner, "fixture", "repos/other/project/pulls")


def test_git_auth_is_ephemeral(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Confine the installation token to the repository and suppress HTTP redirects."""

    def capture(_runner: publisher.Runner, _label: str, *args: str, **kwargs: Any) -> bytes:
        env = kwargs["env"]
        assert env["GIT_CONFIG_KEY_0"] == f"http.{publisher.ORIGIN}.extraHeader"
        assert env["GIT_CONFIG_KEY_1"] == "http.followRedirects" and env["GIT_CONFIG_VALUE_1"] == "false"
        assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
        assert "GH_TOKEN" not in env and "fixture" not in str(args)
        return b""

    monkeypatch.setattr(publisher.Runner, "run", capture)
    publisher.Runner(tmp_path).git("push", publisher.ORIGIN, token="fixture")
