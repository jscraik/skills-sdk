"""Installed calibration proof: controlled callbacks, not live model judging."""

from __future__ import annotations

import asyncio
import inspect
import json
import subprocess
import sys
from collections import UserDict, UserList
from collections.abc import Callable
from dataclasses import fields, replace
from pathlib import Path
from typing import Literal, cast

from pydantic import ValidationError, model_serializer

import skills_sdk
from skills_sdk.evaluation import (
    CalibrationProbeExecution,
    CalibrationTrialAdapters,
    DimensionalJudgeInput,
    SelectedCaseDefinition,
    SuppliedTextProviderAdapter,
    execute_matched_calibration,
    execute_scorer_calibration,
    load_selected_case,
)
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models import (
    CalibrationJudgeVerdict,
    MatchedCalibrationReceipt,
    ObservedCalibrationPlan,
    ObservedCalibrationReceipt,
)
from skills_sdk.models.matched_comparison import MatchedComparisonRubric, MatchedVariantJudgment
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers import JsonValue, ProviderAdapterComplete


def prepare(root: Path) -> None:
    """Build synthetic inputs before entering the installed environment."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from test_observed_calibration import _batch, _host_input

    root.mkdir()
    plan, executions, _ = _batch(root)
    (root / "host-input.json").write_text(json.dumps(_host_input(plan, executions)), encoding="utf-8")
    (root / "dimensional").mkdir()
    payload = _dimensional_payload(root / "dimensional")
    (root / "dimensional.json").write_text(json.dumps(payload), encoding="utf-8")


def _dimensional_payload(directory: Path) -> dict[str, object]:
    """Serialize the two-trial dimensional plan and supplied execution frames."""
    from test_matched_calibration import _dimensions
    from test_matched_comparison import _plan
    from test_matched_offline_cli import _variant

    plan, frames, _ = _dimensions(directory, trials=2)
    rubric = _plan().rubric
    return {
        "plan": plan.model_dump(mode="json"),
        "rubric": rubric.model_dump(mode="json"),
        "executions": [_variant(item, rubric) for item in frames],
    }


class FixtureJudge:
    """Observe callback invocation without importing repository test helpers."""

    def __init__(self, data: dict[str, object], events: list[str]) -> None:
        """Parse the numeric fixture and initialize callback and lifecycle tracking."""
        self.identity = ProviderIdentityV2.model_validate(data["identity"])
        self.parameters = ScorerJudgeParameters.model_validate(data["parameters"])
        self.verdict = CalibrationJudgeVerdict.model_validate(data["verdict"])
        self.events = events
        self.single_use = False
        self.closed = False

    async def judge(self, inputs: SelectedCaseJudgeInput) -> CalibrationJudgeVerdict:
        """Return retained fixture verdict through an actually invoked callback."""
        assert "expected_label" not in {item.name for item in fields(inputs)}
        assert not (self.single_use and self.closed)
        self.events.append("judge")
        return self.verdict

    async def cleanup(self) -> None:
        """Close the controlled capability when single-use proof is selected."""
        if self.single_use:
            assert not self.closed
            self.closed = True
            self.events.append("judge_closed")


class ClosingProvider:
    """Fail if a closed installed provider capability is invoked twice."""

    def __init__(self, delegate: SuppliedTextProviderAdapter, events: list[str]) -> None:
        """Wrap a supplied provider with shared events and an initially open state."""
        self.delegate, self.events = delegate, events
        self.descriptor = delegate.descriptor
        self.closed = False

    async def complete(self, request: ProviderExecutionRequest, input_payload: JsonValue) -> ProviderAdapterComplete:
        """Reject calls after cleanup and record each delegated completion."""
        assert not self.closed
        self.events.append("provider")
        return await self.delegate.complete(request, input_payload)

    async def cleanup(self) -> None:
        """Close the provider once, record the event and clean up its delegate."""
        assert not self.closed
        self.closed = True
        self.events.append("provider_closed")
        await self.delegate.cleanup()


class DimensionalFixtureJudge:
    """Single-use dimensional capability for installed held-out proof."""

    def __init__(self, raw: dict[str, object], events: list[str]) -> None:
        """Parse a dimensional fixture and initialize its single-use lifecycle."""
        self.identity = ProviderIdentityV2.model_validate(raw["identity"])
        self.parameters = ScorerJudgeParameters.model_validate(raw["parameters"])
        self.judgment = MatchedVariantJudgment.model_validate(raw["judgment"])
        self.events, self.closed = events, False

    async def judge(self, inputs: object) -> MatchedVariantJudgment:
        """Return the fixture judgment only while open and without held-out labels."""
        assert isinstance(inputs, DimensionalJudgeInput)
        assert not self.closed and "expected_label" not in {item.name for item in fields(inputs)}
        self.events.append("judge")
        return self.judgment

    async def cleanup(self) -> None:
        """Close the judge once and record its cleanup event."""
        assert not self.closed
        self.closed = True
        self.events.append("judge_closed")


def _dimensional(root: Path) -> None:
    """Verify installed dimensional trials reject missing pairs and accept fresh ones."""
    data = json.loads((root / "dimensional.json").read_text())
    plan = ObservedCalibrationPlan.model_validate(data["plan"])
    rubric = MatchedComparisonRubric.model_validate(data["rubric"])
    events: list[str] = []
    valid = tuple(_dimensional_frame(item, events) for item in data["executions"])
    invalid = (replace(valid[0], trial_adapters=()), *valid[1:])
    rejected = asyncio.run(execute_matched_calibration(plan, rubric, invalid))
    assert rejected.status == "blocked" and events == []
    accepted = asyncio.run(execute_matched_calibration(plan, rubric, valid))
    _check_dimensional_recovery(accepted, events)


def _check_dimensional_recovery(accepted: MatchedCalibrationReceipt, events: list[str]) -> None:
    """Require all six two-trial probes to execute and clean up without claiming release authority."""
    assert accepted.status == "pass" and len(accepted.judgments) == 12
    assert accepted.calibration is not None
    assert accepted.calibration.judge_invocation_count == 12
    assert events.count("provider_closed") == events.count("judge_closed") == 12
    assert not accepted.promotion_authorized and not accepted.external_authenticity_verified
    print("installed six-probe two-trial stateful dimensional calibration rejection/recovery: pass")


def _dimensional_frame(item: dict[str, object], events: list[str]) -> CalibrationProbeExecution:
    """Bind two fresh single-use adapter pairs to a release-mode case."""
    pairs = tuple(_dimensional_pair(item, events) for _ in range(2))
    return CalibrationProbeExecution(
        _load_dimensional_case(item),
        ProviderExecutionRequest.model_validate(item["request"]),
        SelectedCaseExecutionInput(cast(JsonValue, item["input_payload"]), item["safety_evidence"]),
        pairs[0].provider,
        pairs[0].judge,
        pairs[1:],
    )


def _load_dimensional_case(item: dict[str, object]) -> SelectedCaseDefinition:
    return load_selected_case(
        Path(_fixture_text(item["package_root"])),
        source_revision=_fixture_text(item["source_revision"]),
        case_id=_fixture_text(item["case_id"]),
        mode="release",
    )


def _dimensional_pair(item: dict[str, object], events: list[str]) -> CalibrationTrialAdapters:
    """Create an independent provider and dimensional judge for one trial."""
    return CalibrationTrialAdapters(
        ClosingProvider(_supplied_provider(_fixture_mapping(item["provider"])), events),
        DimensionalFixtureJudge(_fixture_mapping(item["judge"]), events),
    )


def _supplied_provider(data: dict[str, object]) -> SuppliedTextProviderAdapter:
    """Create a supplied-offline provider with its retained descriptor and evidence."""
    return SuppliedTextProviderAdapter(
        TextProviderAdapterDescriptor.model_validate(data["descriptor"]),
        _fixture_text(data["output_text"]),
        tuple(map(_fixture_text, _fixture_list(data["evidence_refs"]))),
    )


def _executions(root: Path, data: dict[str, object], events: list[str]) -> tuple[CalibrationProbeExecution, ...]:
    """Build the scorer calibration probe set from supplied observations."""
    candidate = _fixture_mapping(_fixture_mapping(data["plan"])["candidate"])
    revision = _fixture_text(candidate["source_revision"])
    items = map(_fixture_mapping, _fixture_list(data["executions"]))
    return tuple(_scorer_frame(root / "simplify", revision, item, events) for item in items)


def _scorer_frame(source: Path, revision: str, item: dict[str, object], events: list[str]) -> CalibrationProbeExecution:
    """Bind a source-selected probe to its controlled capabilities."""
    selected = load_selected_case(
        source, source_revision=revision, case_id=_fixture_text(item["case_id"]), mode=_fixture_mode(item["mode"])
    )
    return CalibrationProbeExecution(
        selected,
        ProviderExecutionRequest.model_validate(item["request"]),
        SelectedCaseExecutionInput(cast(JsonValue, item["input_payload"]), item["safety_evidence"]),
        _supplied_provider(_fixture_mapping(item["provider"])),
        FixtureJudge(_fixture_mapping(item["judge"]), events),
    )


def _api(root: Path, original: dict[str, object]) -> None:
    events: list[str] = []
    plan = ObservedCalibrationPlan.model_validate(original["plan"])
    valid = _executions(root, original, events)
    accepted = asyncio.run(execute_scorer_calibration(plan, valid))
    _assert_numeric_recovery(accepted, plan, events)
    events.clear()
    invalid = json.loads(json.dumps(original))
    invalid["executions"][1]["request"]["case_id"] = "other-case"
    rejected = asyncio.run(execute_scorer_calibration(plan, _executions(root, invalid, events)))
    assert rejected.status == "blocked" and rejected.judge_invocation_count == 0 and events == []
    assert asyncio.run(execute_scorer_calibration(plan, valid)).status == "pass"
    events.clear()
    _ingress(plan, valid, events)


def _assert_numeric_recovery(
    accepted: ObservedCalibrationReceipt, plan: ObservedCalibrationPlan, events: list[str]
) -> None:
    assert accepted.status == "pass" and events == ["judge", "judge"] and not accepted.external_authenticity_verified
    assert accepted.plan is not None and accepted.plan.candidate == plan.candidate


def _repeated_api(root: Path, original: dict[str, object]) -> None:
    """Reject reused capabilities before execution, then run fresh stateful pairs."""
    data = _two_trial_payload(original)
    plan = ObservedCalibrationPlan.model_validate(data["plan"])
    events: list[str] = []
    first, second = (_executions(root, data, events) for _ in range(2))
    valid = tuple(_repeat_probe(a, b, events) for a, b in zip(first, second, strict=True))
    _check_reuse_rejection(plan, valid, events)
    accepted = asyncio.run(execute_scorer_calibration(plan, valid))
    _check_repeated_recovery(accepted, events)


def _two_trial_payload(original: dict[str, object]) -> dict[str, object]:
    """Set two trials consistently on the plan and all judge parameters."""
    data = json.loads(json.dumps(original))
    data["plan"]["parameters"]["trial_count"] = 2
    for item in data["executions"]:
        item["judge"]["parameters"]["trial_count"] = 2
    return data


def _repeat_probe(
    first: CalibrationProbeExecution, second: CalibrationProbeExecution, events: list[str]
) -> CalibrationProbeExecution:
    """Pair independent single-use scorer capabilities for one probe."""
    _fixture_judge(first).single_use = _fixture_judge(second).single_use = True
    assert isinstance(first.provider, SuppliedTextProviderAdapter)
    assert isinstance(second.provider, SuppliedTextProviderAdapter)
    return replace(
        first,
        provider=ClosingProvider(first.provider, events),
        trial_adapters=(CalibrationTrialAdapters(ClosingProvider(second.provider, events), second.judge),),
    )


def _check_reuse_rejection(
    plan: ObservedCalibrationPlan, valid: tuple[CalibrationProbeExecution, ...], events: list[str]
) -> None:
    """Check a reused provider and judge are rejected before callbacks."""
    first = valid[0]
    reused = CalibrationTrialAdapters(first.provider, first.judge)
    invalid = (replace(first, trial_adapters=(reused,)), *valid[1:])
    rejected = asyncio.run(execute_scorer_calibration(plan, invalid))
    assert rejected.blocker is not None
    assert rejected.status == "blocked" and rejected.blocker.code == "calibration_capability_reuse"
    assert rejected.judge_invocation_count == 0 and events == []


def _check_repeated_recovery(accepted: ObservedCalibrationReceipt, events: list[str]) -> None:
    """Verify fresh pairs execute in trial order and close exactly once."""
    assert accepted.status == "pass" and accepted.judge_invocation_count == 4
    assert [row.trial_index for row in accepted.results] == [0, 1, 0, 1]
    assert events.count("provider_closed") == events.count("judge_closed") == 4
    assert not accepted.promotion_authorized and not accepted.external_authenticity_verified
    print("installed stateful repeated calibration rejection/recovery: pass")


def _ingress(plan: ObservedCalibrationPlan, valid: tuple[CalibrationProbeExecution, ...], events: list[str]) -> None:
    """Reject caller serializers, direct subclasses and bytes in the installed API."""
    _reject_serializer(plan, valid, events)
    verdict = _fixture_judge(valid[0]).verdict
    _reject_typed_evidence_bytes(verdict)
    _reject_evidence_containers(verdict)
    _reject_subclass_verdict(plan, valid, verdict)
    print("installed calibration raw/typed serializer, byte, container and subclass rejection/recovery: pass")


def _caller_provider(plan: ObservedCalibrationPlan, calls: list[str]) -> ProviderIdentityV2:
    """Build a malformed typed provider whose custom serializer masks its state."""

    class CallerProvider(ProviderIdentityV2):
        @model_serializer(mode="plain")
        def mask_members(self) -> dict[str, object]:
            calls.append("serializer")
            return plan.judge.model_dump(mode="python")

    return CallerProvider.model_construct(**plan.judge.__dict__).model_copy(update={"provider_kind": "bogus"})


def _reject_serializer(
    plan: ObservedCalibrationPlan, valid: tuple[CalibrationProbeExecution, ...], events: list[str]
) -> None:
    """Reject direct and masked provider state without invoking its serializer or judge."""
    calls: list[str] = []
    forged = _caller_provider(plan, calls)
    for judge in (forged, UserDict({"provider": forged})):
        blocked = asyncio.run(execute_scorer_calibration({**plan.model_dump(mode="json"), "judge": judge}, valid))
        assert blocked.blocker is not None
        assert blocked.blocker.code == "invalid_calibration_input" and blocked.judge_invocation_count == 0
        assert calls == [] and events == []


def _reject_typed_evidence_bytes(verdict: CalibrationJudgeVerdict) -> None:
    """Reject byte-valued identities even when nested in typed evidence."""
    for field in ("provider", "judge"):
        identity = getattr(verdict.evidence, field)
        evidence = {
            **verdict.evidence.model_dump(mode="json"),
            field: identity.model_copy(update={"provider_id": b"synthetic-provider"}),
        }
        _assert_verdict_rejects(evidence, verdict, "installed mixed typed bytes must reject before coercion")


def _reject_evidence_containers(verdict: CalibrationJudgeVerdict) -> None:
    """Reject unsupported iterable containers before coercion."""
    for field in ("evidence_refs", "satisfied_assertion_ids"):
        member = getattr(verdict.evidence, field)[0].encode()
        for container in ({member}, UserList([member]), iter([member])):
            evidence = {**verdict.evidence.model_dump(mode="json"), field: container}
            _assert_verdict_rejects(evidence, verdict, "installed unsupported containers must reject before coercion")


def _assert_verdict_rejects(evidence: dict[str, object], verdict: CalibrationJudgeVerdict, reason: str) -> None:
    """Require the installed model to reject modified verdict evidence."""
    try:
        CalibrationJudgeVerdict.model_validate({"evidence": evidence, "score": verdict.score})
    except ValidationError:
        return
    raise AssertionError(reason)


def _reject_subclass_verdict(
    plan: ObservedCalibrationPlan, valid: tuple[CalibrationProbeExecution, ...], verdict: CalibrationJudgeVerdict
) -> None:
    """Reject a direct subclass returned by a callback and recover with the original verdict."""

    class CallerVerdict(CalibrationJudgeVerdict):
        """No subclass may lose its identity before the wrap validator."""

    judge = _fixture_judge(valid[0])
    judge.verdict = CallerVerdict.model_construct(**verdict.__dict__)
    blocked = asyncio.run(execute_scorer_calibration(plan, valid))
    assert blocked.status == "blocked" and blocked.judge_invocation_count == 1 and blocked.results == ()
    judge.verdict = verdict
    assert asyncio.run(execute_scorer_calibration(plan, valid)).status == "pass"


def _cli(root: Path) -> tuple[int, dict[str, object]]:
    """Run the installed observed-calibration command with supplied-offline adapters."""
    executable = Path(sys.executable).with_name("skills-sdk.exe" if sys.platform == "win32" else "skills-sdk")
    base = [str(executable), "eval", "observed-calibration", str(root / "simplify")]
    options = ["--source-revision", "1" * 40, "--host-input", str(root / "host-input.json")]
    command = [*base, *options, "--adapter-mode", "supplied-offline", "--json", "--robot"]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    assert not result.stderr, result.stderr
    return result.returncode, json.loads(result.stdout)


def check(root: Path) -> None:
    """Exercise installed-only API and CLI acceptance, rejection and recovery."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    assert "pytest" not in sys.modules
    original = json.loads((root / "host-input.json").read_text(encoding="utf-8"))
    _api(root, original)
    _repeated_api(root, original)
    _dimensional(root)
    _check_cli_recovery(root, original)
    assert not any("agent_skills" in name or "skills_foundry" in name for name in sys.modules)
    print("installed observed calibration API/CLI accept, reject and recovery: pass (controlled offline only)")


def _check_cli_recovery(root: Path, original: dict[str, object]) -> None:
    """Accept, block missing safety evidence, and accept the restored input."""
    path = root / "host-input.json"
    for accepted in (True, False, True):
        payload = _two_trial_payload(original)
        if not accepted:
            _fixture_mapping(_fixture_list(payload["executions"])[1])["safety_evidence"] = None
        path.write_text(json.dumps(payload), encoding="utf-8")
        _check_cli_receipt(_cli(root), accepted)


def _check_cli_receipt(result: tuple[int, dict[str, object]], accepted: bool) -> None:
    """Verify installed JSON status, invocation count, and authority boundaries."""
    code, receipt = result
    assert code == (0 if accepted else 2)
    assert receipt["status"] == ("pass" if accepted else "blocked")
    assert receipt["judge_invocation_count"] == (4 if accepted else 0)
    assert receipt["promotion_authorized"] is False and receipt["external_authenticity_verified"] is False


def _invoke_untyped_fixture[T](target: Callable[..., T], /, *args: object, **kwargs: object) -> T:
    """Exercise runtime validation with inputs an untyped Python caller can supply."""
    bound = inspect.signature(target).bind(*args, **kwargs)
    return target(*bound.args, **bound.kwargs)


def _fixture_instance[T](value: object, expected: type[T]) -> T:
    assert isinstance(value, expected)
    return value


def _fixture_present[T](value: T | None) -> T:
    assert value is not None
    return value


def _fixture_mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict) and all(isinstance(key, str) for key in value)
    return value


def _fixture_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return value


def _fixture_text(value: object) -> str:
    assert isinstance(value, str)
    return value


def _fixture_mode(value: object) -> Literal["smoke", "release"]:
    assert value in ("smoke", "release")
    return "smoke" if value == "smoke" else "release"


def _fixture_judge(probe: CalibrationProbeExecution) -> FixtureJudge:
    judge = probe.judge
    assert isinstance(judge, FixtureJudge)
    return judge


if __name__ == "__main__":
    mode, directory = sys.argv[1:]
    if mode == "--prepare":
        prepare(Path(directory).resolve())
    elif mode == "--check":
        check(Path(directory).resolve())
    else:
        raise ValueError("select --prepare or --check")
