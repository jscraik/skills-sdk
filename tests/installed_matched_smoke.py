"""Installed matched workflow proof using synthetic, supplied-offline fixtures."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import cast

from installed_matched_cli import (
    changed_baseline_calibration,
    check_cli_workflow,
    cloud_blocker_text,
    identical_variants,
    invalid_reference,
    provider_mode,
)
from installed_matched_fixtures import check_profiles, prepare
from pydantic import BaseModel, model_serializer

import skills_sdk
from skills_sdk import evaluation, models
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
from skills_sdk.providers import JsonValue, ProviderAdapterComplete
from skills_sdk.validation import validate_plugin_package

PASS_MESSAGE = (
    "installed matched API complete and CLI complete/stream: acceptance, rejection and recovery pass (supplied-offline)"
)


@dataclass
class FixtureJudge:
    """Explicit fixture capability with no external resources or discovery."""

    identity: models.ProviderIdentityV2
    parameters: models.ScorerJudgeParameters
    judgment: models.MatchedVariantJudgment

    async def judge(self, inputs: evaluation.DimensionalJudgeInput) -> models.MatchedVariantJudgment:
        """Observe the callback without giving it held-out labels."""
        assert "expected_label" not in {item.name for item in fields(inputs)}
        return self.judgment

    async def cleanup(self) -> None:
        """Own no external resources."""


@dataclass
class FixtureProvider:
    """Supply text through the public adapter with explicit frozen settings."""

    delegate: evaluation.SuppliedTextProviderAdapter
    parameters: models.ScorerJudgeParameters

    @property
    def descriptor(self) -> TextProviderAdapterDescriptor:
        return self.delegate.descriptor

    async def complete(
        self, request: models.ProviderExecutionRequest, input_payload: JsonValue
    ) -> ProviderAdapterComplete:
        return await self.delegate.complete(request, input_payload)

    async def cleanup(self) -> None:
        await self.delegate.cleanup()


def _rejected(model: type[BaseModel], value: object) -> None:
    try:
        model.model_validate(value)
    except ValueError:
        return
    raise AssertionError("installed matched ingress accepted noncanonical input")


def _fixture_object(value: object) -> dict[str, object]:
    assert isinstance(value, dict) and all(isinstance(key, str) for key in value)
    return value


def _fixture_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return value


def _fixture_text(value: object) -> str:
    assert isinstance(value, str)
    return value


def _fixture_texts(value: object) -> tuple[str, ...]:
    return tuple(map(_fixture_text, _fixture_list(value)))


def _fixture_calibrations(value: object) -> tuple[object, object]:
    baseline, candidate = _fixture_list(value)
    return baseline, candidate


def _variant(raw: dict[str, object]) -> evaluation.MatchedVariantExecution:
    """Reconstruct a release-mode variant with only supplied-offline capabilities."""
    definition = _load_definition(raw)
    first = _trial_adapters(raw)
    repeats = tuple(_trial_adapters(raw) for _ in range(first.provider.parameters.trial_count - 1))
    return evaluation.MatchedVariantExecution(
        definition,
        models.ProviderExecutionRequest.model_validate(raw["request"]),
        SelectedCaseExecutionInput(cast(JsonValue, raw["input_payload"]), raw["safety_evidence"]),
        first.provider,
        first.judge,
        _plugin_context(_fixture_object(raw["plugin_context"])),
        repeats,
    )


def _load_definition(raw: dict[str, object]) -> evaluation.SelectedCaseDefinition:
    """Load the selected case from source in release mode."""
    return evaluation.load_selected_case(
        Path(_fixture_text(raw["package_root"])),
        source_revision=_fixture_text(raw["source_revision"]),
        case_id=_fixture_text(raw["case_id"]),
        mode="release",
    )


def _trial_adapters(raw: dict[str, object]) -> evaluation.MatchedTrialAdapters:
    """Attach fixture judge and provider behavior for one trial."""
    judge = _fixture_object(raw["judge"])
    return evaluation.MatchedTrialAdapters(
        _fixture_provider(_fixture_object(raw["provider"])),
        FixtureJudge(
            models.ProviderIdentityV2.model_validate(judge["identity"]),
            models.ScorerJudgeParameters.model_validate(judge["parameters"]),
            models.MatchedVariantJudgment.model_validate(judge["judgment"]),
        ),
    )


def _fixture_provider(raw: dict[str, object]) -> FixtureProvider:
    """Build a supplied text adapter with its frozen scorer parameters."""
    return FixtureProvider(
        evaluation.SuppliedTextProviderAdapter(
            TextProviderAdapterDescriptor.model_validate(raw["descriptor"]),
            _fixture_text(raw["output_text"]),
            _fixture_texts(raw["evidence_refs"]),
        ),
        models.ScorerJudgeParameters.model_validate(raw["parameters"]),
    )


def _plugin_context(context: dict[str, object]) -> evaluation.PluginExecutionContext:
    """Bind the supplied execution to captured plugin and safety evidence."""
    return evaluation.PluginExecutionContext(
        root=Path(_fixture_text(context["root"])),
        validation=models.PluginPackageValidation.model_validate(context["validation"]),
        driver_skill_path=_fixture_text(context["driver_skill_path"]),
        selected_skill_paths=_fixture_texts(context["selected_skill_paths"]),
        reference_paths=_fixture_texts(context["reference_paths"]),
        policy=models.PluginValidationPolicy.model_validate(context["policy"]),
        safety_evidence=models.PluginPreExecutionSafetyEvidence.model_validate(context["safety_evidence"]),
    )


def _batch(payload: dict[str, object]) -> tuple[evaluation.MatchedCaseExecution, ...]:
    """Load baseline and candidate executions in manifest order."""
    return tuple(
        evaluation.MatchedCaseExecution(
            _variant(_fixture_object(item["baseline"])), _variant(_fixture_object(item["candidate"]))
        )
        for item in map(_fixture_object, _fixture_list(payload["executions"]))
    )


def _api(payload: dict[str, object]) -> None:
    """Check installed lane execution, rejection, and complete recovery."""
    batch = _batch(payload)
    calibrations = _fixture_calibrations(payload["calibrations"])
    invalid = invalid_reference(payload, "SKILL.md")
    for plan, frames, expected in (
        (payload["plan"], batch, "completed"),
        (payload["plan"], batch[:-1], "blocked"),
        (invalid["plan"], _batch(invalid), "blocked"),
        (payload["plan"], batch, "completed"),
    ):
        receipt = asyncio.run(evaluation.execute_matched_lane(plan, "local", calibrations, frames))
        assert receipt.status == expected
        _check_execution_receipt(receipt, expected)


def _check_execution_receipt(receipt: models.MatchedExecutionReceipt, expected: str) -> None:
    """Check invocation counts and assessment parity for a completed receipt."""
    assert receipt.provider_invocation_count == (40 if expected == "completed" else 0)
    SchemaRegistry().validate("matched-execution.v1", receipt.model_dump(mode="json"))
    if expected != "completed":
        return
    for offset in (1, 2):
        extra = receipt.model_dump(mode="json")
        extra["provider_invocation_count"] += offset
        _rejected(models.MatchedExecutionReceipt, extra)
    pair = receipt.comparison(0)
    assessed = evaluation.assess_matched_pair(receipt.plan, "local", pair.baseline, pair.candidate)
    assert assessed == pair and not assessed.execution_performed


def _ingress(payload: dict[str, object]) -> None:
    """Prove canonical recovery without caller serializers or byte coercion."""
    plan = models.MatchedComparisonPlan.model_validate(payload["plan"])
    _reject_lane_coercion(plan.lanes[0])
    _rejected(models.MatchedComparisonPlan, identical_variants(payload)["plan"])
    for reference in ("SKILL.md", "references/evals.yaml"):
        _rejected(models.MatchedComparisonPlan, invalid_reference(payload, reference)["plan"])
    _reject_evidence_ref_bytes()
    assert models.MatchedComparisonPlan.model_validate(plan) == plan
    SchemaRegistry().validate("matched-comparison-plan.v1", plan.model_dump(mode="json"))


def _reject_lane_coercion(lane: models.MatchedLaneSpec) -> None:
    """Reject hidden provider fields and unknown lane keys without calling a serializer."""
    calls: list[str] = []

    class HiddenProvider(models.ProviderIdentityV2):
        @model_serializer(mode="plain")
        def disguise(self) -> dict[str, object]:
            calls.append("serializer")
            return lane.judge.model_dump(mode="python")

    hidden = HiddenProvider.model_construct(None, **dict(lane.judge.__dict__, provider_kind="bogus"))
    _rejected(models.MatchedLaneSpec, dict(lane.__dict__, judge=hidden))
    _rejected(models.MatchedLaneSpec, lane.model_copy(update={"unknown": True}))
    assert not calls


def _reject_evidence_ref_bytes() -> None:
    """Reject bytes in multiple iterable inputs and revalidate the original judgment."""
    dimension = models.MatchedDimensionJudgment(
        dimension_id="success", score=3.0, rationale="Evidence retained.", evidence_refs=("evidence/judgment.json",)
    )
    for refs in ([b"evidence/judgment.json"], {b"evidence/judgment.json"}, iter([b"evidence/judgment.json"])):
        _rejected(models.MatchedDimensionJudgment, dict(dimension.__dict__, evidence_refs=refs))
    assert models.MatchedDimensionJudgment.model_validate(dimension) == dimension


def _encoding_boundary(payload: dict[str, object]) -> None:
    """Reject freshly captured unreadable text and recover after restoring the reference."""
    record = _fixture_object(_fixture_list(payload["executions"])[0])
    item = _variant(_fixture_object(record["baseline"]))
    context = item.plugin_context
    assert context is not None
    target = context.root / context.reference_paths[0]
    original = target.read_bytes()
    try:
        target.write_bytes(b"\xff\xfe")
        _assert_reference_rejected(item, context)
    finally:
        target.write_bytes(original)
    recovered = evaluation.prepare_matched_plugin_context(item.definition, context)
    assert recovered == item.inputs.payload


def _assert_reference_rejected(
    item: evaluation.MatchedVariantExecution, context: evaluation.PluginExecutionContext
) -> None:
    """Require UTF-8 rejection despite successful fresh package capture."""
    assert context.validation.candidate is not None
    capture = validate_plugin_package(context.root, source_revision=context.validation.candidate.source_revision)
    assert capture.status == "pass"
    try:
        evaluation.prepare_matched_plugin_context(item.definition, replace(context, validation=capture))
    except ContractError as error:
        assert error.code == "invalid_matched_plugin_context" and "UTF-8" in error.message
        return
    raise AssertionError("Fresh invalid UTF-8 reached provider context")


class Trap:
    """Fail if blocked feedback touches a supplied execution capability."""

    def __init__(self) -> None:
        pass

    def __getattribute__(self, name: str) -> object:
        raise AssertionError(f"premature regression capability access: {name}")


class _TrapProvider(Trap, FixtureProvider):
    pass


class _TrapJudge(Trap, FixtureJudge):
    pass


def _feedback_frames(payload: dict[str, object], guarded: bool) -> tuple[evaluation.MatchedCaseExecution, ...]:
    """Attach a trap to each candidate in rejected regression cases."""
    batch = _batch(payload)
    if not guarded:
        return batch
    return tuple(
        replace(pair, candidate=replace(pair.candidate, provider=_TrapProvider(), judge=_TrapJudge())) for pair in batch
    )


def _feedback_api(recovery: dict[str, object], mixed: dict[str, object]) -> None:
    """Reject changed controls before host access, then close a corrected public API run."""
    for payload, guarded, expected in (
        (mixed, True, "blocked"),
        (changed_baseline_calibration(recovery), True, "blocked"),
        (recovery, False, "closed"),
    ):
        receipt = _execute_feedback(payload, guarded)
        assert receipt.status == expected
        if expected == "blocked":
            assert receipt.blocker is not None
            assert receipt.blocker.code == "invalid_matched_feedback" and receipt.rerun is None
        SchemaRegistry().validate("matched-regression.v1", receipt.model_dump(mode="json"))


def _execute_feedback(payload: dict[str, object], guarded: bool) -> models.MatchedRegressionReceipt:
    """Run the actual installed public regression API on supplied frames."""
    return asyncio.run(
        evaluation.execute_matched_regression(
            payload["initial"],
            tuple(_fixture_list(payload["assignments"])),
            payload["plan"],
            _fixture_calibrations(payload["calibrations"]),
            _feedback_frames(payload, guarded),
        )
    )


def check(root: Path) -> None:
    """Use installed public API and CLI with supplied-offline fixtures."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    assert "pytest" not in sys.modules
    local, numeric, cloud = (_read_input(root, name) for name in ("local", "calibration", "cloud"))
    check_profiles(root)
    _ingress(local)
    _api(local)
    _encoding_boundary(local)
    cloud_blocker_text(root)
    _run_cli_modes(root, (local, numeric, cloud))
    assert not any("agent_skills" in name or "skills_foundry" in name for name in sys.modules)
    print(PASS_MESSAGE)


def _read_input(root: Path, name: str) -> dict[str, object]:
    """Read one fixture written during preparation."""
    return json.loads((root / f"{name}.json").read_text())


def _run_cli_modes(root: Path, payloads: tuple[dict[str, object], ...]) -> None:
    """Exercise both installed generator protocols with the same supplied fixtures."""
    for mode in ("complete", "stream"):
        local, numeric, cloud = (provider_mode(payload, mode) for payload in payloads)
        check_cli_workflow(root, local, numeric, cloud, _feedback_api)


if __name__ == "__main__":
    mode, directory = sys.argv[1:]
    if mode == "--prepare":
        prepare(Path(directory).resolve())
    elif mode == "--check":
        check(Path(directory).resolve())
    else:
        raise ValueError("select --prepare or --check")
