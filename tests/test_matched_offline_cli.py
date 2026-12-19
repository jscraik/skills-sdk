"""Controlled offline CLI observes callbacks, rejects input and recovers."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import pytest
from installed_observed_calibration_smoke import _fixture_instance, _fixture_mapping
from test_matched_calibration import _dimensions
from test_matched_comparison import _plan
from test_matched_execution import _matched
from test_provider_call import _provider_request
from test_selected_case_evaluation import _evidence

from skills_sdk.cli.main import main
from skills_sdk.cli.matched_offline import _FixtureProvider
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, MatchedVariantExecution
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedDimensionJudgment, MatchedVariantJudgment
from skills_sdk.models.pre_execution_safety import PreExecutionSafetyEvidence
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.providers import DEFAULT_PROVIDER_CALL_LIMITS, ProviderCallOutcome, execute_provider_call


@pytest.mark.parametrize("provider_mode", ["complete", "stream"])
@pytest.mark.parametrize(
    "text", ["", "a" * 16_385, "\U0001f642" * 4_097], ids=["empty", "ascii-chunks", "unicode-chunks"]
)
def test_offline_provider_preserves_output_evidence_and_cleanup(
    provider_mode: Literal["complete", "stream"], text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def wrong_mode(*args: object) -> object:
        raise AssertionError("the descriptor selected the other provider protocol")

    monkeypatch.setattr(_FixtureProvider, "complete" if provider_mode == "stream" else "stream", wrong_mode)
    result = _offline_call(provider_mode, text)
    _assert_offline_provider_evidence(result, provider_mode, text)
    if provider_mode == "stream" and text:
        assert result.public_result.event_count > 2
        assert result.public_result.max_inflight_pulls == 1


def _assert_offline_provider_evidence(
    result: ProviderCallOutcome, provider_mode: Literal["complete", "stream"], text: str
) -> None:
    assert result.complete_text == text
    public = result.public_result
    assert public.status == "completed" and public.mode == provider_mode
    assert public.output_bytes == len(text.encode("utf-8"))
    assert public.output_sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert public.cleanup_attempted and public.cleanup_succeeded
    assert public.execution.evidence_refs == ("evidence/provider-result.json",)


@pytest.mark.parametrize("provider_mode", ["complete", "stream"])
def test_offline_provider_output_limit_rejects_then_recovers(provider_mode: Literal["complete", "stream"]) -> None:
    oversized = "a" * (DEFAULT_PROVIDER_CALL_LIMITS.output_bytes + 1)
    with pytest.raises(ContractError, match=r"^provider_output_too_large:"):
        _offline_call(provider_mode, oversized)
    _assert_offline_provider_evidence(_offline_call(provider_mode, "recovered"), provider_mode, "recovered")


def _offline_call(provider_mode: Literal["complete", "stream"], text: str) -> ProviderCallOutcome:
    request = _provider_request()
    adapter = _FixtureProvider(
        TextProviderAdapterDescriptor(provider=request.provider, mode=provider_mode),
        _plan().lanes[0].generator_parameters,
        text,
        ("evidence/provider-result.json",),
    )
    return asyncio.run(execute_provider_call(request, None, adapter))


def test_offline_trial_allocation_rejects_unbounded_fixture_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skills_sdk.cli import matched_offline

    plan, _calibrations, batch, _events = _matched(tmp_path)
    payload = _variant(batch[0].baseline, plan.rubric)
    _fixture_mapping(_fixture_mapping(payload["provider"])["parameters"])["trial_count"] = 10**9

    def unexpected_adapter(*args: object, **kwargs: object) -> object:
        raise AssertionError("unbounded trial input reached adapter allocation")

    monkeypatch.setattr(matched_offline, "_FixtureProvider", unexpected_adapter)
    with pytest.raises(ValueError, match="trial allocation"):
        matched_offline._variant(payload, matched=True)


def _variant(
    item: MatchedVariantExecution | CalibrationProbeExecution, rubric: object, provider_mode: str | None = None
) -> dict[str, object]:
    safety = _fixture_instance(item.inputs.safety_evidence, PreExecutionSafetyEvidence)
    result = {
        "package_root": str(item.definition._package_root),
        "source_revision": item.request.candidate.source_revision,
        "case_id": item.request.case_id,
        "request": item.request.model_dump(mode="json"),
        "input_payload": item.inputs.payload,
        "safety_evidence": safety.model_dump(mode="json"),
    }
    if isinstance(item, MatchedVariantExecution) and item.plugin_context is not None:
        result["plugin_context"] = _context_payload(item.plugin_context)
    return dict(result, provider=_provider_payload(item, provider_mode), judge=_judge_payload(item, rubric))


def _provider_payload(item: Any, provider_mode: str | None) -> dict[str, Any]:
    descriptor = item.provider.descriptor.model_dump(mode="json")
    if provider_mode is not None:
        descriptor["mode"] = provider_mode
    return {
        "descriptor": descriptor,
        "parameters": item.judge.parameters.model_dump(mode="json"),
        "output_text": item.provider.text,
        "evidence_refs": ["evidence/provider-result.json"],
    }


def _judge_payload(item: Any, rubric: Any) -> dict[str, Any]:
    judgment = MatchedVariantJudgment(
        evidence=_evidence(item.definition, item.request, item.provider.text),
        confidence="medium",
        dimensions=tuple(MatchedDimensionJudgment.model_validate(row) for row in _dimensions_payload(item, rubric)),
    )
    return {
        "identity": item.judge.identity.model_dump(mode="json"),
        "parameters": item.judge.parameters.model_dump(mode="json"),
        "judgment": judgment.model_dump(mode="json"),
    }


def _dimensions_payload(item: Any, rubric: Any) -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "dimension_id": dimension.dimension_id,
            "score": item.judge.score,
            "rationale": "Retained evidence supports this judgment.",
            "evidence_refs": ["evidence/assertion-review.json"],
        }
        for dimension in rubric.dimensions
    )


def _context_payload(context: Any) -> dict[str, Any]:
    return {
        "root": str(context.root),
        "validation": context.validation.model_dump(mode="json"),
        "driver_skill_path": context.driver_skill_path,
        "selected_skill_paths": list(context.selected_skill_paths),
        "reference_paths": list(context.reference_paths),
        "policy": (context.policy or context.validation.policy).model_dump(mode="json"),
        "safety_evidence": context.safety_evidence.model_dump(mode="json"),
    }


def _mode_plan(plan: MatchedComparisonPlan, provider_mode: str, lane: str) -> MatchedComparisonPlan:
    """Declare the intended protocol before generating any callback observations."""
    raw = plan.model_dump(mode="json")
    for specification in raw["lanes"]:
        if specification["lane"] == lane:
            specification["generator_mode"] = provider_mode
    return MatchedComparisonPlan.model_validate(raw)


@pytest.mark.parametrize("children,provider_mode", [(1, "complete"), (2, "complete"), (9, "complete"), (2, "stream")])
def test_offline_local_cli_whole_batch_rejection_and_recovery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], children: int, provider_mode: str
) -> None:
    plan, calibrations, batch, _ = _matched(tmp_path, child_count=children)
    plan = _mode_plan(plan, provider_mode, "local")
    pairs = _pairs(batch, plan.rubric, provider_mode)
    payload = _execution_payload(plan, calibrations, pairs)
    source = tmp_path / "execution.json"
    command = _offline_command("matched-local", source)
    for data, expected in ((dict(payload, executions=pairs[:-1]), 2), (payload, 0)):
        receipt = _invoke_case(command, source, data, capsys, expected)
        _assert_execution_counts(receipt, 0 if expected else 40)


def _assert_execution_counts(receipt: dict[str, Any], expected: int) -> None:
    SchemaRegistry().validate("matched-execution.v1", receipt)
    assert receipt["provider_invocation_count"] == receipt["judge_invocation_count"] == expected
    assert receipt["external_authenticity_verified"] is False


def _execution_payload(plan: Any, calibrations: Any, pairs: list[dict[str, object]]) -> dict[str, Any]:
    return {
        "plan": plan.model_dump(mode="json"),
        "calibrations": [item.model_dump(mode="json") for item in calibrations],
        "executions": pairs,
    }


def _offline_command(command: str, source: Path | str) -> list[str]:
    return ["eval", command, "--input", str(source), "--adapter-mode", "supplied-offline", "--json"]


def _invoke_case(
    command: list[str], source: Path, data: object, capsys: pytest.CaptureFixture[str], expected: int
) -> dict[str, Any]:
    source.write_text(json.dumps(data))
    assert main(command) == expected
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("provider_mode", ["complete", "stream"])
@pytest.mark.parametrize("trials", [1, 2])
def test_offline_dimensional_calibration_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], provider_mode: str, trials: int
) -> None:
    plan, batch, _ = _dimensions(tmp_path, trials=trials)
    source = tmp_path / "calibration.json"
    payload = _calibration_payload(plan, batch, provider_mode)
    command = _offline_command("matched-calibration", source)
    for data, expected in ((dict(payload, extra=True), 2), (payload, 0)):
        receipt = _invoke_case(command, source, data, capsys, expected)
        SchemaRegistry().validate("matched-calibration.v1", receipt)
        assert receipt["status"] == ("blocked" if expected else "pass")
        if not expected:
            assert receipt["calibration"]["judge_invocation_count"] == 6 * trials


def _calibration_payload(plan: Any, batch: tuple[Any, ...], provider_mode: str) -> dict[str, Any]:
    rubric = _plan().rubric
    return {
        "plan": plan.model_dump(mode="json"),
        "rubric": rubric.model_dump(mode="json"),
        "executions": [_variant(item, rubric, provider_mode) for item in batch],
    }


@pytest.mark.parametrize(
    "command,schema",
    [
        ("matched-cloud", "matched-cloud-execution.v1"),
        ("matched-regression", "matched-regression.v1"),
        ("matched-cloud-regression", "matched-cloud-regression.v1"),
    ],
)
def test_offline_remaining_routes_reject_malformed_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str, schema: str
) -> None:
    source = tmp_path / "bad.json"
    source.write_text('{"duplicate":1,"duplicate":2}')
    assert main(["eval", command, "--input", str(source), "--adapter-mode", "supplied-offline", "--json"]) == 2
    receipt = json.loads(capsys.readouterr().out)
    SchemaRegistry().validate(schema, receipt)
    assert receipt["status"] == "blocked"


def _run(command: str, payload: object, root: Path, capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    source = root / "run.json"
    source.write_text(json.dumps(payload))
    assert main(["eval", command, "--input", str(source), "--adapter-mode", "supplied-offline", "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _pairs(
    batch: tuple[MatchedCaseExecution, ...], rubric: object, provider_mode: str | None = None
) -> list[dict[str, object]]:
    return [
        {
            "baseline": _variant(item.baseline, rubric, provider_mode),
            "candidate": _variant(item.candidate, rubric, provider_mode),
        }
        for item in batch
    ]
