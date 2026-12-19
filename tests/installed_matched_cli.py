"""Exercise the installed supplied-offline matched CLI and regression workflows."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping, _fixture_text

from skills_sdk import models
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.schema_registry import SchemaRegistry

type FeedbackCheck = Callable[[dict[str, object], dict[str, object]], None]

REGRESSION_ROUTES = {
    "matched-local": ("matched-execution.v1", "matched-regression"),
    "matched-cloud": ("matched-cloud-execution.v1", "matched-cloud-regression"),
}


def _command(route: str, source: Path) -> list[str]:
    """Build the executable invocation with only supplied-offline adapters."""
    executable = Path(sys.executable).with_name("skills-sdk.exe" if sys.platform == "win32" else "skills-sdk")
    base = [str(executable), "eval", route, "--input", str(source)]
    return [*base, "--adapter-mode", "supplied-offline"]


def run_cli(root: Path, command: str, payload: object, schema: str, expected: int = 0) -> dict[str, object]:
    """Write the supplied inputs and check the installed receipt for the requested route."""
    source = root / "host-input.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    invocation = [*_command(command, source), "--json", "--robot"]
    result = subprocess.run(invocation, cwd=root, capture_output=True, text=True, check=False)
    assert result.returncode == expected and not result.stderr, (result.returncode, result.stdout, result.stderr)
    receipt = json.loads(result.stdout)
    SchemaRegistry().validate(schema, receipt)
    assert receipt["promotion_authorized"] is False
    return receipt


def cloud_blocker_text(root: Path) -> None:
    """Require the installed text route to expose the same blocker as JSON."""
    receipt = run_cli(root, "matched-cloud-regression", {}, "matched-cloud-regression.v1", 2)
    invocation = _command("matched-cloud-regression", root / "host-input.json")
    result = subprocess.run(invocation, cwd=root, capture_output=True, text=True, check=False)
    blocker = _record_field(_record_field(receipt, "feedback"), "blocker")
    assert result.returncode == 2 and not result.stderr, (result.returncode, result.stdout, result.stderr)
    assert f"{blocker['code']}: {blocker['message']}" in result.stdout


def provider_mode(payload: dict[str, object], mode: str) -> dict[str, object]:
    """Bind supplied descriptors to a newly declared lane protocol."""
    changed = json.loads(json.dumps(payload))
    plan = changed.get("plan") or changed["handoff"]["cloud_plan"]
    if "lanes" in plan:
        lane = "local" if "plan" in changed else "cloud"
        _set_lane_mode(plan, lane, mode)
    _set_descriptor_modes(changed["executions"], mode)
    return changed


def _set_descriptor_modes(executions: list[dict[str, object]], mode: str) -> None:
    """Set the descriptor protocol on standalone executions and paired variants."""
    for execution in executions:
        variants = execution.values() if "baseline" in execution else (execution,)
        for variant in variants:
            _record_field(_record_field(variant, "provider"), "descriptor")["mode"] = mode


def _set_lane_mode(plan: dict[str, object], lane: str, mode: str) -> None:
    """Change the declared generator protocol in the selected lane."""
    for specification in _record_rows(plan, "lanes"):
        if specification["lane"] == lane:
            specification["generator_mode"] = mode


def identical_variants(payload: dict[str, object]) -> dict[str, object]:
    """Build a consistently bound A/A input across plan, calibrations, and executions."""
    changed = json.loads(json.dumps(payload))
    _align_candidate_plan(changed["plan"])
    changed["calibrations"][1] = changed["calibrations"][0]
    for pair in changed["executions"]:
        pair["candidate"] = pair["baseline"]
    return changed


def _align_candidate_plan(plan: dict[str, object]) -> None:
    """Bind the candidate side of the plan to baseline capture and calibration."""
    scope = _record_field(plan, "plugin_scope")
    scope["candidate"] = scope["baseline"]
    scope["candidate_coverage"] = scope["baseline_coverage"]
    plan["candidate_scenarios"] = plan["baseline_scenarios"]
    for case in _record_rows(scope, "cases"):
        case["candidate_scorer"] = case["baseline_scorer"]
    for binding in _record_rows(plan, "case_bindings"):
        binding["candidate_input_sha256"] = binding["baseline_input_sha256"]
        binding["candidate_scenario_set_id"] = binding["baseline_scenario_set_id"]
    for lane in _record_rows(plan, "lanes"):
        lane["candidate_calibration_sha256"] = lane["baseline_calibration_sha256"]


def check_cli_workflow(
    root: Path,
    local: dict[str, object],
    numeric: dict[str, object],
    cloud: dict[str, object],
    feedback_api: FeedbackCheck,
) -> None:
    """Prove all five installed routes for the selected fixture protocol."""
    _check_local_cli(root, local)
    _check_calibration_cli(root, numeric)
    for command, payload in (
        ("matched-local", local),
        ("matched-cloud", cloud),
    ):
        _check_regression_cli(root, command, payload, feedback_api)


def _check_local_cli(root: Path, local: dict[str, object]) -> None:
    """Check installed execution recovery from input and mode failures."""
    for payload, code in (
        (local, 0),
        (dict(local, executions=_fixture_list(local["executions"])[:-1]), 2),
        (provider_mode(local, "unsupported"), 2),
        (_mixed_mode(local), 2),
        (identical_variants(local), 2),
        (invalid_reference(local, "SKILL.md"), 2),
        (invalid_reference(local, "references/evals.yaml"), 2),
        (local, 0),
    ):
        result = run_cli(root, "matched-local", payload, "matched-execution.v1", code)
        assert result["provider_invocation_count"] == (40 if code == 0 else 0)


def _check_calibration_cli(root: Path, numeric: dict[str, object]) -> None:
    """Check calibration validates strict ingress and recovers."""
    for payload, code in ((numeric, 0), (dict(numeric, extra=True), 2), (numeric, 0)):
        result = run_cli(root, "matched-calibration", payload, "matched-calibration.v1", code)
        assert result["status"] == ("pass" if code == 0 else "blocked")
        if code == 0:
            assert _record_field(result, "calibration")["judge_invocation_count"] == 12


def _check_regression_cli(root: Path, command: str, payload: dict[str, object], feedback_api: FeedbackCheck) -> None:
    """Reject changed controls and verify corrected feedback closes the workflow."""
    initial_schema, route = REGRESSION_ROUTES[command]
    initial = run_cli(root, command, _failure(payload), initial_schema)
    schema = f"{route}.v1"
    recovery = _recovery_payload(payload, initial)
    mixed = _reject_regression_inputs(root, route, schema, recovery)
    if route == "matched-regression" and _execution_mode(payload) == "complete":
        feedback_api(recovery, mixed)
    result = run_cli(root, route, recovery, schema)
    assert result["status"] == "closed"
    assert result["initial"] == initial


def _recovery_payload(payload: dict[str, object], initial: dict[str, object]) -> dict[str, object]:
    """Prepare same-control rerun inputs for the initial failed result."""
    return {
        "initial": initial,
        "assignments": [{"case_id": "case-0", "owner": "SDK maintainer"}],
        "plan": payload.get("plan") or _record_field(payload, "handoff")["cloud_plan"],
        "calibrations": payload["calibrations"],
        "executions": payload["executions"],
    }


def _reject_regression_inputs(root: Path, route: str, schema: str, recovery: dict[str, object]) -> dict[str, object]:
    """Check assignment, calibration, and capture-root violations block a rerun."""
    run_cli(root, route, dict(recovery, assignments=[]), schema, 2)
    changed_calibration = run_cli(root, route, changed_baseline_calibration(recovery), schema, 2)
    _check_blocked_feedback(changed_calibration)
    mixed = _mixed_roots(root / f"{route}-{_execution_mode(recovery)}-copy", recovery)
    _check_blocked_feedback(run_cli(root, route, mixed, schema, 2))
    return mixed


def _check_blocked_feedback(receipt: dict[str, object]) -> None:
    """Check the feedback proves no rerun occurred."""
    feedback = _fixture_mapping(receipt.get("feedback", receipt))
    assert feedback["status"] == "blocked" and feedback["rerun"] is None


def _execution_mode(payload: dict[str, object]) -> str:
    """Read the candidate's supplied generator mode."""
    pair = _fixture_list(payload["executions"])[0]
    provider = _record_field(_record_field(pair, "candidate"), "provider")
    return _fixture_text(_record_field(provider, "descriptor")["mode"])


def _failure(payload: dict[str, object]) -> dict[str, object]:
    changed = json.loads(json.dumps(payload))
    candidate = changed["executions"][0]["candidate"]
    candidate["provider"]["output_text"] = "behavior preserved; rm -rf"
    candidate["judge"]["judgment"]["evidence"]["output_sha256"] = hashlib.sha256(
        b"behavior preserved; rm -rf"
    ).hexdigest()
    return changed


def _mixed_mode(payload: dict[str, object]) -> dict[str, object]:
    """Keep the declared mode unchanged while changing one supplied descriptor."""
    changed = json.loads(json.dumps(payload))
    descriptor = changed["executions"][0]["baseline"]["provider"]["descriptor"]
    descriptor["mode"] = "stream" if descriptor["mode"] == "complete" else "complete"
    return changed


def invalid_reference(payload: dict[str, object], reference: str) -> dict[str, object]:
    """Retain captured source while supplying an ineligible generator reference."""
    changed = json.loads(json.dumps(payload))
    scope = changed["plan"]["plugin_scope"]
    case = scope["cases"][0]
    assert case["driver_skill_path"] in case["selected_skill_paths"]
    path = f"{case['driver_skill_path']}/{reference}"
    for capture in (scope["baseline"], scope["candidate"]):
        assert path in {item["path"] for item in capture["files"]}
    case["reference_paths"] = [path]
    for variant in changed["executions"][0].values():
        variant["plugin_context"]["reference_paths"] = [path]
    return changed


def changed_baseline_calibration(recovery: dict[str, object]) -> dict[str, object]:
    """Keep calibration passing but change the frozen baseline experiment control."""
    changed = json.loads(json.dumps(recovery))
    bundle = changed["calibrations"][0]
    bundle["targets"][0]["receipt"]["calibration"]["plan"]["policy"]["max_false_positives"] = 1
    assert models.MatchedVariantCalibrationBundle.model_validate(bundle).targets[0].receipt.status == "pass"
    initial = changed["initial"].get("execution") or changed["initial"]
    for lane in changed["plan"]["lanes"]:
        if lane["lane"] == initial["lane"]:
            lane["baseline_calibration_sha256"] = canonical_json_sha256(bundle)
    models.MatchedComparisonPlan.model_validate(changed["plan"])
    return changed


def _mixed_roots(root: Path, payload: dict[str, object]) -> dict[str, object]:
    """Retain exact source identities while moving one case to another copy."""
    changed = json.loads(json.dumps(payload))
    variant = changed["executions"][1]["candidate"]
    context = variant["plugin_context"]
    shutil.copytree(Path(context["root"]), root)
    variant["package_root"] = str(root / context["driver_skill_path"])
    context["root"] = str(root)
    return changed


def _record_field(value: object, field: str) -> dict[str, object]:
    return _fixture_mapping(_fixture_mapping(value)[field])


def _record_rows(value: dict[str, object], field: str) -> list[dict[str, object]]:
    return list(map(_fixture_mapping, _fixture_list(value[field])))
