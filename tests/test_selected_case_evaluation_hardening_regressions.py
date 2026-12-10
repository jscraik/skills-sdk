"""Regression coverage for selected-case evidence boundary hardening."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Never

import pytest
import yaml
from jsonschema import Draft202012Validator
from test_selected_case_evaluation import REVISION, _adapter, _evidence, _prepared_request, _safety_for, _skill

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import SelectedCaseDefinition
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.evaluation.selected_case import execute_selected_case, load_selected_case
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers import ProviderAdapterFailure, TextProviderAdapter


@dataclass(frozen=True)
class _PreparedCase:
    definition: SelectedCaseDefinition
    payload: dict[str, str]
    request: ProviderExecutionRequest

    def evidence(self, output: str) -> SelectedCaseJudgeEvidence:
        return _evidence(self.definition, self.request, output)

    def execute(
        self,
        adapter: TextProviderAdapter | None = None,
        evidence: SelectedCaseJudgeEvidence | None = None,
        *,
        definition: SelectedCaseDefinition | None = None,
        request: ProviderExecutionRequest | None = None,
    ) -> EvaluationReceiptV2:
        inputs = SelectedCaseExecutionInput(dict(self.payload), _safety_for(self.definition, self.request))
        selected = self.definition if definition is None else definition
        submitted = self.request if request is None else request
        return asyncio.run(execute_selected_case(selected, submitted, inputs, adapter, evidence))


def _case(root: Path, *, payload: dict[str, str] | None = None) -> _PreparedCase:
    return _prepare_case(_skill(root / "simplify"), payload=payload)


def _prepare_case(package: Path, *, payload: dict[str, str] | None = None) -> _PreparedCase:
    definition = load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")
    if payload is None:
        payload = {"prompt": definition.scenario_set.cases[0].prompt}
    return _PreparedCase(definition, payload, _prepared_request(definition, payload))


def _replace_first_case(definition: SelectedCaseDefinition, **updates: object) -> SelectedCaseDefinition:
    first = definition.scenario_set.cases[0].model_copy(update=updates)
    scenario_set = definition.scenario_set.model_copy(update={"cases": (first,)})
    return replace(definition, scenario_set=scenario_set)


def _replace_semantic_with_deterministic(
    definition: SelectedCaseDefinition, assertion_type: str, operand: str
) -> SelectedCaseDefinition:
    assertion_id = definition.semantic_assertions[-1][0]
    return replace(
        definition,
        semantic_assertions=definition.semantic_assertions[:-1],
        deterministic_assertions=((assertion_id, assertion_type, operand),),
    )


def _assert_definition_rejected(
    case: _PreparedCase,
    definition: SelectedCaseDefinition,
    adapter: TextProviderAdapter | None = None,
    evidence: SelectedCaseJudgeEvidence | None = None,
) -> None:
    with pytest.raises(ContractError, match="invalid_selected_case_definition"):
        case.execute(adapter, evidence, definition=definition)


def _assert_private_judge_payload_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="credential-shaped"):
        SelectedCaseJudgeEvidence.model_validate(payload)
    schema = SchemaRegistry().load("selected-case-judge-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


class _DeceptiveInput(dict[str, str]):
    def __eq__(self, other: object) -> bool:
        return True


class _SpoofedCandidate(Mapping[str, object]):
    def __init__(self, actual: dict[str, object]) -> None:
        self.actual = actual
        object.__setattr__(self, "get", self._spoofed_get)

    def __iter__(self) -> Iterator[str]:
        return iter(self.actual)

    def __len__(self) -> int:
        return len(self.actual)

    def __getitem__(self, key: str) -> object:
        return self.actual[key]

    def _spoofed_get(self, key: str, default: object = None, /) -> object:
        return "simplify" if key == "package_id" else self.actual.get(key, default)


class _PrivateRefFailingAdapter:
    def __init__(self, request: ProviderExecutionRequest) -> None:
        self.descriptor = _adapter(request, "reviewed").descriptor

    async def complete(self, request: object, input_payload: object) -> Never:
        """Raise a provider failure containing a private evidence reference."""
        raise ProviderAdapterFailure(
            code="rate_limited", category="provider", retryable=True, evidence_refs=("evidence/client_secret.json",)
        )

    async def cleanup(self) -> None:
        """Complete the adapter protocol's no-op cleanup."""
        return None


def test_forged_selected_case_definition_is_rejected_before_receipt(tmp_path: Path) -> None:
    """Reject a forged selected-case definition before producing a receipt."""
    case = _case(tmp_path)
    forged = _replace_first_case(case.definition, forbidden_commands=("bearer=opaque-secret",))

    _assert_definition_rejected(case, forged)


def test_selected_case_blocks_unsupported_output_contract(tmp_path: Path) -> None:
    """Block output contracts the selected-case route cannot prove."""
    package = _skill(tmp_path / "simplify")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["output_contract"] = {"required_fields": ["summary"]}
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    with pytest.raises(ContractError, match="unsupported_output_contract"):
        load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")


def test_forged_deterministic_assertion_type_is_rejected(tmp_path: Path) -> None:
    """Reject a forged deterministic assertion type at execution."""
    case = _case(tmp_path)
    forged = _replace_semantic_with_deterministic(case.definition, "bogus", "absent")

    _assert_definition_rejected(case, forged)


@pytest.mark.parametrize("operand", ["", "  "])
def test_forged_empty_deterministic_operand_is_rejected(tmp_path: Path, operand: str) -> None:
    """Reject operands that would trivially satisfy a contains assertion."""
    case = _case(tmp_path)
    forged = _replace_semantic_with_deterministic(case.definition, "contains", operand)

    _assert_definition_rejected(case, forged)


@pytest.mark.parametrize("terms", [("",), (" ",), ()])
def test_forged_empty_semantic_terms_are_rejected(tmp_path: Path, terms: tuple[str, ...]) -> None:
    """Recheck semantic operand shape before accepting judge evidence."""
    case = _case(tmp_path)
    semantic = case.definition.semantic_assertions[0]
    forged = replace(
        case.definition,
        semantic_assertions=((semantic[0], semantic[1], terms, ()), *case.definition.semantic_assertions[1:]),
    )

    _assert_definition_rejected(case, forged)


def test_private_case_id_is_rejected_by_loader(tmp_path: Path) -> None:
    """Keep case identity screening aligned with public judge evidence."""
    package = _skill(tmp_path / "simplify")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["id"] = "client-secret"
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    with pytest.raises(ContractError, match="invalid_selected_case"):
        load_selected_case(package, source_revision=REVISION, case_id="client-secret", mode="release")


def test_private_requirement_id_is_rejected_by_loader(tmp_path: Path) -> None:
    """Keep requirement identity screening aligned with judge evidence."""
    package = _skill(tmp_path / "simplify")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    acceptance = payload["cases"][0]["acceptance"]
    requirement = next(item for item in acceptance if item["type"] == "semantic_requirements")
    requirement["requirements"][0]["id"] = "client-secret"
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    with pytest.raises(ContractError, match="invalid_acceptance_assertion"):
        load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")


def test_private_forbidden_command_is_rejected_by_loader(tmp_path: Path) -> None:
    """Reject projected forbidden commands that execution would not publish."""
    package = _skill(tmp_path / "simplify")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["deterministic_checks"]["forbidden_commands"] = ["client-secret"]
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    with pytest.raises(ContractError, match="invalid_selected_case"):
        load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")


def test_request_mismatch_has_no_package_evidence_ref(tmp_path: Path) -> None:
    """A host request mismatch must not blame the package eval source."""
    case = _case(tmp_path, payload={"prompt": "different"})
    receipt = case.execute()

    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "selected_case_request_mismatch"
    assert receipt.case_results[0].blocker.evidence_refs == ()


def test_deceptive_dict_equality_cannot_bind_different_provider_input(tmp_path: Path) -> None:
    """Canonicalize the payload before comparing it with the selected prompt."""
    payload = _DeceptiveInput(prompt="different", system="override")
    case = _case(tmp_path, payload=payload)
    receipt = case.execute()

    assert receipt.status == "blocked"
    assert receipt.case_results[0].blocker is not None
    assert receipt.case_results[0].blocker.code == "selected_case_request_mismatch"


@pytest.mark.parametrize(
    "field", ["provider_id", "model_id", "version_or_digest", "adapter_id", "adapter_version_or_digest"]
)
def test_selected_case_rejects_private_nested_provider_identity(tmp_path: Path, field: str) -> None:
    """Screen ordinary schema-valid provider identities at the selected-case boundary."""
    case = _case(tmp_path)
    provider = case.request.provider.model_copy(update={field: "client-secret"})
    forged = case.request.model_copy(update={"provider": provider})
    with pytest.raises(ContractError, match="invalid_provider_request"):
        case.execute(request=forged)

    payload = case.evidence("reviewed").model_dump(mode="json")
    payload["judge"][field] = "client-secret"
    _assert_private_judge_payload_rejected(payload)


def test_judge_provider_model_id_machine_path_matches_schema(tmp_path: Path) -> None:
    """Keep judge model and schema aligned on machine-path-shaped identities."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload["judge"]["model_id"] = "org/home/user"

    _assert_private_judge_payload_rejected(payload)


def test_judge_candidate_mapping_cannot_spoof_public_id(tmp_path: Path) -> None:
    """Screen the validated candidate, not an untrusted mapping's get method."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    actual = {**payload["candidate"], "package_id": "ghp_secret"}
    payload["candidate"] = _SpoofedCandidate(actual)

    with pytest.raises(ValueError, match="credential-shaped"):
        SelectedCaseJudgeEvidence.model_validate(payload)


@pytest.mark.parametrize("container", [set, iter])
def test_judge_assertion_id_iterables_cannot_publish_private_values(
    tmp_path: Path, container: Callable[[list[str]], object]
) -> None:
    """Recheck every assertion ID after Pydantic normalizes iterable inputs."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload["satisfied_assertion_ids"] = container(["ghp_secret"])

    with pytest.raises(ValueError, match="normalized public strings"):
        SelectedCaseJudgeEvidence.model_validate(payload)


@pytest.mark.parametrize("field", ["source_revision", "content_sha256"])
def test_judge_candidate_newline_digest_fields_match_schema(tmp_path: Path, field: str) -> None:
    """Reject final-newline candidate bindings in both model and schema."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload["candidate"][field] += "\n"

    with pytest.raises(ValueError, match="normalized"):
        SelectedCaseJudgeEvidence.model_validate(payload)
    schema = SchemaRegistry().load("selected-case-judge-evidence.v1")
    assert list(Draft202012Validator(schema).iter_errors(payload))


def test_forged_scorer_threshold_cannot_turn_failed_case_into_pass(tmp_path: Path) -> None:
    """Prevent a forged scorer threshold from turning failure into success."""
    case = _case(tmp_path)
    output = "reviewed"
    evidence = case.evidence(output).model_copy(update={"satisfied_assertion_ids": ()})
    adapter = _adapter(case.request, output)
    assert case.execute(adapter, evidence).status == "fail"

    scorer = case.definition.scorer.model_copy(update={"pass_threshold": 0.0})
    forged = replace(case.definition, scorer=scorer)
    _assert_definition_rejected(case, forged, adapter, evidence)


def test_private_failure_evidence_ref_returns_redacted_blocker(tmp_path: Path) -> None:
    """Redact private evidence references from provider failure blockers."""
    case = _case(tmp_path)
    adapter = _PrivateRefFailingAdapter(case.request)
    receipt = case.execute(adapter, case.evidence("reviewed"))

    assert receipt.status == "blocked"
    blocker = receipt.case_results[0].blocker
    assert blocker is not None
    assert blocker.code == "private_provider_evidence_ref"
    assert blocker.evidence_refs == ()
    assert "client_secret" not in receipt.model_dump_json()


@pytest.mark.parametrize("field", ["scenario_set_id", "case_id"])
def test_forged_definition_identity_is_rejected_before_receipt(tmp_path: Path, field: str) -> None:
    case = _case(tmp_path)
    if field == "scenario_set_id":
        scenario_set = case.definition.scenario_set.model_copy(update={field: "ghp_secret"})
        forged = replace(case.definition, scenario_set=scenario_set)
    else:
        forged = _replace_first_case(case.definition, case_id="ghp_secret")

    _assert_definition_rejected(case, forged)


@pytest.mark.parametrize("field", ["provider", "judge"])
def test_forged_nested_provider_identity_is_rejected(tmp_path: Path, field: str) -> None:
    evidence = _case(tmp_path).evidence("reviewed")
    forged_provider = evidence.provider.model_copy(update={"adapter_id": "ghp_secret"})
    payload = evidence.model_dump(mode="json")
    payload[field] = forged_provider

    with pytest.raises(ValueError, match="credential-shaped"):
        SelectedCaseJudgeEvidence.model_validate(payload)


def test_loader_rejects_candidate_incompatible_with_judge_contract(tmp_path: Path) -> None:
    package = _skill(tmp_path / "client-secret")
    skill_file = package / "SKILL.md"
    skill_file.write_text(skill_file.read_text(encoding="utf-8").replace("simplify", "client-secret"), encoding="utf-8")
    evals = package / "references" / "evals.yaml"
    evals.write_text(evals.read_text(encoding="utf-8").replace("simplify", "client-secret"), encoding="utf-8")

    with pytest.raises(ContractError, match="candidate package id must not contain private values"):
        load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")


def test_private_deterministic_operand_remains_usable_but_unpublished(tmp_path: Path) -> None:
    package = _skill(tmp_path / "simplify")
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["acceptance"].append({"type": "must_not", "value": "password="})
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    case = _prepare_case(package)
    output = "reviewed"
    receipt = case.execute(_adapter(case.request, output), case.evidence(output))

    assert receipt.status == "pass"
    assert "password=" not in receipt.model_dump_json()


def test_forged_duplicate_projected_signal_ids_are_rejected(tmp_path: Path) -> None:
    case = _case(tmp_path)
    duplicate = case.definition.semantic_assertions[0]
    selected = case.definition.scenario_set.cases[0]
    forged_case = _replace_first_case(case.definition, expected_signals=(*selected.expected_signals, duplicate[0]))
    forged = replace(forged_case, semantic_assertions=(*case.definition.semantic_assertions, duplicate))

    _assert_definition_rejected(case, forged)
