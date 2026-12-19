"""Prepare supplied-offline matched fixtures and check installed profile bindings."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from installed_matched_cli import run_cli
from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping

from skills_sdk import evaluation, models
from skills_sdk.providers.codex_profiles import CodexProfileSource, describe_codex_profile

if TYPE_CHECKING:
    from matched_execution_fixtures import MatchedFixture


PROFILE_CASES = (
    ("profile-local", "matched-local", "matched-execution.v1"),
    ("profile-calibration", "matched-calibration", "matched-calibration.v1"),
    ("profile-cloud", "matched-cloud", "matched-cloud-execution.v1"),
)


def prepare(root: Path) -> None:
    """Prepare safe fixtures before checks run in a separate wheel environment."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    root.mkdir()
    for name in ("local", "calibration", "cloud"):
        (root / name).mkdir()
    _write_payload(root, "local", _local_payload(root / "local"))
    _write_payload(root, "calibration", _numeric_payload(root / "calibration"))
    _write_payload(root, "cloud", _cloud_payload(root / "cloud"))
    _prepare_profiles(root)


def _write_payload(root: Path, name: str, payload: dict[str, object]) -> None:
    """Write one synthetic input file for the installed run."""
    (root / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")


def _local_payload(directory: Path) -> dict[str, object]:
    """Capture the local matched plan, calibrations, and supplied executions."""
    from test_matched_execution import _matched
    from test_matched_offline_cli import _pairs

    plan, calibrations, batch, _ = _matched(directory, child_count=2)
    return {
        "plan": plan.model_dump(mode="json"),
        "calibrations": [item.model_dump(mode="json") for item in calibrations],
        "executions": _pairs(batch, plan.rubric),
    }


def _numeric_payload(directory: Path) -> dict[str, object]:
    """Capture the calibration plan, rubric, and supplied executions."""
    from test_matched_calibration import _dimensions
    from test_matched_comparison import _plan
    from test_matched_offline_cli import _variant

    calibration, probes, _ = _dimensions(directory, trials=2)
    rubric = _plan().rubric
    return {
        "plan": calibration.model_dump(mode="json"),
        "rubric": rubric.model_dump(mode="json"),
        "executions": [_variant(item, rubric) for item in probes],
    }


def _cloud_payload(directory: Path) -> dict[str, object]:
    """Capture the cloud handoff, calibrations, and supplied executions."""
    from test_matched_handoff import _journey
    from test_matched_offline_cli import _pairs

    receipt, plan, calibrations, batch, _ = _journey(directory)
    return {
        "handoff": evaluation.prepare_matched_cloud_handoff(receipt, plan).model_dump(mode="json"),
        "calibrations": [item.model_dump(mode="json") for item in calibrations],
        "executions": _pairs(batch, plan.rubric),
    }


def _prepare_profiles(root: Path) -> None:
    """Bind new observations to explicit profiles and retain old receipts."""
    for name in ("profile-local", "profile-calibration"):
        (root / name).mkdir()
    local = _profile_local_payload(root / "profile-local")
    _write_payload(root, "profile-local", local)
    _write_payload(root, "profile-calibration", _profile_numeric_payload(root / "profile-calibration"))
    _prepare_profile_cloud(root, local)


def _profile_local_payload(directory: Path) -> dict[str, object]:
    """Capture local input bound to the offline profile."""
    from test_codex_profile_invocation import _CONFIGURED
    from test_matched_execution import _matched
    from test_matched_offline_cli import _pairs
    from test_matched_profile_cli_inputs import _profiles

    identity = describe_codex_profile(_CONFIGURED, model_revision="fixture-v1")
    plan, calibrations, batch, _ = _matched(directory, provider_identity=identity)
    return {
        "plan": plan.model_dump(mode="json"),
        "calibrations": [item.model_dump(mode="json") for item in calibrations],
        "executions": _pairs(batch, plan.rubric),
        "profiles": _profiles(plan),
    }


def _profile_numeric_payload(directory: Path) -> dict[str, object]:
    """Capture calibration input bound to the offline profile."""
    from test_matched_calibration import _dimensions
    from test_matched_offline_cli import _variant
    from test_matched_profile_cli_inputs import _profiles

    plan = _configured_profile_plan()
    calibration, probes, _ = _dimensions(directory, trials=2, provider_identity=plan.lanes[0].judge)
    return {
        "plan": calibration.model_dump(mode="json"),
        "rubric": plan.rubric.model_dump(mode="json"),
        "executions": [_variant(item, plan.rubric) for item in probes],
        "profile_plan": plan.model_dump(mode="json"),
        "profiles": _profiles(plan),
    }


def _configured_profile_plan() -> models.MatchedComparisonPlan:
    """Load the configured plan only in the fixture-producing environment."""
    from test_codex_profile_binding import _profile_plan
    from test_codex_profile_invocation import _CONFIGURED

    return _profile_plan(_CONFIGURED)


def _profile_local_receipt(local: dict[str, object]) -> models.MatchedExecutionReceipt:
    """Execute the profile-bound local handoff with supplied offline capability."""
    from skills_sdk.cli.matched_offline import _batch
    from skills_sdk.cli.matched_profiles import _profile_batch

    baseline, candidate = _fixture_list(local["calibrations"])
    return asyncio.run(
        evaluation.execute_matched_lane(
            local["plan"],
            "local",
            (baseline, candidate),
            _profile_batch(_batch(local["executions"]), local["plan"], local["profiles"]),
        )
    )


CLOUD_DEFAULTS = b"""
approval_policy = "never"
approvals_reviewer = "user"
default_permissions = "read-only"
model_reasoning_summary = "none"
model_reasoning_effort = "low"
web_search = "disabled"
hide_agent_reasoning = true
"""


def _prepare_profile_cloud(root: Path, local: dict[str, object]) -> None:
    """Generate profile-cloud input with the selected local candidate as baseline."""
    from test_codex_profile_binding import _CLOUD

    receipt = _profile_local_receipt(local)
    source = CodexProfileSource("oss-cloud.config.toml", _CLOUD, defaults_bytes=CLOUD_DEFAULTS)
    directory = root / "profile-cloud"
    directory.mkdir()
    _write_payload(root, "profile-cloud", _profile_cloud_payload(directory, source, receipt))


def _profile_cloud_payload(
    directory: Path, source: CodexProfileSource, local: models.MatchedExecutionReceipt
) -> dict[str, object]:
    """Bind the supplied cloud workflow to captured profile and local evidence."""
    from test_matched_offline_cli import _pairs
    from test_matched_profile_cli_inputs import _profiles

    plan, calibrations, batch, _ = _profile_cloud_executions(directory, source)
    handoff = evaluation.prepare_matched_cloud_handoff(local, plan)
    return {
        "handoff": _ready_handoff(handoff),
        "calibrations": [item.model_dump(mode="json") for item in calibrations],
        "executions": _pairs(batch, plan.rubric),
        "profiles": _profiles(plan, source),
    }


def _profile_cloud_executions(directory: Path, source: CodexProfileSource) -> MatchedFixture:
    """Build supplied cloud executions for the configured profile."""
    from test_matched_execution import _matched

    return _matched(
        directory,
        variants=(4.5, 5.0, "cloud"),
        provider_identity=describe_codex_profile(source, model_revision="fixture-v1"),
    )


def _ready_handoff(handoff: models.MatchedCloudHandoff) -> dict[str, object]:
    """Require a ready handoff before emitting cloud inputs."""
    assert handoff.status == "ready"
    return handoff.model_dump(mode="json")


def check_profiles(root: Path) -> None:
    """Check stale profile and malformed URL rejection, then exercise recovery."""
    for name, command, schema in PROFILE_CASES:
        payload = json.loads((root / f"{name}.json").read_text())
        stale = json.loads(json.dumps(payload))
        stale["profiles"]["judge"]["profile_toml"] += "\n"
        assert run_cli(root, command, stale, schema, 2)["status"] == "blocked"
        assert run_cli(root, command, _malformed_profile(payload), schema, 2)["status"] == "blocked"
        _check_profile_recovery(command, payload, run_cli(root, command, payload, schema))


def _malformed_profile(payload: dict[str, object]) -> dict[str, object]:
    """Corrupt the configured generator URL in its selected TOML source."""
    malformed = json.loads(json.dumps(payload))
    profile = malformed["profiles"]["generator"]
    field = "provider_toml" if profile["provider_toml"] is not None else "profile_toml"
    original = profile[field]
    profile[field] = original.replace("localhost:9999", "localhost:").replace(
        "https://example.invalid/v1", "https://example.invalid:/v1"
    )
    assert profile[field] != original
    return malformed


def _check_profile_recovery(command: str, payload: dict[str, object], accepted: dict[str, object]) -> None:
    """Check recovered profile execution remains bound to its plan and lane."""
    execution = _fixture_mapping(accepted.get("execution") or accepted)
    assert execution["external_authenticity_verified"] is False
    if command == "matched-local":
        assert accepted["plan"] == payload["plan"]
        assert accepted["provider_invocation_count"] == 40
        assert len(_fixture_list(_fixture_mapping(accepted["plan"])["case_bindings"])) == 10
    if command == "matched-cloud":
        assert _profile_baseline(execution["plan"]) == _profile_baseline(
            _fixture_mapping(payload["handoff"])["cloud_plan"]
        )
        assert execution["lane"] == "cloud" and execution["provider_invocation_count"] == 40


def _profile_baseline(plan: object) -> object:
    scope = _fixture_mapping(_fixture_mapping(plan)["plugin_scope"])
    return scope["baseline"]
