"""Preview publisher branch retirement or apply one approved CircleCI target."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import circleci_publisher as publisher

BOT = "skills-sdk-circleci-publisher[bot]"
TARGET = re.compile(r"(codex/cloud-[0-9a-f]{32})@([0-9a-f]{40})")
TRUSTED = publisher.Runner(publisher.ROOT)
T = TypeVar("T")


def _pull_number(value: object) -> int:
    match value:
        case {"number": int(number)} if type(number) is int and number > 0:
            return number
    raise publisher.PublisherError("Invalid PR number")


@dataclass(frozen=True)
class _PullEvidence:
    number: int
    login: str
    user_type: str
    head_repo: int
    base_repo: int
    head_ref: str
    head_sha: str
    base_ref: str
    state: str
    merged: bool
    merge_sha: str | None

    @classmethod
    def from_json(cls, value: object) -> _PullEvidence:
        match value:
            case {
                "user": {"login": str(login), "type": str(user_type)},
                "head": {"repo": {"id": int(head_repo)}, "ref": str(head_ref), "sha": str(head_sha)},
                "base": {"repo": {"id": int(base_repo)}, "ref": str(base_ref)},
                "state": str(state),
                "merged": bool(merged),
                "merge_commit_sha": (str() | None) as merge_sha,
            } if type(head_repo) is int and type(base_repo) is int:
                return cls(
                    _pull_number(value),
                    login,
                    user_type,
                    head_repo,
                    base_repo,
                    head_ref,
                    head_sha,
                    base_ref,
                    state,
                    merged,
                    merge_sha,
                )
        raise publisher.PublisherError("Invalid pull request evidence")


# CircleCI uses /usr/bin/python3, which may predate Python 3.12.
def _get(endpoint: str, parse: Callable[[object], T]) -> T:  # noqa: UP047
    url = f"https://api.github.com/{publisher.API}/{endpoint}"
    opener = build_opener(ProxyHandler({}), publisher.NoRedirect())
    with opener.open(url, timeout=20) as response:
        if response.status != 200 or response.headers.get("Link"):
            raise publisher.PublisherError("Incomplete GitHub response")
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise publisher.PublisherError("Oversized GitHub response")
    return parse(json.loads(data, object_pairs_hook=publisher._unique_object))


def _pull_numbers(value: object) -> list[int]:
    if not isinstance(value, list):
        raise publisher.PublisherError("Invalid pull request list")
    return [_pull_number(row) for row in value]


def _pulls(**filters: str) -> list[int]:
    return _get("pulls?" + urlencode(filters), _pull_numbers)


def _owner(pr: _PullEvidence, branch: str, sha: str) -> bool:
    return (
        (pr.login, pr.user_type) == (BOT, "Bot")
        and (pr.head_repo, pr.base_repo) == (publisher.REPOSITORY_ID, publisher.REPOSITORY_ID)
        and (pr.head_ref, pr.head_sha, pr.base_ref) == (branch, sha, "main")
    )


def _remote(branch: str) -> str:
    ref = f"refs/heads/{branch}"
    data = TRUSTED.git("ls-remote", "--refs", publisher.ORIGIN, ref).decode()
    if not data:
        return ""
    match = re.fullmatch(r"([a-f0-9]{40})\t" + re.escape(ref) + r"\n", data)
    if not match:
        raise publisher.PublisherError("Unexpected remote ref response")
    return match[1]


def _merged(pr: _PullEvidence, main: str) -> str:
    merge = pr.merge_sha
    if pr.state != "closed" or pr.merged is not True:
        raise publisher.PublisherError("PR is not merged")
    if merge is None or not publisher.SHA.fullmatch(merge):
        raise publisher.PublisherError("Missing merge commit")
    TRUSTED.git("merge-base", "--is-ancestor", merge, main)
    return merge


def _unique_pr(branch: str) -> int:
    rows = _pulls(state="all", head=f"jscraik:{branch}")
    if len(rows) != 1:
        raise publisher.PublisherError("Missing or ambiguous PR history")
    return rows[0]


def _inspect(branch: str, sha: str, receipt: dict[str, Any]) -> None:
    if _remote(branch) != sha:
        raise publisher.PublisherError("Branch missing or changed")
    number = _unique_pr(branch)
    pr = _get(f"pulls/{number}", _PullEvidence.from_json)
    if pr.number != number or not _owner(pr, branch, sha):
        raise publisher.PublisherError("Publisher or PR identity mismatch")
    receipt.update(pr=number, merge=_merged(pr, receipt["main"]))
    if _pulls(state="open", base=branch):
        raise publisher.PublisherError("Branch is the base of an open PR")


def _push_deletion(worker: publisher.Runner, ref: str, sha: str, token: str) -> None:
    helper = f"!{publisher.GH} auth git-credential"
    worker.git(
        "-c",
        "credential.helper=",
        "-c",
        f"credential.helper={helper}",
        "push",
        f"--force-with-lease={ref}:{sha}",
        publisher.ORIGIN,
        f":{ref}",
        token=token,
    )


def _delete(branch: str, sha: str, receipt: dict[str, Any], worker: publisher.Runner) -> None:
    worker.git("init", "--bare", "--quiet")
    token = publisher._installation_token(TRUSTED, worker.directory)
    if _remote("main") != receipt["main"] or _remote(branch) != sha:
        raise publisher.PublisherError("Remote changed after review")
    # A lost response after a successful push needs readback before retry.
    receipt["status"] = "unconfirmed"
    _push_deletion(worker, f"refs/heads/{branch}", sha, token)
    if _remote(branch):
        raise publisher.PublisherError("Branch still present after push")


def _checkout(main: str) -> None:
    revision = os.environ.get("CIRCLE_SHA1")
    if (os.environ.get("CIRCLE_BRANCH"), revision) != ("main", main):
        raise publisher.PublisherError("Expected current CircleCI main")
    if TRUSTED.git("rev-parse", "HEAD").decode().strip() != main:
        raise publisher.PublisherError("Checkout differs from main")


def _evaluate(target: str, apply: bool, receipt: dict[str, Any]) -> None:
    match = TARGET.fullmatch(target)
    if not match:
        raise publisher.PublisherError("Expected codex/cloud-<32 hex>@<full head SHA>")
    branch, sha = match.groups()
    main = _remote("main")
    if not main:
        raise publisher.PublisherError("Cannot verify main")
    receipt.update(branch=branch, head=sha, main=main)
    _inspect(branch, sha, receipt)
    if apply:
        _checkout(main)
        with tempfile.TemporaryDirectory() as directory:
            _delete(branch, sha, receipt, publisher.Runner(Path(directory)))
    receipt["status"] = "deleted" if apply else "eligible"


def _result(target: str, apply: bool) -> dict[str, Any]:
    receipt: dict[str, Any] = {"mode": "apply" if apply else "preview", "status": "blocked"}
    try:
        _evaluate(target, apply, receipt)
    except publisher.PublisherError as error:
        receipt["reason"] = str(error)
    except (ValueError, KeyError, TypeError, OSError, RecursionError, subprocess.SubprocessError):
        receipt["reason"] = "Incomplete evidence or execution failure. Check GitHub before retrying."
    return receipt


def _report(results: list[dict[str, Any]], hosted: bool) -> int:
    data = json.dumps({"schema": "sdk-publisher-cleanup/v1", "results": results}) + "\n"
    print(data, end="")
    if hosted:
        output = publisher.ROOT / ".tmp/publisher-cleanup.json"
        output.parent.mkdir(mode=0o700, exist_ok=True)
        output.write_text(data, encoding="utf-8")
    return int(any(item["status"] not in {"eligible", "deleted"} for item in results))


def main(args: list[str]) -> int:
    """Local targets only preview. The approved worker takes one fixed pipeline input."""
    apply = args == ["--approved"]
    hosted = apply or not args
    targets = [os.environ.get("SDK_CLEANUP_TARGET", "")] if hosted else args
    return _report([_result(target, apply) for target in targets], hosted)


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main(sys.argv[1:]))
