"""Publish a draft from trusted CI code and a data-only Cloud request."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener
from urllib.request import Request as HttpRequest

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "jscraik/skills-sdk"
REPOSITORY_ID = 1345531189
ORIGIN = f"https://github.com/{REPOSITORY}.git"
API = f"repos/{REPOSITORY}"
MAIN = "refs/heads/main"
SCHEMA = "skills-sdk-publisher/v1"
MAX_REQUEST_BYTES = 64 * 1024
MAX_GIST_RESPONSE = 512 * 1024
GIST_REF = re.compile(r"([a-f0-9]{32}):([a-f0-9]{40}):([a-f0-9]{64})")
GIST_FILE = "request.json"
SHA = re.compile(r"[a-f0-9]{40}")
FIELDS = {"schema", "base_sha", "patch", "scope", "title", "body"}
PYTHON, GIT = "/usr/bin/python3", "/usr/bin/git"
KEYGEN, OPENSSL = "/usr/bin/ssh-keygen", "/usr/bin/openssl"
MAX_TOKEN_RESPONSE = 64 * 1024


class PublisherError(Exception):
    """A rejected request or a failed publication step."""


@dataclass(frozen=True)
class Request:
    """The complete, bounded input from the Cloud editor."""

    base_sha: str
    patch: bytes
    scope: tuple[str, ...]
    title: str
    body: str

    @property
    def branch(self) -> str:
        """Derive one branch for equivalent requests and retries."""
        content = (self.base_sha, self.patch.hex(), self.scope, self.title, self.body)
        digest = hashlib.sha256(json.dumps(content).encode()).hexdigest()
        return f"codex/cloud-{digest[:32]}"


class NoRedirect(HTTPRedirectHandler):
    """Keep requests and credentials on the fixed GitHub API host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        """Decline all redirects."""
        return None


def _fetch_gist(gist: str, revision: str) -> Any:
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(f"https://api.github.com/gists/{gist}/{revision}", timeout=15) as response:
        raw = response.read(MAX_GIST_RESPONSE + 1)
    if len(raw) > MAX_GIST_RESPONSE:
        raise PublisherError("GitHub submission response exceeds the size limit")
    return json.loads(raw)


def _gist_file(response: Any, gist: str) -> str:
    if (response["id"], response["owner"]["login"]) != (gist, REPOSITORY.split("/")[0]):
        raise PublisherError("GitHub submission does not match the expected Gist and owner")
    files = response["files"]
    if files.keys() != {GIST_FILE} or files[GIST_FILE]["truncated"] is not False:
        raise PublisherError("GitHub submission must contain one complete request.json")
    content = files[GIST_FILE]["content"]
    if not isinstance(content, str):
        raise PublisherError("GitHub submission must be UTF-8 text")
    return content


def load_submission(reference: str) -> Request:
    """Read a pinned GitHub submission and authenticate its supplied digest."""
    match = GIST_REF.fullmatch(reference)
    if match is None:
        raise PublisherError("Submission reference must bind the Gist ID, revision and SHA-256")
    gist, revision, digest = match.groups()
    raw = _gist_file(_fetch_gist(gist, revision), gist)
    if hashlib.sha256(raw.encode()).hexdigest() != digest:
        raise PublisherError("GitHub submission does not match the request digest")
    return parse_request(raw)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise PublisherError("Request contains duplicate JSON fields")
    return values


def _request_fields(raw: str) -> dict[str, Any]:
    if len(raw.encode()) > MAX_REQUEST_BYTES:
        raise PublisherError("Request exceeds the publisher size limit")
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(value, dict) or value.keys() != FIELDS or value["schema"] != SCHEMA:
        raise PublisherError("Request must use the exact skills-sdk-publisher/v1 fields")
    return value


def _no_controls(value: str) -> bool:
    return all(unicodedata.category(char) not in {"Cc", "Cf", "Cs"} for char in value)


def _text(value: object, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise PublisherError(f"Request has an invalid {label}")
    return value


def _safe_path(value: object) -> str:
    path = _text(value, "scope path", 1024)
    parts = path.casefold().split("/")
    valid_shape = parts[0] != ".tmp" and not {"", ".", "..", ".git"}.intersection(parts)
    if not all((valid_shape, path == path.strip(), "\\" not in path, _no_controls(path))):
        raise PublisherError("Scope contains an unsafe or reserved path")
    if parts[:2] == [".github", "workflows"]:
        raise PublisherError("Scope contains unsupported GitHub Actions workflow paths")
    return path


def _scope(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= 200:
        raise PublisherError("Scope must list between 1 and 200 paths")
    paths = tuple(sorted(_safe_path(path) for path in value))
    if len(set(paths)) != len(paths):
        raise PublisherError("Scope contains duplicate paths")
    return paths


def parse_request(raw: str) -> Request:
    """Reject malformed input before making any repository or provider changes."""
    value = _request_fields(raw)
    base = _text(value["base_sha"], "base SHA", 40)
    title = _text(value["title"], "PR title", 120)
    body = _text(value["body"], "PR body", 24_000)
    patch = base64.b64decode(_text(value["patch"], "base64 patch", MAX_REQUEST_BYTES), validate=True)
    if SHA.fullmatch(base) is None or not _no_controls(title) or not patch:
        raise PublisherError("Request has an invalid base SHA, PR title or patch")
    if not _no_controls(body.replace("\n", "").replace("\t", "")):
        raise PublisherError("PR body contains disallowed control characters")
    return Request(base, patch, _scope(value["scope"]), title, body)


@dataclass(frozen=True)
class Runner:
    """Run fixed programs in a minimal environment and suppress raw input diagnostics."""

    directory: Path

    def run(self, label: str, *command: str, data: bytes | None = None, env: dict[str, str] | None = None) -> bytes:
        """Return stdout or fail without logging credentials or candidate text."""
        environment = {"HOME": str(Path.home()), "PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C"}
        environment.update(env or {})
        result = subprocess.run(
            command, cwd=self.directory, input=data or b"", capture_output=True, timeout=180, env=environment
        )
        if result.returncode:
            raise PublisherError(f"{label} failed (exit {result.returncode})")
        return result.stdout

    def git(self, *arguments: str, data: bytes | None = None, token: str = "") -> bytes:
        """Keep Git away from the worker's global settings and interactive prompts."""
        environment = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
        if token:
            auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            environment.update(
                GIT_CONFIG_COUNT="2",
                GIT_CONFIG_KEY_0=f"http.{ORIGIN}.extraHeader",
                GIT_CONFIG_VALUE_0=f"Authorization: Basic {auth}",
                GIT_CONFIG_KEY_1="http.followRedirects",
                GIT_CONFIG_VALUE_1="false",
            )
        return self.run(f"git {arguments[0]}", GIT, *arguments, data=data, env=environment)


def _validate_endpoint(endpoint: str, payload: dict[str, object] | None) -> None:
    if not endpoint.startswith(f"{API}/") or (payload is not None and endpoint != f"{API}/pulls"):
        raise PublisherError("Unexpected GitHub API target")


def _encode(payload: dict[str, object] | None) -> bytes | None:
    return json.dumps(payload).encode() if payload is not None else None


def _deadline(_signum: int, _frame: object) -> None:
    raise PublisherError("GitHub deadline exceeded. Read back before retrying.")


def _github(_runner: Runner, token: str, endpoint: str, payload: dict[str, object] | None = None) -> Any:
    _validate_endpoint(endpoint, payload)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    request = HttpRequest(f"https://api.github.com/{endpoint}", _encode(payload), headers)
    previous = signal.signal(signal.SIGALRM, _deadline)
    try:
        signal.alarm(180)
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=30) as response:
            body = response.read(8_388_609)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    if len(body) > 8_388_608:
        raise PublisherError("Oversized GitHub response")
    return json.loads(body, object_pairs_hook=_unique_object)


def _checkout(trusted: Runner, candidate: Runner, request: Request) -> None:
    if trusted.git("rev-parse", "HEAD").decode().strip() != request.base_sha:
        raise PublisherError("Request base differs from the trusted checkout")
    candidate.git("init", "--quiet", "--template=")
    candidate.git("remote", "add", "origin", ORIGIN)
    candidate.git("fetch", "--quiet", "--no-tags", str(trusted.directory), request.base_sha)
    candidate.git("update-ref", "refs/remotes/origin/main", request.base_sha)
    candidate.git("checkout", "--quiet", "-b", request.branch, request.base_sha)


def _validate_body(trusted: Runner, body: str, body_path: Path) -> None:
    body_path.write_text(body, encoding="utf-8")
    validator = ".github/scripts/validate_pr_template_body.py"
    template = ".github/PULL_REQUEST_TEMPLATE.md"
    args = (PYTHON, "-I", validator, "--template", template, "--body-file", str(body_path))
    trusted.run("Trusted PR template validation", *args)


def _validate_staged_modes(candidate: Runner) -> None:
    raw = candidate.git("diff", "--cached", "--raw", "--no-renames", "-z")
    for record in raw.rstrip(b"\0").split(b"\0")[::2]:
        if record.split(b" ", 2)[1] in {b"120000", b"160000"}:
            raise PublisherError("Patch may not introduce symlinks or submodules")


def prepare(trusted: Runner, candidate: Runner, request: Request, scratch: Path) -> None:
    """Apply the patch as Git data and require an exact staged scope."""
    _checkout(trusted, candidate, request)
    _validate_body(trusted, request.body, scratch / "body.md")
    candidate.git("apply", "--index", "-", data=request.patch)
    names = candidate.git("diff", "--cached", "--name-only", "--no-renames", "-z")
    actual = tuple(sorted(names.decode().rstrip("\0").split("\0")))
    if actual != request.scope:
        raise PublisherError("Patch file scope does not match its declaration")
    _validate_staged_modes(candidate)


def _remote_ref(candidate: Runner, ref: str) -> str:
    return candidate.git("ls-remote", "--refs", "origin", ref).decode().split("\t", 1)[0]


def _require_remote_base(candidate: Runner, base: str) -> None:
    if _remote_ref(candidate, MAIN) != base:
        raise PublisherError("Main advanced or could not be verified. Refresh the request base")


def _credential(name: str) -> str:
    value = os.environ.get(f"SDK_PUBLISHER_{name}", "")
    if not value.strip():
        raise PublisherError("The dedicated CircleCI publisher context is incomplete")
    return value


def _app_id(name: str) -> str:
    value = _credential(name)
    if re.fullmatch(r"[1-9][0-9]{0,19}", value) is None:
        raise PublisherError(f"Invalid CircleCI publisher setting SDK_PUBLISHER_{name}")
    return value


def _jwt_segment(data: bytes) -> bytes:
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def _sign_assertion(trusted: Runner, scratch: Path, message: bytes) -> bytes:
    with tempfile.NamedTemporaryFile(dir=scratch) as key:
        key.write(_credential("GITHUB_APP_PRIVATE_KEY").encode())
        key.flush()
        command = (OPENSSL, "dgst", "-sha256", "-sign", key.name, "-passin", "pass:")
        return trusted.run("GitHub App assertion signing", *command, data=message)


def _app_assertion(trusted: Runner, scratch: Path) -> str:
    now = int(time.time())
    claims = {"iat": now - 60, "exp": now + 540, "iss": _app_id("GITHUB_APP_ID")}
    header = _jwt_segment(b'{"alg":"RS256","typ":"JWT"}')
    message = header + b"." + _jwt_segment(json.dumps(claims).encode())
    signature = _sign_assertion(trusted, scratch, message)
    return (message + b"." + _jwt_segment(signature)).decode("ascii")


def _token_request(installation: str, assertion: str) -> HttpRequest:
    endpoint = f"https://api.github.com/app/installations/{installation}/access_tokens"
    payload = {"repository_ids": [REPOSITORY_ID], "permissions": {"contents": "write", "pull_requests": "write"}}
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {assertion}",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    return HttpRequest(endpoint, data=json.dumps(payload).encode(), headers=headers, method="POST")


def _exchange_token(request: HttpRequest) -> bytes:
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=15) as response:
            if response.status != 201:
                raise PublisherError("GitHub App token exchange did not return HTTP 201")
            raw = response.read(MAX_TOKEN_RESPONSE + 1)
    except (URLError, TimeoutError):
        raise PublisherError("GitHub App token exchange failed") from None
    if len(raw) > MAX_TOKEN_RESPONSE:
        raise PublisherError("GitHub App token response exceeds the size limit")
    return raw


def _installation_token(trusted: Runner, scratch: Path) -> str:
    installation = _app_id("GITHUB_APP_INSTALLATION_ID")
    request = _token_request(installation, _app_assertion(trusted, scratch))
    response = json.loads(_exchange_token(request))
    token = response.get("token") if isinstance(response, dict) else None
    if not isinstance(token, str) or re.fullmatch(r"[!-~]+", token) is None:
        raise PublisherError("GitHub App token exchange returned an invalid token")
    return token


def _signing_files(candidate: Runner, scratch: Path) -> tuple[Path, Path]:
    key, signers = scratch / "signing-key", scratch / "allowed-signers"
    key.touch(mode=0o600, exist_ok=False)
    key.write_text(_credential("SIGNING_KEY").rstrip() + "\n", encoding="utf-8")
    public = candidate.run("SSH signing key validation", KEYGEN, "-y", "-P", "", "-f", str(key))
    signers.write_bytes(b"publisher " + public.strip() + b"\n")
    return key, signers


def _sign(candidate: Runner, title: str, scratch: Path) -> str:
    key, signers = _signing_files(candidate, scratch)
    identity = ("-c", f"user.name={_credential('SIGNING_NAME')}", "-c", f"user.email={_credential('SIGNING_EMAIL')}")
    signing = ("-c", "gpg.format=ssh", "-c", f"gpg.ssh.program={KEYGEN}", "-c", f"user.signingkey={key}")
    message = f"{title}\n\nCo-authored-by: Codex <noreply@openai.com>"
    candidate.git(*identity, *signing, "commit", "--quiet", "-S", "--message", message)
    candidate.git("-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-commit", "HEAD")
    key.unlink()
    return candidate.git("rev-parse", "HEAD").decode().strip()


def _verify_pushed(candidate: Runner, branch: str, head: str, token: str) -> None:
    ref = _github(candidate, token, f"{API}/git/ref/heads/{branch}")
    commit = _github(candidate, token, f"{API}/commits/{head}")
    if ref["object"]["sha"] != head or commit["sha"] != head:
        raise PublisherError("GitHub does not report the exact pushed head")
    verification = commit["commit"]["verification"]
    if verification["verified"] is not True or verification["reason"] != "valid":
        raise PublisherError("GitHub did not verify the pushed commit signature")


def _admitted_tree(candidate: Runner) -> str:
    if candidate.git("remote", "get-url", "--push", "origin").decode().strip() != ORIGIN:
        raise PublisherError("Unexpected publisher destination")
    return candidate.git("write-tree").decode().strip()


def _verify_identity(candidate: Runner, tree: str, request: Request, head: str) -> None:
    if not SHA.fullmatch(head) or not SHA.fullmatch(tree):
        raise PublisherError("Invalid commit or tree identity")
    identity = candidate.git("show", "-s", "--format=%H %P %T", "HEAD").decode().strip()
    if identity != f"{head} {request.base_sha} {tree}":
        raise PublisherError("Signed commit differs from admission")


def _verify_receipt(candidate: Runner, tree: str, request: Request, head: str) -> None:
    _verify_identity(candidate, tree, request, head)
    branch = candidate.git("symbolic-ref", "HEAD").decode().strip()
    names = candidate.git("diff", "--name-only", "--no-renames", "-z", request.base_sha, head)
    if tuple(sorted(names.decode().rstrip("\0").split("\0"))) != request.scope:
        raise PublisherError("Signed commit differs from exact request scope")
    status = candidate.git("status", "--porcelain", "-z")
    if (branch, status, _admitted_tree(candidate)) != (f"refs/heads/{request.branch}", b"", tree):
        raise PublisherError("Candidate changed after signing")


def _draft_header(pr: Any, request: Request, head: str, url: str) -> dict[str, str]:
    if (pr["draft"] is True, pr["state"], pr["html_url"]) != (True, "open", url):
        raise PublisherError("Draft URL or state changed during publication")
    if (pr["head"]["sha"], pr["head"]["ref"]) != (head, request.branch):
        raise PublisherError("Draft head changed during publication")
    if (pr["head"]["repo"]["full_name"], pr["base"]["repo"]["full_name"]) != (REPOSITORY, REPOSITORY):
        raise PublisherError("Draft repository changed during publication")
    if (pr["base"]["ref"], pr["base"]["sha"]) != ("main", request.base_sha):
        raise PublisherError("Draft base changed during publication")
    return {"pr_url": url, "head_sha": head}


def _open_draft(candidate: Runner, request: Request, head: str, token: str) -> dict[str, str]:
    payload: dict[str, object] = {"title": request.title, "body": request.body, "base": "main"}
    payload.update(head=request.branch, draft=True)
    created = _github(candidate, token, f"{API}/pulls", payload)
    number = created["number"]
    if type(number) is not int or number <= 0:
        raise PublisherError("GitHub did not return a draft number. Read back the branch before retrying")
    pr = _github(candidate, token, f"{API}/pulls/{number}")
    return _draft_header(pr, request, head, f"https://github.com/{REPOSITORY}/pull/{number}")


def _publish_branch(candidate: Runner, ref: str, base: str, token: str, head: str) -> None:
    _require_remote_base(candidate, base)
    candidate.git("push", f"--force-with-lease={ref}:", ORIGIN, f"{head}:{ref}", token=token)


def _available_ref(candidate: Runner, request: Request) -> str:
    _require_remote_base(candidate, request.base_sha)
    ref = f"refs/heads/{request.branch}"
    if _remote_ref(candidate, ref):
        raise PublisherError(f"Publisher branch {request.branch} exists. Read GitHub before retrying")
    return ref


def publish(trusted: Runner, candidate: Runner, request: Request, scratch: Path) -> dict[str, str]:
    """Sign and publish only an admitted request with a verified create receipt."""
    prepare(trusted, candidate, request, scratch)
    ref = _available_ref(candidate, request)
    token = _installation_token(trusted, scratch)
    tree = _admitted_tree(candidate)
    head = _sign(candidate, request.title, scratch)
    _verify_receipt(candidate, tree, request, head)
    _publish_branch(candidate, ref, request.base_sha, token, head)
    _verify_pushed(candidate, request.branch, head, token)
    _verify_receipt(candidate, tree, request, head)
    _require_remote_base(candidate, request.base_sha)
    return _open_draft(candidate, request, head, token)


def _load_trigger_request() -> Request:
    reference = os.environ.get("SDK_PUBLISHER_REQUEST_REF", "")
    trigger_id = os.environ.get("SDK_PUBLISHER_WEBHOOK_EVENT_TRIGGER_ID", "")
    body = os.environ.get("SDK_PUBLISHER_WEBHOOK_BODY", "")
    if not trigger_id and not body:
        return load_submission(reference)
    expected = os.environ.get("SDK_PUBLISHER_WEBHOOK_TRIGGER_ID", "")
    if not trigger_id or (reference, trigger_id) != ("", expected):
        raise PublisherError("Publisher webhook does not match the configured trigger")
    return parse_request(body)


def _request_for_main() -> Request:
    revision = os.environ.get("CIRCLE_SHA1", "")
    if os.environ.get("CIRCLE_BRANCH") != "main" or SHA.fullmatch(revision) is None:
        raise PublisherError("Publisher requires the trusted CircleCI main checkout")
    request = _load_trigger_request()
    if request.base_sha != revision:
        raise PublisherError("Publisher request base differs from the CircleCI revision")
    return request


def _run_on_main() -> None:
    request = _request_for_main()
    with tempfile.TemporaryDirectory(prefix="sdk-publisher-") as directory:
        scratch = Path(directory).resolve()
        checkout = scratch / "checkout"
        checkout.mkdir(mode=0o700)
        result = publish(Runner(ROOT), Runner(checkout), request, scratch)
    output = ROOT / ".tmp/publisher-result.json"
    output.parent.mkdir(mode=0o700, exist_ok=True)
    output.write_text(json.dumps(result) + "\n", encoding="utf-8")
    print(json.dumps(result))


def main() -> int:
    """Run the protected CircleCI job without logging the supplied request."""
    os.umask(0o077)
    try:
        _run_on_main()
    except PublisherError as error:
        print(f"Publisher stopped: {error}", file=sys.stderr)
        return 1
    except (ValueError, KeyError, TypeError, OSError, RecursionError, subprocess.SubprocessError):
        print("Publisher stopped: incomplete verification. Read back before retrying.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
