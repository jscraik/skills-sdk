"""Parse caller-supplied offline matched inputs and construct fresh fixture adapters."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard, cast

if TYPE_CHECKING:
    from skills_sdk.evaluation.matched_admission import (
        MatchedCaseExecution,
        MatchedProviderAdapter,
        MatchedTrialAdapters,
        MatchedVariantExecution,
    )
    from skills_sdk.evaluation.matched_calibration import DimensionalJudgeAdapter
    from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext
    from skills_sdk.evaluation.selected_case import SelectedCaseDefinition
    from skills_sdk.models.matched_comparison import MatchedVariantJudgment
    from skills_sdk.models.provider import ProviderIdentityV2
    from skills_sdk.models.provider_call import TextProviderAdapterDescriptor
    from skills_sdk.models.provider_execution import ProviderExecutionRequest
    from skills_sdk.models.scorer_quality import ScorerJudgeParameters
    from skills_sdk.providers import JsonValue, ProviderAdapterComplete
    from skills_sdk.providers.types import ProviderAdapterStreamItem


@dataclass(frozen=True, slots=True)
class _FixtureJudge:
    identity: ProviderIdentityV2
    parameters: ScorerJudgeParameters
    judgment: MatchedVariantJudgment

    async def judge(self, inputs: object) -> MatchedVariantJudgment:
        """Return explicit fixture evidence, not external model authenticity."""
        del inputs
        return self.judgment

    async def cleanup(self) -> None:
        """The fixture owns no external resources."""


@dataclass(frozen=True, slots=True)
class _FixtureProvider:
    """Expose supplied text through the descriptor-selected offline protocol."""

    descriptor: TextProviderAdapterDescriptor
    parameters: ScorerJudgeParameters
    text: str
    evidence_refs: tuple[str, ...]

    async def complete(self, request: ProviderExecutionRequest, input_payload: JsonValue) -> ProviderAdapterComplete:
        """Return supplied output without invoking an external model."""
        from skills_sdk.providers import ProviderAdapterComplete

        del request, input_payload
        return ProviderAdapterComplete(text=self.text, evidence_refs=self.evidence_refs)

    async def stream(
        self, request: ProviderExecutionRequest, input_payload: JsonValue
    ) -> AsyncIterator[ProviderAdapterStreamItem]:
        """Yield bounded Unicode chunks and terminal evidence on demand."""
        del request, input_payload
        return _fixture_events(self.text, self.evidence_refs)

    async def cleanup(self) -> None:
        """The fixture owns no external resources."""


async def _fixture_events(text: str, evidence_refs: tuple[str, ...]) -> AsyncIterator[ProviderAdapterStreamItem]:
    from skills_sdk.providers import DEFAULT_PROVIDER_CALL_LIMITS, ProviderAdapterChunk, ProviderAdapterTerminal

    # UTF-8 uses at most four bytes per character.
    characters = DEFAULT_PROVIDER_CALL_LIMITS.chunk_bytes // 4
    for offset in range(0, len(text), characters):
        yield ProviderAdapterChunk(text=text[offset : offset + characters])
    yield ProviderAdapterTerminal(evidence_refs=evidence_refs)


def _object(raw: object, fields: set[str]) -> dict[str, object]:
    if not isinstance(raw, dict) or set(raw) != fields:
        raise ValueError("offline matched input requires exact members")
    return raw


_PLUGIN_FIELDS = {
    "root",
    "validation",
    "driver_skill_path",
    "selected_skill_paths",
    "reference_paths",
    "policy",
    "safety_evidence",
}
_VARIANT_FIELDS = {
    "package_root",
    "source_revision",
    "case_id",
    "request",
    "input_payload",
    "safety_evidence",
    "provider",
    "judge",
}


def _plugin_context(raw: object) -> PluginExecutionContext:
    """Parse explicit host capabilities separately from portable matched receipts."""
    data = _object(raw, _PLUGIN_FIELDS)
    if not _plugin_source_is_valid(data):
        raise ValueError("offline plugin source selection is invalid")
    selected = _selected_documents(data["selected_skill_paths"], 9)
    references = _selected_documents(data["reference_paths"], 64)
    return _capture_plugin_context(data, selected, references)


def _plugin_source_is_valid(data: dict[str, object]) -> bool:
    return all(type(data[key]) is str and data[key] for key in ("root", "driver_skill_path"))


def _selected_documents(raw: object, limit: int) -> tuple[str, ...]:
    if type(raw) is not list or len(raw) > limit or not _text_paths(raw):
        raise ValueError("offline plugin document selection is invalid")
    return tuple(raw)


def _text_paths(items: object) -> TypeGuard[list[str]]:
    return type(items) is list and all(type(item) is str for item in items)


def _capture_plugin_context(
    data: dict[str, object], selected: tuple[str, ...], references: tuple[str, ...]
) -> PluginExecutionContext:
    from skills_sdk.evaluation import PluginExecutionContext
    from skills_sdk.models import PluginPackageValidation, PluginPreExecutionSafetyEvidence, PluginValidationPolicy

    return PluginExecutionContext(
        root=Path(cast(str, data["root"])),
        validation=PluginPackageValidation.model_validate(data["validation"]),
        driver_skill_path=cast(str, data["driver_skill_path"]),
        selected_skill_paths=selected,
        reference_paths=references,
        policy=PluginValidationPolicy.model_validate(data["policy"]),
        safety_evidence=PluginPreExecutionSafetyEvidence.model_validate(data["safety_evidence"]),
    )


def _variant(raw: object, *, matched: bool = False) -> MatchedVariantExecution:
    fields = _VARIANT_FIELDS | {"plugin_context"} if matched else _VARIANT_FIELDS
    item = _object(raw, fields)
    definition = _load_case_definition(item)
    fixtures = _fixture_bindings(item, matched)
    return _variant_execution(item, definition, fixtures, matched=matched)


def _load_case_definition(item: dict[str, object]) -> SelectedCaseDefinition:
    from skills_sdk.evaluation import load_selected_case

    path, revision, case_id = item["package_root"], item["source_revision"], item["case_id"]
    if not _valid_source_coordinates(path, revision, case_id):
        raise ValueError("offline matched source selection is invalid")
    return load_selected_case(
        Path(cast(str, path)), source_revision=cast(str, revision), case_id=cast(str, case_id), mode="release"
    )


def _valid_source_coordinates(*values: object) -> bool:
    return all(isinstance(value, str) and value for value in values)


@dataclass(frozen=True, slots=True)
class _FixtureBindings:
    provider: dict[str, object]
    judge: dict[str, object]
    provider_parameters: ScorerJudgeParameters
    judge_parameters: ScorerJudgeParameters

    def fresh_adapters(self) -> MatchedTrialAdapters:
        from skills_sdk.evaluation.matched_admission import MatchedTrialAdapters

        provider = cast("MatchedProviderAdapter", self._provider_adapter())
        judge = cast("DimensionalJudgeAdapter", self._judge_adapter())
        return MatchedTrialAdapters(provider, judge)

    def _provider_adapter(self) -> _FixtureProvider:
        from skills_sdk.models.provider_call import TextProviderAdapterDescriptor

        return _FixtureProvider(
            TextProviderAdapterDescriptor.model_validate(self.provider["descriptor"]),
            self.provider_parameters,
            cast(str, self.provider["output_text"]),
            tuple(cast(list[str], self.provider["evidence_refs"])),
        )

    def _judge_adapter(self) -> _FixtureJudge:
        from skills_sdk.models.matched_comparison import MatchedVariantJudgment
        from skills_sdk.models.provider import ProviderIdentityV2

        return _FixtureJudge(
            ProviderIdentityV2.model_validate(self.judge["identity"]),
            self.judge_parameters,
            MatchedVariantJudgment.model_validate(self.judge["judgment"]),
        )

    def later_trials(self, matched: bool) -> tuple[MatchedTrialAdapters, ...]:
        if not matched:
            return ()
        return tuple(self.fresh_adapters() for _ in range(self.provider_parameters.trial_count - 1))


def _fixture_bindings(item: dict[str, object], matched: bool) -> _FixtureBindings:
    from skills_sdk.models.scorer_quality import ScorerJudgeParameters

    provider = _object(item["provider"], {"descriptor", "parameters", "output_text", "evidence_refs"})
    judge = _object(item["judge"], {"identity", "parameters", "judgment"})
    if not isinstance(provider["output_text"], str) or not isinstance(provider["evidence_refs"], list):
        raise ValueError("offline provider fixture is invalid")
    provider_parameters = ScorerJudgeParameters.model_validate(provider["parameters"])
    judge_parameters = ScorerJudgeParameters.model_validate(judge["parameters"])
    if matched and provider_parameters.trial_count * 20 > 128:
        raise ValueError("offline matched trial allocation exceeds the lane callback bound")
    return _FixtureBindings(provider, judge, provider_parameters, judge_parameters)


def _variant_execution(
    item: dict[str, object], definition: SelectedCaseDefinition, fixtures: _FixtureBindings, *, matched: bool
) -> MatchedVariantExecution:
    from skills_sdk.evaluation.matched_admission import MatchedVariantExecution
    from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
    from skills_sdk.models.provider_execution import ProviderExecutionRequest

    first = fixtures.fresh_adapters()
    request = ProviderExecutionRequest.model_validate(item["request"])
    inputs = SelectedCaseExecutionInput(cast("JsonValue", item["input_payload"]), item["safety_evidence"])
    context = _plugin_context(item["plugin_context"]) if matched else None
    return MatchedVariantExecution(
        definition, request, inputs, first.provider, first.judge, context, fixtures.later_trials(matched)
    )


def _batch(raw: object) -> tuple[MatchedCaseExecution, ...]:
    from skills_sdk.evaluation.matched_admission import MatchedCaseExecution

    if not isinstance(raw, list) or len(raw) != 10:
        raise ValueError("offline matched execution requires exactly ten pairs")
    pairs = tuple(_object(item, {"baseline", "candidate"}) for item in raw)
    return tuple(
        MatchedCaseExecution(_variant(pair["baseline"], matched=True), _variant(pair["candidate"], matched=True))
        for pair in pairs
    )
