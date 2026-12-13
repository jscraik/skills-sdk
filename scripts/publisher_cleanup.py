"""Preview publisher branch retirement or apply one approved CircleCI target."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import circleci_publisher as publisher

BOT = "skills-sdk-circleci-publisher[bot]"
TARGET = re.compile(r"(codex/cloud-[0-9a-f]{32})@([0-9a-f]{40})")
TRUSTED = publisher.Runner(publisher.ROOT)


def _get(endpoint: str) -> Any:
    url = f"https://api.github.com/{publisher.API}/{endpoint}"
    opener = build_opener(ProxyHandler({}), publisher.NoRedirect())
    with opener.open(url, timeout=20) as response:
        if response.status != 200 or response.headers.get("Link"):
            raise publisher.PublisherError("Incomplete GitHub response")
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise publisher.PublisherError("Oversized GitHub response")
    return json.loads(data, object_pairs_hook=publisher._unique_object)


def _pulls(**filters: str) -> list[dict[str, Any]]:
    rows = _get("pulls?" + urlencode(filters))
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise publisher.PublisherError("Invalid pull request list")
    return rows


def _owner(pr: dict[str, Any], branch: str, sha: str) -> bool:
    head, base = pr["head"], pr["base"]
    return (
        (pr["user"]["login"], pr["user"]["type"]) == (BOT, "Bot")
        and (head["repo"]["id"], base["repo"]["id"]) == (publisher.REPOSITORY_ID, publisher.REPOSITORY_ID)
        and (head["ref"], head["sha"], base["ref"]) == (branch, sha, "main")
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


def _merged(pr: dict[str, Any], main: str) -> str:
    merge = pr["merge_commit_sha"]
    if pr["state"] != "closed" or pr["merged"] is not True:
        raise publisher.PublisherError("PR is not merged")
    if not publisher.SHA.fullmatch(merge):
        raise publisher.PublisherError("Missing merge commit")
    TRUSTED.git("merge-base", "--is-ancestor", merge, main)
    return merge


def _unique_pr(branch: str) -> int:
    rows = _pulls(state="all", head=f"jscraik:{branch}")
    if len(rows) != 1:
        raise publisher.PublisherError("Missing or ambiguous PR history")
    number = rows[0]["number"]
    if type(number) is not int or number <= 0:
        raise publisher.PublisherError("Invalid PR number")
    return number


def _inspect(branch: str, sha: str, receipt: dict[str, Any]) -> None:
    if _remote(branch) != sha:
        raise publisher.PublisherError("Branch missing or changed")
    number = _unique_pr(branch)
    pr = _get(f"pulls/{number}")
    if pr["number"] != number or not _owner(pr, branch, sha):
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
