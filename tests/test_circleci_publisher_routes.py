from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts import circleci_publisher as publisher

ROOT = Path(__file__).resolve().parents[1]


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


def test_api_deadline_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a deadline during a request without accessing the network."""
    alarms: list[int] = []
    previous = publisher.signal.getsignal(publisher.signal.SIGALRM)

    def expire(*_args: object) -> None:
        publisher.signal.raise_signal(publisher.signal.SIGALRM)

    monkeypatch.setattr(publisher.signal, "alarm", alarms.append)
    monkeypatch.setattr(publisher, "build_opener", expire)
    with pytest.raises(publisher.PublisherError, match="deadline"):
        publisher._github(publisher.Runner(Path.cwd()), "fixture", f"{publisher.API}/pulls")
    assert alarms == [180, 0]
    assert publisher.signal.getsignal(publisher.signal.SIGALRM) == previous


def _preflight(root: Path) -> subprocess.CompletedProcess[str]:
    script = ROOT / "scripts/publisher-preflight.sh"
    return subprocess.run(["bash", str(script)], cwd=root, capture_output=True, text=True)


def test_preflight_checkout(tmp_path: Path) -> None:
    """Exercise the actual gate without a network connection or credentials."""
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    origin = ["git", "remote", "add", "origin", "https://github.com/example/other.git"]
    subprocess.run(origin, cwd=tmp_path, check=True)
    result = _preflight(tmp_path)
    assert result.returncode and "unexpected repository origin" in result.stderr
    update = ["git", "remote", "set-url", "origin", "https://github.com/jscraik/skills-sdk.git"]
    subprocess.run(update, cwd=tmp_path, check=True)
    result = _preflight(tmp_path)
    if sys.platform == "linux":
        assert result.returncode == 0, result.stderr
    (tmp_path / ".tmp").symlink_to(tmp_path, target_is_directory=True)
    result = _preflight(tmp_path)
    assert result.returncode and "ownership or link" in result.stderr
