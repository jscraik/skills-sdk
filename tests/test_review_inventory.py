"""Exercise the trusted publisher when pull requests change after inventory."""

import subprocess
from unittest.mock import Mock

import pytest

from scripts import review_readiness as gate

HEAD = "a" * 40
BASE = "b" * 40


@pytest.mark.parametrize(
    ("failure", "states"), [("schedule", ["error"]), ("inventory", ["error"]), ("pending", ["pending", "error"])]
)
def test_inventory_failure_invalidates_status(monkeypatch: pytest.MonkeyPatch, failure: str, states: list[str]) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule" if failure == "schedule" else "pull_request_target")
    monkeypatch.setenv("EXPECTED_HEAD", HEAD)
    monkeypatch.setattr(gate, "_api", Mock(side_effect=subprocess.TimeoutExpired("gh", 1)))
    if failure == "pending":
        monkeypatch.setattr(gate, "_api", Mock(return_value=_pr_row("open")))
    publish = Mock(side_effect=[subprocess.TimeoutExpired("gh", 1), None] if failure == "pending" else None)
    monkeypatch.setattr(gate, "_publish", publish)
    with pytest.raises(subprocess.TimeoutExpired):
        gate._load(234, True)
    assert [call.args[1] for call in publish.call_args_list] == states
    assert publish.call_args.args[0].head == HEAD


def _pr_row(state: str) -> gate.Row:
    return {
        "number": 234,
        "head": {"sha": HEAD},
        "base": {"repo": {"full_name": gate.REPO}, "ref": "main", "sha": BASE},
        "draft": False,
        "state": state,
        "user": {"login": "writer"},
    }


def test_closed_after_inventory_skips_without_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXPECTED_HEAD", HEAD)
    monkeypatch.setattr("sys.argv", ["review_readiness.py", "--pr", "234", "--publish"])
    monkeypatch.setattr(gate, "_publisher", Mock(return_value=True))
    monkeypatch.setattr(gate, "_api", Mock(return_value=_pr_row("closed")))
    evaluate, publish = Mock(), Mock()
    monkeypatch.setattr(gate, "_evaluate", evaluate)
    monkeypatch.setattr(gate, "_publish", publish)
    assert gate.main() == 0
    evaluate.assert_not_called()
    publish.assert_not_called()
    with pytest.raises(ValueError, match="expected open PR"):
        gate._load(234, False)


@pytest.mark.parametrize("change", [{"number": 235}, {"head": {"sha": BASE}}, {"state": "unknown"}, {"base": {}}])
def test_invalid_closed_inventory_fails(monkeypatch: pytest.MonkeyPatch, change: gate.Row) -> None:
    monkeypatch.setenv("EXPECTED_HEAD", HEAD)
    monkeypatch.setattr(gate, "_api", Mock(return_value=_pr_row("closed") | change))
    publish = Mock()
    monkeypatch.setattr(gate, "_publish", publish)
    with pytest.raises((ValueError, KeyError)):
        gate._load(234, True)
    assert publish.call_args.args[1] == "error"


@pytest.mark.parametrize("event", ["schedule", "pull_request_target"])
def test_open_inventory_still_evaluates(monkeypatch: pytest.MonkeyPatch, event: str) -> None:
    monkeypatch.setenv("EXPECTED_HEAD", HEAD)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    row = _pr_row("open")
    monkeypatch.setattr(gate, "_api", Mock(return_value=row))
    publish = Mock()
    monkeypatch.setattr(gate, "_publish", publish)
    assert gate._load(234, True) == gate.candidate(row)
    assert publish.called == (event != "schedule")
