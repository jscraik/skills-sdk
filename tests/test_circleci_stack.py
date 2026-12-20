"""Exercise native GitHub stack admission with real Git and controlled public metadata."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_circleci_pr_contract import (
    _MERGE_REF,
    _assert_rejected_checkout,
    _Checkout,
    _circleci_fixture,
    _CircleCIFixture,
    _ref_commit,
    _run_circleci_contract,
    _write_main_metadata,
    _write_pr_metadata,
)
from test_validation_performance import _git


def _ref(name: str, sha: str) -> dict[str, Any]:
    return {"ref": name, "sha": sha, "repo": {"id": 5, "full_name": "fixture/sdk"}}


def _chain(fixture: _CircleCIFixture, main: str, *, merged_bottom: bool) -> dict[str, Any]:
    parent = _ref("codex/parent", fixture.checkout.base)
    head = _ref("fixture-head", fixture.checkout.head)
    trunk = _ref("main", main)
    rows = [
        {"number": 51, "state": "open", "base": trunk, "head": parent},
        {"number": 52, "state": "open", "base": parent, "head": head},
    ]
    if merged_bottom:
        rows.insert(0, _merged_layer(fixture.checkout, main))
    pr = json.loads(fixture.metadata.read_text())
    pr.update(rows[-1], stack={"id": 88, "number": 7, "position": len(rows), "size": len(rows), "base": trunk})
    fixture.metadata.write_text(json.dumps(pr))
    return {"id": 88, "number": 7, "open": True, "base": {"ref": "main"}, "pull_requests": rows}


def _merged_layer(checkout: _Checkout, main: str) -> dict[str, Any]:
    old_main = _git(checkout.root, "rev-parse", f"{main}^1")
    merged_head = _ref_commit(checkout, "original bottom head", old_main)
    return {
        "number": 50,
        "state": "closed",
        "merged_at": "2026-01-01T00:00:00Z",
        "base": _ref("main", old_main),
        "head": _ref("codex/merged", merged_head),
    }


def _stack(tmp_path: Path, *, diverged: bool = False, merged_bottom: bool = False) -> _CircleCIFixture:
    original = _circleci_fixture(tmp_path)
    root, main, parent = original.checkout.root, original.checkout.base, original.checkout.head
    head = _ref_commit(original.checkout, "child", main if diverged else parent)
    merge = _ref_commit(original.checkout, "merge", original.checkout.merge, head)
    _git(root, "update-ref", "refs/pull/51/merge", original.checkout.merge)
    _git(root, "update-ref", _MERGE_REF, merge)
    _git(root, "update-ref", "refs/heads/codex/parent", parent)
    _git(root, "checkout", "--detach", head)
    fixture = _CircleCIFixture(_Checkout(root, parent, head, merge), original.environment)
    _write_pr_metadata(fixture)
    _write_refs(tmp_path, fixture, main, merged_bottom=merged_bottom)
    return fixture


def _write_refs(tmp_path: Path, fixture: _CircleCIFixture, main: str, *, merged_bottom: bool) -> None:
    stack = tmp_path / "stack.json"
    stack.write_text(json.dumps(_chain(fixture, main, merged_bottom=merged_bottom)))
    fixture.environment.update(CI_STACK=str(stack), CIRCLE_SHA1=fixture.checkout.head)
    fixture.environment["CI_SYNC_MAIN_METADATA"] = str(tmp_path / "trunk.json")
    _write_main_metadata(tmp_path / "trunk.json", main)
    fixture.main_metadata.write_text(json.dumps(_ref_metadata(fixture.checkout.base)))


def _ref_metadata(sha: str) -> dict[str, Any]:
    return {"ref": "refs/heads/codex/parent", "object": {"type": "commit", "sha": sha}}


@pytest.mark.parametrize("merged_bottom", [False, True])
def test_stack_rejects_replaced_parent_merge(tmp_path: Path, merged_bottom: bool) -> None:
    fixture = _stack(tmp_path, merged_bottom=merged_bottom)
    _git(fixture.checkout.root, "update-ref", "refs/pull/51/merge", fixture.checkout.base)
    assert _run_circleci_contract(fixture).returncode != 0
    _assert_rejected_checkout(fixture)


@pytest.mark.parametrize("merged_bottom", [False, True])
def test_stack_uses_main_controls_and_full_parent_delta(tmp_path: Path, merged_bottom: bool) -> None:
    fixture = _stack(tmp_path, merged_bottom=merged_bottom)
    result = _run_circleci_contract(fixture)
    assert result.returncode == 0, result.stderr
    assert _git(fixture.checkout.root, "rev-parse", "HEAD") == fixture.checkout.merge
    expected = f"export SDK_CI_SCOPE=full\nexport SDK_CI_BASE_SHA={fixture.checkout.base}\n"
    assert Path(fixture.environment["BASH_ENV"]).read_text() == expected


@pytest.mark.parametrize(
    "case", ["closed", "fork", "drift", "missing", "diverged", "wrong-parent", "wrong-trunk", "invalid-body"]
)
def test_stack_rejects_untrusted_or_changed_chain(tmp_path: Path, case: str) -> None:
    fixture = _stack(tmp_path, diverged=case == "diverged")
    path = Path(fixture.environment["CI_STACK"])
    stack = json.loads(path.read_text())
    _damage(stack, case)
    if case == "missing":
        stack["pull_requests"].pop()
    path.write_text(json.dumps(stack))
    if case == "drift":
        stack["pull_requests"][0]["number"] = 50
        fixture.environment["CI_STACK_NEXT"] = json.dumps(stack)
    if case == "invalid-body":
        fixture.metadata.write_text(json.dumps({**json.loads(fixture.metadata.read_text()), "body": ""}))
    assert _run_circleci_contract(fixture).returncode != 0
    _assert_rejected_checkout(fixture)


def _damage(stack: dict[str, Any], case: str) -> None:
    parent = stack["pull_requests"][0]
    if case == "closed":
        parent["state"] = "closed"
    if case == "fork":
        parent["head"]["repo"]["id"] = 6
    if case == "wrong-parent":
        parent["head"]["sha"] = "a" * 40
    if case == "wrong-trunk":
        stack["base"]["ref"] = "other"


@pytest.mark.parametrize("case", ["stale-open-base", "reordered", "duplicate", "merged-layer-changed"])
def test_stack_rejects_inconsistent_merged_history(tmp_path: Path, case: str) -> None:
    fixture = _stack(tmp_path, merged_bottom=True)
    path = Path(fixture.environment["CI_STACK"])
    stack = json.loads(path.read_text())
    _damage_merged_stack(stack, case)
    if case == "merged-layer-changed":
        fixture.environment["CI_STACK_NEXT"] = json.dumps(stack)
    else:
        path.write_text(json.dumps(stack))
    assert _run_circleci_contract(fixture).returncode != 0
    _assert_rejected_checkout(fixture)


def _damage_merged_stack(stack: dict[str, Any], case: str) -> None:
    bottom, first_open, candidate = stack["pull_requests"]
    if case == "stale-open-base":
        first_open["base"] = bottom["base"]
    elif case == "reordered":
        stack["pull_requests"] = [first_open, bottom, candidate]
    elif case == "duplicate":
        bottom["number"] = first_open["number"]
    else:
        bottom["number"] = 49
