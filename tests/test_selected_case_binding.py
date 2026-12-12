"""Loaded-case integrity and judge schema parity regressions."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Never

import pytest
import yaml
from jsonschema import Draft202012Validator
from test_selected_case_evaluation import REVISION, _adapter, _case, _evidence, _prepared_request, _safety_for, _skill

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import SelectedCaseDefinition
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.evaluation.selected_case import _canonical_input_payload, execute_selected_case, load_selected_case
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers import JsonValue, TextProviderAdapter
from tests.installed_observed_calibration_smoke import _invoke_untyped_fixture


@dataclass(frozen=True)
class _BindingFixture:
    definition: SelectedCaseDefinition
    prompt: dict[str, str]
    request: ProviderExecutionRequest

    def evidence(self, output: str) -> SelectedCaseJudgeEvidence:
        return _evidence(self.definition, self.request, output)

    def execute(
        self,
        adapter: TextProviderAdapter | None = None,
        evidence: object = None,
        *,
        payload: object = None,
        request: ProviderExecutionRequest | None = None,
    ) -> EvaluationReceiptV2:
        submitted = self.request if request is None else request
        input_payload = dict(self.prompt) if payload is None else payload
        inputs = _invoke_untyped_fixture(
            SelectedCaseExecutionInput, input_payload, _safety_for(self.definition, submitted)
        )
        return asyncio.run(execute_selected_case(self.definition, submitted, inputs, adapter, evidence))


def _binding_fixture(root: Path) -> _BindingFixture:
    return _prepared_binding(_skill(root / "simplify"))


def _prepared_binding(package: Path) -> _BindingFixture:
    definition = load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")
    prompt = {"prompt": definition.scenario_set.cases[0].prompt}
    return _BindingFixture(definition, prompt, _prepared_request(definition, prompt))


def _weakened_definition(definition: SelectedCaseDefinition) -> SelectedCaseDefinition:
    semantic = definition.semantic_assertions[1:]
    expected_signals = (
        *(item[0] for item in semantic),
        *(item[0] for item in definition.deterministic_assertions),
    )
    case = definition.scenario_set.cases[0].model_copy(update={"expected_signals": expected_signals})
    scenario_set = definition.scenario_set.model_copy(update={"cases": (case,)})
    return replace(definition, scenario_set=scenario_set, semantic_assertions=semantic)


def _assert_definition_rejected(case: _BindingFixture, forged: SelectedCaseDefinition) -> None:
    inputs = SelectedCaseExecutionInput(dict(case.prompt), _safety_for(case.definition, case.request))
    with pytest.raises(ContractError, match="invalid_selected_case_definition"):
        asyncio.run(execute_selected_case(forged, case.request, inputs, None, None))


def _assert_blocker(receipt: EvaluationReceiptV2, code: str) -> None:
    assert receipt.status == "blocked"
    blocker = receipt.case_results[0].blocker
    assert blocker is not None and blocker.code == code


class _DeceptiveText(str):
    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = str.__hash__


class _DeceptiveOutput(str):
    def casefold(self) -> str:
        return "reviewed needle"


class _TrackedAdapter:
    def __init__(self, request: ProviderExecutionRequest) -> None:
        self.descriptor = _adapter(request, "reviewed").descriptor
        self.called = False

    async def complete(self, request: object, input_payload: object) -> Never:
        self.called = True
        raise AssertionError("provider must not be called for missing judge result")

    async def cleanup(self) -> None:
        return None


class _TrackedList(list[str]):
    traversed = False

    def __iter__(self) -> Iterator[str]:
        self.traversed = True
        return super().__iter__()


class _ExpandingMapping(dict[str, object]):
    def items(self) -> Never:
        raise AssertionError("overridden items must not be called")


@pytest.mark.parametrize("field", ["output_sha256", "assertion_contract_sha256", "judge_result_sha256"])
def test_judge_top_level_newline_digest_fields_match_schema(tmp_path: Path, field: str) -> None:
    payload = _binding_fixture(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload[field] += "\n"

    with pytest.raises(ValueError, match="normalized"):
        SelectedCaseJudgeEvidence.model_validate(payload)
    schema = SchemaRegistry().load("selected-case-judge-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


@pytest.mark.parametrize("identity", ["provider", "judge"])
@pytest.mark.parametrize(
    "field", ["provider_id", "model_id", "version_or_digest", "adapter_id", "adapter_version_or_digest"]
)
def test_judge_provider_newline_fields_match_schema(tmp_path: Path, identity: str, field: str) -> None:
    payload = _binding_fixture(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload[identity][field] += "\n"

    with pytest.raises(ValueError):
        SelectedCaseJudgeEvidence.model_validate(payload)
    schema = SchemaRegistry().load("selected-case-judge-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


def test_mutually_consistent_weakened_definition_cannot_replace_loaded_case(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    forged = _weakened_definition(case.definition)

    _assert_definition_rejected(case, forged)


def test_loader_rejects_private_composed_scenario_set_id(tmp_path: Path) -> None:
    package = _skill(tmp_path / "client")
    skill_file = package / "SKILL.md"
    skill_file.write_text(skill_file.read_text(encoding="utf-8").replace("simplify", "client"), encoding="utf-8")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["skill_name"] = "client"
    payload["cases"] = [_case("secret", ["release"])]
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    with pytest.raises(ContractError, match="invalid_selected_case"):
        load_selected_case(package, source_revision=REVISION, case_id="secret", mode="release")


def test_nested_string_subclass_cannot_spoof_selected_prompt(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    request = case.request.model_copy(update={"input_sha256": canonical_json_sha256({"prompt": "different"})})
    receipt = case.execute(payload={"prompt": _DeceptiveText("different")}, request=request)

    _assert_blocker(receipt, "selected_case_request_mismatch")


@pytest.mark.parametrize("prompt_size,accepted", [(100_000, True), (270_000, False)])
def test_selected_case_prompt_obeys_provider_input_limit(tmp_path: Path, prompt_size: int, accepted: bool) -> None:
    package = _skill(tmp_path / "simplify")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["prompt"] = "x" * prompt_size
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    if accepted:
        assert load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")
    else:
        with pytest.raises(ContractError, match="invalid_selected_case"):
            load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")


def test_adapter_string_subclass_cannot_spoof_deterministic_signal(tmp_path: Path) -> None:
    package = _skill(tmp_path / "simplify")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["acceptance"].append({"type": "contains", "value": "needle"})
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    case = _prepared_binding(package)
    output = _DeceptiveOutput("reviewed")

    receipt = case.execute(_adapter(case.request, output), case.evidence(output))

    assert receipt.status == "fail"


def test_loaded_definition_rechecks_package_source_at_execution(tmp_path: Path) -> None:
    package = _skill(tmp_path / "simplify")
    case = _prepared_binding(package)
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["acceptance"] = payload["cases"][0]["acceptance"][1:]
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    with pytest.raises(ContractError, match="invalid_selected_case_definition"):
        case.execute()


class _DeceptiveMode(str):
    def __eq__(self, other: object) -> bool:
        return other == "release" or str.__eq__(self, other)

    __hash__ = str.__hash__


def test_mode_string_subclass_cannot_select_release_only_case_as_smoke(tmp_path: Path) -> None:
    package = _skill(tmp_path / "simplify")
    with pytest.raises(ContractError, match="selected_case_mode_mismatch"):
        _invoke_untyped_fixture(
            load_selected_case,
            package,
            source_revision=REVISION,
            case_id="edge-empty-diff",
            mode=_DeceptiveMode("smoke"),
        )

    selected = load_selected_case(package, source_revision=REVISION, case_id="edge-empty-diff", mode="release")
    assert selected._mode == "release"


def test_case_id_string_subclass_is_frozen_before_selection(tmp_path: Path) -> None:
    class DeceptiveCaseId(str):
        def __eq__(self, other: object) -> bool:
            return True

        __hash__ = str.__hash__

    package = _skill(tmp_path / "simplify")
    selected = load_selected_case(
        package, source_revision=REVISION, case_id=DeceptiveCaseId("happy-diff"), mode="release"
    )
    assert selected.scenario_set.cases[0].case_id == "happy-diff"
    assert type(selected.scenario_set.cases[0].case_id) is str


def test_raw_judge_mapping_is_validated_at_execution(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    output = "reviewed"
    artifact = case.evidence(output).model_dump(mode="json")

    receipt = case.execute(_adapter(case.request, output), artifact)

    assert receipt.status == "pass"


@pytest.mark.parametrize("invalid", [123, {"schema_version": "selected-case-judge-evidence/v1"}])
def test_malformed_judge_artifacts_return_typed_blocker(tmp_path: Path, invalid: object) -> None:
    case = _binding_fixture(tmp_path)
    receipt = case.execute(_adapter(case.request, "reviewed"), invalid)

    _assert_blocker(receipt, "invalid_judge_evidence")


def test_judge_result_path_is_not_invented_for_host_evidence(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    evidence = case.evidence("reviewed").model_copy(update={"evidence_refs": ("evidence/assertion-review.json",)})
    adapter = _TrackedAdapter(case.request)
    receipt = case.execute(adapter, evidence)

    _assert_blocker(receipt, "judge_result_ref_required")
    assert adapter.called is False
    assert all(not ref.startswith("judge-results/") for ref in receipt.case_results[0].evidence_refs)


@pytest.mark.parametrize("payload_size,too_large", [(100_000, False), (1_000_000, True)])
def test_selected_case_bounds_host_input_before_canonicalization(
    tmp_path: Path, payload_size: int, too_large: bool
) -> None:
    case = _binding_fixture(tmp_path)
    payload = {"prompt": "x" * payload_size}
    if too_large:
        with pytest.raises(ContractError, match="provider_input_too_large"):
            case.execute(payload=payload)
    else:
        receipt = case.execute(payload=payload)
        _assert_blocker(receipt, "selected_case_request_mismatch")


def test_malformed_input_does_not_traverse_large_sibling(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    large = _TrackedList(["x"] * 300_000)
    malformed = {"z": large, "a": object()}

    with pytest.raises(ContractError, match="invalid_provider_input"):
        case.execute(payload=malformed)
    assert large.traversed is False


def test_deeply_nested_host_input_returns_typed_depth_error(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    nested: list[object] = []
    cursor = nested
    for _ in range(1_100):
        child: list[object] = []
        cursor.append(child)
        cursor = child

    with pytest.raises(ContractError, match="provider_input_depth_exceeded"):
        case.execute(payload=nested)


def test_mapping_subclass_cannot_expand_input_during_normalization(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    payload = _ExpandingMapping(case.prompt)
    receipt = case.execute(payload=payload)

    _assert_blocker(receipt, "provider_adapter_required")


def test_oversized_provider_output_returns_blocked_receipt(tmp_path: Path) -> None:
    case = _binding_fixture(tmp_path)
    output = "x" * 1_100_000
    receipt = case.execute(_adapter(case.request, output), case.evidence(output))

    _assert_blocker(receipt, "provider_output_too_large")


@pytest.mark.parametrize("nested", [False, True])
def test_canonical_input_rejects_duplicate_string_keys(nested: bool) -> None:
    class DistinctKey(str):
        def __eq__(self, other: object) -> bool:
            return self is other

        __hash__ = str.__hash__

    payload: dict[str, JsonValue] = {DistinctKey("prompt"): "first", DistinctKey("prompt"): "second"}
    assert len(payload) == 2
    with pytest.raises(ContractError, match="invalid_provider_input"):
        _canonical_input_payload({"nested": [payload]} if nested else payload)


def test_canonical_input_preserves_unique_string_keys_and_values() -> None:
    class HostString(str):
        def __str__(self) -> str:
            return "overridden"

    payload: dict[str, JsonValue] = {HostString("z"): [HostString("value"), 1, True, None], HostString("a"): {"b": 2.5}}
    normalized = _canonical_input_payload(payload)
    assert normalized == {"a": {"b": 2.5}, "z": ["value", 1, True, None]}
    assert isinstance(normalized, dict)
    assert list(normalized) == ["a", "z"]
