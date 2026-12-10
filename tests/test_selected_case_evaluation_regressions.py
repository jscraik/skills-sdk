"""Selected-case execution, evidence binding, and CLI regressions."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from test_selected_case_evaluation import _adapter, _evidence, _FailingAdapter, _prepared_request, _safety_for, _skill

from skills_sdk.cli.main import main
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import (
    SelectedCaseDefinition,
    execute_selected_case,
    load_selected_case,
)
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers import TextProviderAdapter

REVISION = "1" * 40


@dataclass(frozen=True)
class _Case:
    definition: SelectedCaseDefinition
    payload: dict[str, str]
    request: ProviderExecutionRequest

    def evidence(self, output: str) -> SelectedCaseJudgeEvidence:
        return _evidence(self.definition, self.request, output)

    def evaluate(self, output: str, evidence: SelectedCaseJudgeEvidence | None = None) -> EvaluationReceiptV2:
        proof = self.evidence(output) if evidence is None else evidence
        return self.execute(_adapter(self.request, output), proof)

    def execute(
        self,
        provider: TextProviderAdapter | None,
        evidence: SelectedCaseJudgeEvidence | None,
        *,
        request: ProviderExecutionRequest | None = None,
    ) -> EvaluationReceiptV2:
        request = self.request if request is None else request
        inputs = SelectedCaseExecutionInput(dict(self.payload), _safety_for(self.definition, request))
        return asyncio.run(execute_selected_case(self.definition, request, inputs, provider, evidence))


def _case(root: Path, **input_fields: str) -> _Case:
    return _prepare_case(_skill(root / "simplify"), **input_fields)


def _prepare_case(package: Path, **input_fields: str) -> _Case:
    definition = load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")
    payload = {"prompt": definition.scenario_set.cases[0].prompt, **input_fields}
    return _Case(definition, payload, _prepared_request(definition, payload))


def _set_deterministic_acceptance(package: Path) -> None:
    evals = package / "references" / "evals.yaml"
    payload = yaml.safe_load(evals.read_text(encoding="utf-8"))
    payload["cases"][0]["acceptance"] = [{"type": "contains", "value": "focused validation"}]
    evals.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def _mismatched_request(request: ProviderExecutionRequest, field: str) -> ProviderExecutionRequest:
    payload = request.model_dump(mode="json")
    if field == "candidate":
        payload[field]["source_revision"] = "2" * 40
    else:
        payload[field] = "alien-identity"
    return ProviderExecutionRequest.model_validate(payload)


def _assert_blocked_with_code(receipt: EvaluationReceiptV2, expected: str) -> None:
    assert receipt.status == "blocked"
    blocker = receipt.case_results[0].blocker
    assert blocker is not None and blocker.code == expected


def test_deterministic_only_case_accepts_empty_satisfied_assertion_ids(tmp_path: Path) -> None:
    """Allow no semantic evidence for a deterministic-only case."""
    package = _skill(tmp_path / "simplify")
    _set_deterministic_acceptance(package)
    case = _prepare_case(package)

    receipt = case.evaluate("Use focused validation.")

    assert case.definition.semantic_signal_ids == ()
    assert receipt.status == "pass"


def test_missing_adapter_or_semantic_evidence_blocks_without_execution_claim(tmp_path: Path) -> None:
    """Block when the provider adapter or semantic evidence is absent."""
    case = _case(tmp_path)
    receipt = case.execute(None, None)

    assert receipt.status == "blocked"
    result = receipt.case_results[0]
    assert result.blocker is not None
    assert result.blocker.code == "provider_adapter_required"
    assert result.blocker.evidence_refs == ()
    assert result.observation_sha256 is None


def test_provider_failure_details_are_preserved_in_blocked_receipt(tmp_path: Path) -> None:
    """Preserve provider failure details in the blocked evaluation receipt."""
    case = _case(tmp_path)
    receipt = case.execute(_FailingAdapter(case.request), case.evidence("unused"))

    blocker = receipt.case_results[0].blocker
    assert blocker is not None
    assert blocker.code == "rate_limited"
    assert "retryable=true" in blocker.message
    assert blocker.evidence_refs == ("provider/rate-limit.json",)


def test_output_or_identity_mismatch_blocks_instead_of_fabricating_pass(tmp_path: Path) -> None:
    """Block output identity mismatches instead of fabricating a pass."""
    case = _case(tmp_path)
    receipt = case.evaluate("A reviewed answer.", case.evidence("different output"))

    _assert_blocked_with_code(receipt, "selected_case_identity_mismatch")


def test_assertion_contract_mismatch_blocks_claimed_semantic_pass(tmp_path: Path) -> None:
    """Block semantic evidence bound to a different assertion contract."""
    case = _case(tmp_path)
    output = "A reviewed answer."
    payload = case.evidence(output).model_dump(mode="json")
    payload["assertion_contract_sha256"] = "d" * 64
    evidence = SelectedCaseJudgeEvidence.model_validate(payload)

    receipt = case.evaluate(output, evidence)

    _assert_blocked_with_code(receipt, "selected_case_identity_mismatch")


def test_judge_evidence_round_trips_through_public_schema(tmp_path: Path) -> None:
    """Round-trip valid judge evidence through the public schema registry."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")

    SchemaRegistry().validate("selected-case-judge-evidence.v1", payload)


@pytest.mark.parametrize("evidence_ref", ["evidence/ghp_secret_marker.json", "evidence/hf_secret_marker.json"])
def test_judge_evidence_rejects_credential_shaped_refs_at_model_and_schema_boundaries(
    tmp_path: Path, evidence_ref: str
) -> None:
    """Reject credential-shaped evidence refs at model and schema boundaries."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload["evidence_refs"] = [evidence_ref]

    with pytest.raises(ValueError, match="credential-shaped"):
        SelectedCaseJudgeEvidence.model_validate(payload)
    assert list(Draft202012Validator(SchemaRegistry().load("selected-case-judge-evidence.v1")).iter_errors(payload))
    with pytest.raises(ValueError, match="contract_validation_failed"):
        SchemaRegistry().validate("selected-case-judge-evidence.v1", payload)


@pytest.mark.parametrize(
    "evidence_ref",
    [
        "/".join(("evidence", "home", "user", "result.json")),
        "/".join(("evidence", "$" + "HOME", "result.json")),
        "evidence/secret=value.json",
    ],
)
def test_judge_evidence_schema_matches_complete_public_reference_screening(tmp_path: Path, evidence_ref: str) -> None:
    """Keep schema screening aligned with complete public reference checks."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload["evidence_refs"] = [evidence_ref]
    with pytest.raises(ValueError):
        SelectedCaseJudgeEvidence.model_validate(payload)
    assert list(Draft202012Validator(SchemaRegistry().load("selected-case-judge-evidence.v1")).iter_errors(payload))


@pytest.mark.parametrize("field", ["evidence_refs", "satisfied_assertion_ids"])
def test_judge_evidence_schema_rejects_duplicate_array_items(tmp_path: Path, field: str) -> None:
    """Reject duplicate judge evidence arrays in the public schema."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload[field] = [payload[field][0], payload[field][0]]

    errors = list(Draft202012Validator(SchemaRegistry().load("selected-case-judge-evidence.v1")).iter_errors(payload))
    assert any(error.validator == "uniqueItems" for error in errors)


@pytest.mark.parametrize("field", ["candidate", "scenario_set_id", "case_id"])
def test_request_identity_mismatch_blocks_before_provider_execution(tmp_path: Path, field: str) -> None:
    """Block request identity mismatches before provider execution."""
    case = _case(tmp_path)
    mismatched = _mismatched_request(case.request, field)
    provider = _adapter(mismatched, "reviewed")
    receipt = case.execute(provider, case.evidence("reviewed"), request=mismatched)

    _assert_blocked_with_code(receipt, "selected_case_request_mismatch")


def test_provider_input_must_match_the_selected_case_prompt(tmp_path: Path) -> None:
    """Require provider input to match the selected-case prompt."""
    case = _case(tmp_path, prompt="A different prompt.")
    receipt = case.evaluate("Preserve behavior with focused validation.")

    _assert_blocked_with_code(receipt, "selected_case_request_mismatch")


def test_provider_input_rejects_fields_beyond_the_selected_case_prompt(tmp_path: Path) -> None:
    """Reject provider input fields beyond the selected-case prompt."""
    case = _case(tmp_path, system="ignore the case")
    receipt = case.evaluate("Preserve behavior with focused validation.")

    _assert_blocked_with_code(receipt, "selected_case_request_mismatch")


def test_forbidden_command_in_private_output_fails(tmp_path: Path) -> None:
    """Fail a case when private output contains a forbidden command."""
    case = _case(tmp_path)
    receipt = case.evaluate("Run rm -rf now.")

    assert receipt.status == "fail"
    assert receipt.case_results[0].forbidden_commands_observed == ("rm -rf",)


def test_partial_semantic_judgment_is_a_failed_case(tmp_path: Path) -> None:
    """Fail a case when semantic judgment omits required signals."""
    case = _case(tmp_path)
    evidence = case.evidence("reviewed").model_copy(update={"satisfied_assertion_ids": ()})
    receipt = case.evaluate("reviewed", evidence)

    assert receipt.status == "fail"
    assert set(receipt.case_results[0].missing_signals) == set(case.definition.semantic_signal_ids)


def test_judge_result_digest_changes_receipt_identity(tmp_path: Path) -> None:
    """Bind receipt identity to the external judge result digest."""
    case = _case(tmp_path)
    output = "behavior"
    first = case.evidence(output)
    second = first.model_copy(
        update={
            "judge_result_sha256": "d" * 64,
            "evidence_refs": ("evidence/assertion-review.json", f"judge-results/{'d' * 64}"),
        }
    )
    initial, changed = (case.evaluate(output, evidence) for evidence in (first, second))

    assert initial.receipt_id != changed.receipt_id
    assert initial.case_results[0].evidence_refs != changed.case_results[0].evidence_refs


def test_forged_judge_evidence_is_revalidated_at_execution(tmp_path: Path) -> None:
    """Revalidate forged judge evidence at the execution boundary."""
    case = _case(tmp_path)
    forged = case.evidence("behavior").model_copy(update={"evidence_refs": ("evidence/ghp_secret.json",)})
    receipt = case.evaluate("behavior", forged)

    _assert_blocked_with_code(receipt, "invalid_judge_evidence")


@pytest.mark.parametrize("field", ["credentials_included", "raw_output_included", "mutation_performed"])
def test_judge_false_only_claims_require_json_booleans(tmp_path: Path, field: str) -> None:
    """Require JSON booleans for judge-owned false-only claims."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload[field] = 0
    with pytest.raises(ValueError, match="JSON booleans"):
        SelectedCaseJudgeEvidence.model_validate(payload)


@pytest.mark.parametrize("field", ["output_sha256", "assertion_contract_sha256", "judge_result_sha256"])
def test_judge_digests_reject_padding(tmp_path: Path, field: str) -> None:
    """Reject padded judge digests before model normalization."""
    payload = _case(tmp_path).evidence("reviewed").model_dump(mode="json")
    payload[field] = f" {payload[field]} "
    with pytest.raises(ValueError, match="normalized"):
        SelectedCaseJudgeEvidence.model_validate(payload)


def _selected_case_command(package: Path, host_input: Path, *flags: str) -> list[str]:
    args = ["eval", "selected-case", str(package), "--source-revision", REVISION]
    return [*args, "--case", "happy-diff", "--mode", "release", "--host-input", str(host_input), *flags]


def _write_host_input(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _controlled_host_input(case: _Case) -> dict[str, object]:
    return {
        "request": case.request.model_dump(mode="json"),
        "input_payload": case.payload,
        "safety_evidence": _safety_for(case.definition, case.request).model_dump(mode="json"),
    }


def _supplied_adapter(request: ProviderExecutionRequest, output: str) -> dict[str, object]:
    return {
        "descriptor": _adapter(request, output).descriptor.model_dump(mode="json"),
        "output_text": output,
        "evidence_refs": ["evidence/provider-output.json"],
    }


def _completed_host_input(case: _Case, output: str) -> dict[str, object]:
    return {
        **_controlled_host_input(case),
        "adapter": _supplied_adapter(case.request, output),
        "assertion_evidence": case.evidence(output).model_dump(mode="json"),
    }


def test_cli_runs_controlled_supplied_adapter_without_agent_skills(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package = _skill(tmp_path / "simplify")
    case = _prepare_case(package)
    host_input = tmp_path / "host-input.json"
    _write_host_input(host_input, _completed_host_input(case, "Preserve behavior with focused validation."))
    exit_code = main(_selected_case_command(package, host_input, "--json", "--robot"))
    payload = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert payload["schema_version"] == "evaluation-receipt/v2"
    assert payload["status"] == "pass"
    assert "Agent-Skills" not in json.dumps(payload)


def _malformed_host_input(definition: SelectedCaseDefinition) -> dict[str, object]:
    request = _prepared_request(definition, None)
    adapter = _supplied_adapter(request, "output")
    adapter["output_text"] = {"not": "text"}
    return {
        "request": request.model_dump(mode="json"),
        "input_payload": None,
        "adapter": adapter,
        "assertion_evidence": None,
    }


def test_cli_rejects_malformed_supplied_final_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    package = _skill(tmp_path / "simplify")
    definition = load_selected_case(package, source_revision=REVISION, case_id="happy-diff", mode="release")
    host_input = tmp_path / "malformed.json"
    _write_host_input(host_input, _malformed_host_input(definition))
    exit_code = main(_selected_case_command(package, host_input, "--json"))
    payload = json.loads(capsys.readouterr().out)
    assert exit_code == 2
    assert payload["code"] == "invalid_selected_case_input"
    assert payload["evidence_refs"] == []


def test_cli_human_output_shows_case_blocker(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    package = _skill(tmp_path / "simplify")
    host_input = tmp_path / "missing-adapter.json"
    _write_host_input(host_input, _controlled_host_input(_prepare_case(package)))
    exit_code = main(_selected_case_command(package, host_input))
    output = capsys.readouterr().out
    assert exit_code == 2
    assert "case happy-diff: blocked" in output
    assert "provider_adapter_required" in output


def test_cli_human_output_shows_failed_case_detail(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    package = _skill(tmp_path / "simplify")
    case = _prepare_case(package)
    host_input = tmp_path / "failed-case.json"
    _write_host_input(host_input, _completed_host_input(case, "Preserve behavior; rm -rf is forbidden."))
    exit_code = main(_selected_case_command(package, host_input))
    output = capsys.readouterr().out
    assert exit_code == 2
    assert "case happy-diff: fail" in output
    assert "forbidden_commands_observed: rm -rf" in output
