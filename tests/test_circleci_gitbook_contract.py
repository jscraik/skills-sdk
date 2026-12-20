"""Exercise the GitBook publication scope through the real CircleCI entrypoint."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from test_circleci_pr_contract import (
    _MAIN_REF,
    _MERGE_REF,
    _assert_rejected_checkout,
    _Checkout,
    _circleci_environment,
    _CircleCIFixture,
    _run_circleci_contract,
    _trusted_base,
    _write_main_metadata,
    _write_mock_commands,
    _write_pr_metadata,
)
from test_validation_performance import _git, _repository


@pytest.mark.parametrize(
    ("candidate_path", "rejection"),
    [
        ("gitbook/skills-sdk-sop-library/author/check-package.md", None),
        ("gitbook/skills-sdk-sop-library/SUMMARY.md", None),
        ("gitbook/technical-documentation/routes.md", "outside its Markdown scope"),
        (".circleci/config.yml", "outside its Markdown scope"),
        ("gitbook/skills-sdk-sop-library/scripts/run.sh", "outside its Markdown scope"),
        ("gitbook/skills-sdk-sop-library/linked.md", "requires regular Markdown"),
        ("gitbook/skills-sdk-sop-library/executable.md", "requires regular Markdown"),
        ("src/skills_sdk/outside.py", "outside its Markdown scope"),
    ],
)
def test_gitbook_prepare_binds_target_and_sop_scope(tmp_path: Path, candidate_path: str, rejection: str | None) -> None:
    """Exercise the same real Git and trusted-template route as the main guard."""
    fixture = _gitbook_fixture(tmp_path, candidate_path)
    result = _run_circleci_contract(fixture)
    if rejection is None:
        _assert_accepted_gitbook_merge(fixture, result)
    else:
        assert rejection in result.stderr
        _assert_rejected_checkout(fixture)


def _gitbook_fixture(tmp_path: Path, candidate_path: str) -> _CircleCIFixture:
    root = tmp_path / "checkout"
    root.mkdir()
    _repository(root)
    base = _trusted_base(root)
    _git(root, "update-ref", "refs/heads/gitbook-sync", base)
    head = _gitbook_head(root, candidate_path)
    merge = _gitbook_merge(root, base, head)
    _write_mock_commands(tmp_path / "bin")
    fixture = _CircleCIFixture(_Checkout(root, base, head, merge), _circleci_environment(tmp_path, head))
    _configure_gitbook_metadata(fixture, base)
    return fixture


def _configure_gitbook_metadata(fixture: _CircleCIFixture, base: str) -> None:
    _write_pr_metadata(fixture)
    metadata = json.loads(fixture.metadata.read_text())
    metadata["base"]["ref"] = "gitbook-sync"
    fixture.metadata.write_text(json.dumps(metadata))
    ref = {"ref": "refs/heads/gitbook-sync", "object": {"type": "commit", "sha": base}}
    fixture.main_metadata.write_text(json.dumps(ref))


def _gitbook_head(root: Path, candidate_path: str) -> str:
    _git(root, "checkout", "-b", "fixture-head")
    path = root / candidate_path
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.name == "linked.md":
        path.symlink_to("../../README.md")
    else:
        path.write_text("# Fixture change\n")
        if path.name == "executable.md":
            path.chmod(0o755)
    _git(root, "add", candidate_path)
    _git(root, "-c", "commit.gpgsign=false", "commit", "-m", "fixture publication")
    return _git(root, "rev-parse", "HEAD")


def _gitbook_merge(root: Path, base: str, head: str) -> str:
    _git(root, "checkout", "gitbook-sync")
    _git(root, "-c", "commit.gpgsign=false", "merge", "--no-ff", "--no-edit", "fixture-head")
    merge = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", _MERGE_REF, merge)
    _git(root, "update-ref", "refs/heads/gitbook-sync", base)
    _git(root, "checkout", "--detach", head)
    _git(root, "remote", "add", "origin", str(root))
    return merge


def _assert_accepted_gitbook_merge(fixture: _CircleCIFixture, result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr
    assert _git(fixture.checkout.root, "rev-parse", "HEAD") == fixture.checkout.merge
    assert Path(fixture.environment["BASH_ENV"]).read_text() == (
        f"export SDK_CI_SCOPE=full\nexport SDK_CI_BASE_SHA={fixture.checkout.base}\n"
    )


_SCRIPT = "scripts/circleci_pr_contract.sh"
_AUTHORING_SKILL = "plugins/skills-sdk-authoring/skills/author-managed-plugin/SKILL.md"


def _add_route_evidence(fixture: _CircleCIFixture, case: str) -> None:
    prefix = (
        'MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen pytest '
    )
    main = f"- Command: `{prefix}tests/test_circleci_pr_contract.py` -> pass"
    gitbook = f"- Command: `{prefix}tests/test_circleci_gitbook_contract.py` -> blocked (missing jq)"
    if case == "hidden":
        gitbook = f"<!-- {gitbook} -->"
    if case == "no-outcome":
        gitbook = gitbook.split(" -> ")[0]
    body = json.loads(fixture.metadata.read_text())
    body["body"] = body["body"].replace("## Reviewer focus", f"{main}\n{gitbook}\n\n## Reviewer focus")
    fixture.metadata.write_text(json.dumps(body))


@pytest.mark.parametrize("target", ["main", "gitbook-sync"])
@pytest.mark.parametrize("case", ["complete", "missing", "hidden", "no-outcome"])
def test_changed_pr_route_requires_visible_focused_evidence(tmp_path: Path, target: str, case: str) -> None:
    fixture = _gitbook_fixture(tmp_path, _SCRIPT)
    if target == "main":
        _write_pr_metadata(fixture)
        _write_main_metadata(fixture.main_metadata, fixture.checkout.base)
    else:
        _configure_sync_main(fixture, matches_main=True)
    if case != "missing":
        _add_route_evidence(fixture, case)
    result = _run_circleci_contract(fixture)
    if case == "complete":
        _assert_accepted_gitbook_merge(fixture, result)
    else:
        _assert_incomplete_evidence(result, case)
        _assert_rejected_checkout(fixture)


def _assert_incomplete_evidence(result: subprocess.CompletedProcess[str], case: str) -> None:
    assert result.returncode != 0
    diagnostic = "Invalid Command evidence" if case == "no-outcome" else "Missing CircleCI route evidence"
    assert diagnostic in result.stdout + result.stderr


@pytest.mark.parametrize("control", [_SCRIPT, _AUTHORING_SKILL])
@pytest.mark.parametrize("matches_main", [True, False])
def test_gitbook_copies_only_main_reviewed_control(tmp_path: Path, matches_main: bool, control: str) -> None:
    fixture = _gitbook_fixture(tmp_path, control)
    _configure_sync_main(fixture, matches_main, control)
    if control == _SCRIPT and matches_main:
        _add_route_evidence(fixture, "complete")
    result = _run_circleci_contract(fixture)
    if matches_main:
        _assert_accepted_gitbook_merge(fixture, result)
    else:
        assert "GitBook validation controls must match accepted main" in result.stderr
        _assert_rejected_checkout(fixture)


# A partial copy is rejected when main changed another validation control.
@pytest.mark.parametrize("other_control", ["AGENTS.md", _AUTHORING_SKILL])
def test_gitbook_rejects_a_partial_copy_of_the_main_controls(tmp_path: Path, other_control: str) -> None:
    fixture = _gitbook_fixture(tmp_path, "scripts/circleci_pr_contract.sh")
    _configure_sync_main(fixture, matches_main=True)
    root = fixture.checkout.root
    (root / other_control).parent.mkdir(parents=True, exist_ok=True)
    (root / other_control).write_text("# A second control that main changed\n")
    _git(root, "add", other_control)
    _git(root, "-c", "commit.gpgsign=false", "commit", "-m", "fixture main also changes a second control")
    accepted = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", _MAIN_REF, accepted)
    _git(root, "checkout", "--detach", fixture.checkout.head)
    _write_main_metadata(fixture.main_metadata.with_name("sync-main.json"), accepted)
    result = _run_circleci_contract(fixture)
    assert "GitBook validation controls must match accepted main" in result.stderr
    _assert_rejected_checkout(fixture)


# The head matches main, but the merge keeps a control from the base that main does not have.
def test_gitbook_rejects_a_merge_that_keeps_a_base_control_differing_from_main(tmp_path: Path) -> None:
    fixture = _merge_keeping_a_base_only_control(tmp_path)
    result = _run_circleci_contract(fixture)
    assert "GitBook validation controls must match accepted main" in result.stderr
    _assert_rejected_checkout(fixture)


def _commit_file(root: Path, relative: str, text: str) -> str:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(root, "add", relative)
    _git(root, "-c", "commit.gpgsign=false", "commit", "-m", f"fixture {relative}")
    return _git(root, "rev-parse", "HEAD")


def _merge_keeping_a_base_only_control(tmp_path: Path) -> _CircleCIFixture:
    root = tmp_path / "checkout"
    root.mkdir()
    _repository(root)
    ancestor = _trusted_base(root)
    main = _commit_file(root, "scripts/circleci_pr_contract.sh", "# Control A on main\n")
    _git(root, "checkout", "-b", "fixture-head", ancestor)
    _commit_file(root, "scripts/circleci_pr_contract.sh", "# Control A on main\n")
    head = _commit_file(root, "gitbook/skills-sdk-sop-library/fixture.md", "# Fixture change\n")
    _git(root, "checkout", "-b", "fixture-base", ancestor)
    _commit_file(root, "scripts/circleci_pr_contract.sh", "# Control A on main\n")
    base = _commit_file(root, "AGENTS.md", "# Control B that main does not have\n")
    return _publish_fixture(tmp_path, root, (base, head, main))


def _publish_fixture(tmp_path: Path, root: Path, revisions: tuple[str, str, str]) -> _CircleCIFixture:
    base, head, main = revisions
    _git(root, "-c", "commit.gpgsign=false", "merge", "--no-ff", "--no-edit", head)
    merge = _git(root, "rev-parse", "HEAD")
    for ref, sha in ((_MERGE_REF, merge), ("refs/heads/gitbook-sync", base), (_MAIN_REF, main)):
        _git(root, "update-ref", ref, sha)
    _git(root, "checkout", "--detach", head)
    _git(root, "remote", "add", "origin", str(root))
    _write_mock_commands(tmp_path / "bin")
    fixture = _CircleCIFixture(_Checkout(root, base, head, merge), _circleci_environment(tmp_path, head))
    _configure_gitbook_metadata(fixture, base)
    metadata = fixture.main_metadata.with_name("sync-main.json")
    _write_main_metadata(metadata, main)
    fixture.environment["CI_SYNC_MAIN_METADATA"] = str(metadata)
    return fixture


def _configure_sync_main(fixture: _CircleCIFixture, matches_main: bool, control: str = _SCRIPT) -> None:
    checkout = fixture.checkout
    root = checkout.root
    _git(root, "checkout", "--detach", checkout.head)
    if not matches_main:
        (root / control).write_text("# Different main control\n")
        _git(root, "add", control)
        _git(root, "-c", "commit.gpgsign=false", "commit", "-m", "fixture separate main version")
    accepted = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", _MAIN_REF, accepted)
    _git(root, "checkout", "--detach", checkout.head)
    metadata = fixture.main_metadata.with_name("sync-main.json")
    _write_main_metadata(metadata, accepted)
    fixture.environment["CI_SYNC_MAIN_METADATA"] = str(metadata)
