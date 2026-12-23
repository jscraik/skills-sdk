"""Exercise the CircleCI PR guard with controlled Git and API fixtures."""

from __future__ import annotations

import json
import os
import re
import runpy
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from test_validation_performance import ROOT, _fixture_environment, _git, _repository

_MOCK_CURL = (
    "#!/usr/bin/env python3\nimport json, os, subprocess, sys\nfrom pathlib import Path\n"
    "if os.environ.get('CI_METADATA_FAILURE'): sys.exit(22)\n"
    "if '/stacks/' in sys.argv[-1]:\n"
    " assert sys.argv[-1].endswith('/stacks/7')\n"
    " file=Path(os.environ['CI_STACK'])\n"
    " print(file.read_text())\n"
    " if os.environ.get('CI_STACK_NEXT'): file.write_text(os.environ['CI_STACK_NEXT'])\n"
    " assert not any('Authorization' in arg for arg in sys.argv)\n"
    " sys.exit(0)\n"
    "if '/git/ref/heads/' in sys.argv[-1]:\n"
    " use_sync=sys.argv[-1].endswith('/main') and 'CI_SYNC_MAIN_METADATA' in os.environ\n"
    " name='CI_SYNC_MAIN_METADATA' if use_sync else 'CI_MAIN_METADATA'\n"
    " print(Path(os.environ[name]).read_text()); sys.exit(0)\n"
    "p=json.load(open(os.environ['CI_METADATA']))\n"
    "if os.environ.get('CI_READY_SHA'):\n"
    " counter=Path(os.environ['CI_METADATA']+'.ready-calls')\n"
    " calls=int(counter.read_text())+1 if counter.exists() else 1\n"
    " counter.write_text(str(calls))\n"
    " if calls >= 2: p['mergeable']=True; p['merge_commit_sha']=os.environ['CI_READY_SHA']\n"
    "if os.environ.get('CI_FINAL_CHANGE'):\n"
    " counter=Path(os.environ['CI_METADATA']+'.calls')\n"
    " calls=int(counter.read_text())+1 if counter.exists() else 1\n"
    " counter.write_text(str(calls))\n"
    " if calls >= 3:\n"
    "  change=os.environ['CI_FINAL_CHANGE']\n"
    "  if change == 'body': p['body']=''\n"
    "  if change == 'head': p['head']['sha']='f'*40\n"
    "  if change == 'api-merge': p['merge_commit_sha']='f'*40\n"
    "  if change == 'base-ref': p['base']['ref']='other'\n"
    "  if change == 'base-repo': p['base']['repo']['full_name']='other/sdk'\n"
    "  if change == 'api-main':\n"
    "   main=json.load(open(os.environ['CI_MAIN_METADATA']))\n"
    "   main['object']['sha']=os.environ['CI_NEXT_REF']\n"
    "   Path(os.environ['CI_MAIN_METADATA']).write_text(json.dumps(main))\n"
    "  if change == 'main-trailing':\n"
    "   path=Path(os.environ['CI_MAIN_METADATA'])\n"
    "   path.write_text(path.read_text() + ' {')\n"
    "  if change in ('main', 'merge'):\n"
    "   ref='refs/heads/main' if change == 'main' else 'refs/pull/52/merge'\n"
    "   subprocess.run(['git', 'update-ref', ref, os.environ['CI_NEXT_REF']], check=True)\n"
    "assert not any('Authorization' in arg for arg in sys.argv)\n"
    "print(json.dumps(p))\n"
)
_TRUSTED_CONTROLS = (
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/scripts/validate_pr_template_body.py",
    "scripts/validation_scope.py",
)
_MERGE_REF = "refs/pull/52/merge"
_MAIN_REF = "refs/heads/main"
_ACCEPTED_CASES = {"valid", "docs", "main", "stale-api-base", "merge-computing-recovers"}
_EXPECTED_DIAGNOSTICS = {
    "forged-origin-main": "Fetched main does not match GitHub main",
    "wrong-merge-head": "PR merge parents do not match live base and head",
    "forged-merge-tree": "Fetched merge does not match GitHub test merge",
}
_REF_CHANGES = {
    "forged-merge-tree",
    "wrong-merge-head",
    "stale-merge",
    "forged-origin-main",
    "changed-main",
    "changed-api-main",
    "changed-merge",
}
_PR_FIELDS = {
    "invalid-body": (("body",), ""),
    "wrong-head": (("head", "sha"), "f" * 40),
    "wrong-base-ref": (("base", "ref"), "other"),
    "wrong-base-repo": (("base", "repo", "full_name"), "other/sdk"),
    "unmergeable": (("mergeable",), False),
    "invalid-merge-sha": (("merge_commit_sha",), "invalid"),
}
_MAIN_FIELDS = {
    "bad-main-ref": (("ref",), "refs/heads/other"),
    "bad-main-type": (("object", "type"), "tag"),
    "bad-main-sha": (("object", "sha"), "invalid"),
}


@dataclass(frozen=True)
class _Checkout:
    root: Path
    base: str
    head: str
    merge: str


@dataclass(frozen=True)
class _CircleCIFixture:
    checkout: _Checkout
    environment: dict[str, str]

    @property
    def metadata(self) -> Path:
        return Path(self.environment["CI_METADATA"])

    @property
    def main_metadata(self) -> Path:
        return Path(self.environment["CI_MAIN_METADATA"])


def _circleci_fixture(tmp_path: Path, docs_only: bool = False, entry: str | None = None) -> _CircleCIFixture:
    """Create real Git merge refs, trusted controls and a bounded metadata fixture."""
    root = tmp_path / "checkout"
    root.mkdir()
    checkout = _create_checkout(root, docs_only, entry)
    _write_mock_commands(tmp_path / "bin")
    fixture = _CircleCIFixture(checkout, _circleci_environment(tmp_path, checkout.head))
    _write_pr_metadata(fixture)
    _write_main_metadata(fixture.main_metadata, checkout.base)
    return fixture


def _create_checkout(root: Path, docs_only: bool, entry: str | None) -> _Checkout:
    _repository(root)
    base = _trusted_base(root)
    head = _candidate_head(root, docs_only, entry)
    _git(root, "checkout", "-b", "fixture-base", base)
    _git(root, "-c", "commit.gpgsign=false", "merge", "--no-ff", "--no-edit", "fixture-head")
    merge = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", _MERGE_REF, merge)
    _git(root, "checkout", "--detach", head)
    _git(root, "remote", "add", "origin", str(root))
    return _Checkout(root, base, head, merge)


def _trusted_base(root: Path) -> str:
    (root / "CHANGELOG.md").write_text("# Changes\n\n## Unreleased\n\n- Existing package change.\n\n## 0.1.0\n")
    for relative in _TRUSTED_CONTROLS:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    _git(root, "add", ".")
    _git(root, "-c", "commit.gpgsign=false", "commit", "-m", "fixture trusted controls")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", _MAIN_REF, base)
    _git(root, "update-ref", "-d", "refs/remotes/origin/main")
    return base


def _candidate_head(root: Path, docs_only: bool, entry: str | None) -> str:
    _git(root, "checkout", "-b", "fixture-head")
    if docs_only:
        (root / "README.md").write_text("# Revised documentation\n")
    else:
        (root / ".github/scripts/validate_pr_template_body.py").write_text("raise SystemExit(99)\n")
    if entry is not None:
        _change_package(root, entry)
    _git(root, "add", ".")
    _git(root, "-c", "commit.gpgsign=false", "commit", "-m", "fixture untrusted candidate validator")
    return _git(root, "rev-parse", "HEAD")


def _change_package(root: Path, entry: str) -> None:
    source = root / "src/skills_sdk/provider.py"
    source.parent.mkdir(parents=True)
    source.write_text("value = 2\n")
    log = root / "CHANGELOG.md"
    log.write_text(log.read_text().replace("## Unreleased\n", "## Unreleased\n" + entry))


def _write_mock_commands(binaries: Path) -> None:
    binaries.mkdir()
    for name, script in (("curl", _MOCK_CURL), ("sleep", "#!/bin/sh\nexit 0\n")):
        binary = binaries / name
        binary.write_text(script)
        binary.chmod(0o755)


def _circleci_environment(tmp_path: Path, head: str) -> dict[str, str]:
    return {
        **_fixture_environment(),
        "PATH": str(tmp_path / "bin") + os.pathsep + os.environ["PATH"],
        "CI_METADATA": str(tmp_path / "pr.json"),
        "CI_MAIN_METADATA": str(tmp_path / "main.json"),
        "BASH_ENV": str(tmp_path / "bash-env"),
        "CIRCLE_PULL_REQUEST": "https://github.com/fixture/sdk/pull/52",
        "CIRCLE_PROJECT_USERNAME": "fixture",
        "CIRCLE_PROJECT_REPONAME": "sdk",
        "CIRCLE_SHA1": head,
        "CIRCLE_BRANCH": "fixture-head",
    }


def _review_body() -> str:
    validator = runpy.run_path(str(ROOT / ".github/scripts/validate_pr_template_body.py"))
    body = (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text().replace("- [ ]", "- [x]")
    body = validator["FIELD_LINE_RE"].sub(_complete_template_field, body)
    return body.replace(
        "- Regression coverage: repo-relative evidence",
        "- Regression coverage: focused proof\n- Command: `bash scripts/validate-repository.sh` -> pass",
    )


def _complete_template_field(match: re.Match[str]) -> str:
    if match.group("label") == "Command" or match.group("value").strip():
        return match.group(0)
    return f"- {match.group('label')}: repo-relative evidence"


def _write_pr_metadata(fixture: _CircleCIFixture) -> None:
    checkout = fixture.checkout
    metadata = {
        "state": "open",
        "head": {"sha": checkout.head},
        "base": {"sha": checkout.base, "ref": "main", "repo": {"full_name": "fixture/sdk"}},
        "mergeable": True,
        "merge_commit_sha": checkout.merge,
        "body": _review_body(),
    }
    fixture.metadata.write_text(json.dumps(metadata))


def _write_main_metadata(path: Path, revision: str) -> None:
    path.write_text(json.dumps({"ref": _MAIN_REF, "object": {"type": "commit", "sha": revision}}))


def _ref_commit(checkout: _Checkout, message: str, *parents: str) -> str:
    parent_arguments = [argument for parent in parents for argument in ("-p", parent)]
    return _git(
        checkout.root,
        "-c",
        "commit.gpgsign=false",
        "commit-tree",
        f"{checkout.base}^{{tree}}",
        *parent_arguments,
        "-m",
        message,
    )


def _change_circleci_refs(fixture: _CircleCIFixture, case: str) -> None:
    """Change synthetic origin refs while retaining independent API metadata."""
    checkout = fixture.checkout
    if case in {"forged-merge-tree", "wrong-merge-head"}:
        second_parent = checkout.head if case == "forged-merge-tree" else f"{checkout.base}^1"
        wrong_merge = _ref_commit(checkout, "fixture wrong merge", checkout.base, second_parent)
        _git(checkout.root, "update-ref", _MERGE_REF, wrong_merge)
        return
    next_ref = _ref_commit(checkout, "fixture moved ref", checkout.base)
    _apply_ref_change(fixture, case, next_ref)


def _apply_ref_change(fixture: _CircleCIFixture, case: str, next_ref: str) -> None:
    if case == "stale-merge":
        _git(fixture.checkout.root, "update-ref", _MAIN_REF, next_ref)
        _write_main_metadata(fixture.main_metadata, next_ref)
    elif case == "forged-origin-main":
        _forge_origin_main(fixture.checkout, next_ref)
    else:
        fixture.environment["CI_FINAL_CHANGE"] = case.removeprefix("changed-")
        fixture.environment["CI_NEXT_REF"] = next_ref


def _forge_origin_main(checkout: _Checkout, next_ref: str) -> None:
    forged_merge = _ref_commit(checkout, "fixture forged origin merge", next_ref, checkout.head)
    _git(checkout.root, "update-ref", _MAIN_REF, next_ref)
    _git(checkout.root, "update-ref", _MERGE_REF, forged_merge)


def _replace_metadata(data: dict, path: tuple[str, ...], value: Any) -> None:
    for key in path[:-1]:
        data = data[key]
    data[path[-1]] = value


def _damage_main_metadata(path: Path, case: str) -> None:
    data = json.loads(path.read_text())
    if case in _MAIN_FIELDS:
        _replace_metadata(data, *_MAIN_FIELDS[case])
    if case == "bad-main-json":
        path.write_text("{")
    elif case == "bad-main-trailing":
        path.write_text(json.dumps(data) + " {")
    else:
        path.write_text(json.dumps(data))


def _damage_pr_metadata(fixture: _CircleCIFixture, data: dict, case: str) -> None:
    if case in _PR_FIELDS:
        _replace_metadata(data, *_PR_FIELDS[case])
    elif case == "missing-base-repo":
        del data["base"]["repo"]
    elif case == "stale-api-base":
        data["base"]["sha"] = _git(fixture.checkout.root, "rev-parse", f"{fixture.checkout.base}^1")
    elif case in {"unready-merge", "merge-computing-recovers"}:
        _mark_merge_pending(fixture, data, case)


def _mark_merge_pending(fixture: _CircleCIFixture, data: dict, case: str) -> None:
    data.update(mergeable=None, merge_commit_sha=None)
    if case == "merge-computing-recovers":
        fixture.environment["CI_READY_SHA"] = fixture.checkout.merge


def _damage_pr_refs(fixture: _CircleCIFixture, data: dict, case: str) -> None:
    if case == "wrong-merge":
        _git(fixture.checkout.root, "update-ref", _MERGE_REF, fixture.checkout.head)
    elif case in _REF_CHANGES:
        _change_circleci_refs(fixture, case)
        if case in {"wrong-merge-head", "forged-origin-main"}:
            data["merge_commit_sha"] = _git(fixture.checkout.root, "rev-parse", _MERGE_REF)


def _configure_trigger(environment: dict[str, str], case: str) -> None:
    if case.startswith("changed-"):
        environment["CI_FINAL_CHANGE"] = case.removeprefix("changed-")
    elif case == "api-error":
        environment["CI_METADATA_FAILURE"] = "1"
    elif case in {"main", "missing-pr"}:
        environment["CIRCLE_PULL_REQUEST"] = ""
        if case == "main":
            environment["CIRCLE_BRANCH"] = "main"


def _configure_case(fixture: _CircleCIFixture, case: str) -> None:
    data = json.loads(fixture.metadata.read_text())
    _damage_pr_metadata(fixture, data, case)
    _damage_pr_refs(fixture, data, case)
    _configure_trigger(fixture.environment, case)
    if case.startswith("bad-main-"):
        _damage_main_metadata(fixture.main_metadata, case)
    fixture.metadata.write_text(json.dumps(data))


def _run_circleci_contract(fixture: _CircleCIFixture, *, trace: bool = False) -> subprocess.CompletedProcess[str]:
    options = ["-x"] if trace else []
    return subprocess.run(
        ["bash", *options, str(ROOT / "scripts/circleci_pr_contract.sh")],
        cwd=fixture.checkout.root,
        env=fixture.environment,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_exit_status(result: subprocess.CompletedProcess[str], case: str) -> None:
    if case in _ACCEPTED_CASES:
        assert result.returncode == 0, result.stderr
    elif case == "api-error":
        assert result.returncode == 22, result.stderr
    else:
        assert result.returncode != 0, result.stderr
    if case in _EXPECTED_DIAGNOSTICS:
        assert _EXPECTED_DIAGNOSTICS[case] in result.stderr


def _assert_accepted_checkout(fixture: _CircleCIFixture, case: str) -> None:
    checkout = fixture.checkout
    assert _git(checkout.root, "rev-parse", "HEAD") == (checkout.head if case == "main" else checkout.merge)
    scope = "docs" if case == "docs" else "full"
    expected = f"export SDK_CI_SCOPE={scope}\n"
    if case != "main":
        expected += f"export SDK_CI_BASE_SHA={checkout.base}\n"
    assert Path(fixture.environment["BASH_ENV"]).read_text() == expected
    if case != "main":
        assert _git(checkout.root, "rev-parse", "refs/remotes/origin/main") == checkout.base


def _assert_rejected_checkout(fixture: _CircleCIFixture) -> None:
    checkout = fixture.checkout
    assert _git(checkout.root, "rev-parse", "HEAD") == checkout.head
    assert not Path(fixture.environment["BASH_ENV"]).exists()


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "docs",
        "main",
        "missing-pr",
        "invalid-body",
        "changed-body",
        "wrong-head",
        "stale-api-base",
        "wrong-base-ref",
        "wrong-base-repo",
        "missing-base-repo",
        "wrong-merge",
        "wrong-merge-head",
        "forged-merge-tree",
        "unready-merge",
        "merge-computing-recovers",
        "unmergeable",
        "invalid-merge-sha",
        "bad-main-ref",
        "bad-main-type",
        "bad-main-sha",
        "bad-main-json",
        "bad-main-trailing",
        "stale-merge",
        "forged-origin-main",
        "changed-head",
        "changed-base-ref",
        "changed-base-repo",
        "changed-main",
        "changed-api-main",
        "changed-main-trailing",
        "changed-api-merge",
        "changed-merge",
        "api-error",
    ],
)
def test_circleci_operator_path_uses_trusted_base_and_verified_merge(tmp_path: Path, case: str) -> None:
    """Execute the production shell route with real Git and controlled API responses."""
    fixture = _circleci_fixture(tmp_path, docs_only=case == "docs")
    _configure_case(fixture, case)
    result = _run_circleci_contract(fixture)
    _assert_exit_status(result, case)
    if case in _ACCEPTED_CASES:
        _assert_accepted_checkout(fixture, case)
    else:
        _assert_rejected_checkout(fixture)


@pytest.mark.parametrize(
    "entry", ["", "- TODO describe changes\n", "- Existing package change.\n", "<!-- - Hidden -->\n"]
)
def test_trusted_contract_rejects_missing_release_note(tmp_path: Path, entry: str) -> None:
    fixture = _circleci_fixture(tmp_path, entry=entry)
    result = _run_circleci_contract(fixture)
    assert result.returncode == 1
    assert "Unreleased" in result.stdout + result.stderr
    _assert_rejected_checkout(fixture)


def test_trusted_contract_accepts_new_release_note(tmp_path: Path) -> None:
    fixture = _circleci_fixture(tmp_path, entry="- Report provider failures to callers.\n")
    result = _run_circleci_contract(fixture)
    assert result.returncode == 0, result.stderr
    assert "Changelog: new entry" in result.stdout
    _assert_accepted_checkout(fixture, "valid")
