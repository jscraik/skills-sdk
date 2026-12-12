"""Candidate and evidence binding for selected-case execution results."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TypedDict

from skills_sdk.evaluation.selected_case_definition import SelectedCaseDefinition
from skills_sdk.models.evaluation_v2 import ScenarioObservationV2, ScenarioSetV2
from skills_sdk.models.packaging import PackageReceiptBlocker
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.safety import _public_text_is_redaction_safe
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence


def _blocker(
    code: str, message: str, evidence_refs: tuple[str, ...] = ("references/evals.yaml",)
) -> PackageReceiptBlocker:
    """Create a package receipt blocker with bounded evidence references."""
    return PackageReceiptBlocker(code=code, message=message, evidence_refs=evidence_refs)


def _blocked_observation(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    code: str,
    message: str,
    evidence_refs: tuple[str, ...] = (),
    *,
    runner: ProviderIdentityV2 | None = None,
) -> ScenarioObservationV2:
    """Build a candidate-bound blocked observation for one selected case."""
    bound_runner = runner if runner is not None else request.provider
    blocker = _public_blocker(code, message, evidence_refs)
    return _bind_blocker(definition.scenario_set, request.provider, bound_runner, blocker)


def _public_blocker(code: str, message: str, evidence_refs: tuple[str, ...]) -> PackageReceiptBlocker:
    if not _public_text_is_redaction_safe(code):
        code = "private_provider_blocker_code"
        message = "provider blocker code contains credential-shaped values"
    if any(not _public_text_is_redaction_safe(ref) for ref in evidence_refs):
        code = "private_provider_evidence_ref"
        message = "provider evidence references contain credential-shaped values"
        evidence_refs = ()
    return _blocker(code, message, evidence_refs)


def _bind_blocker(
    scenarios: ScenarioSetV2, provider: ProviderIdentityV2, runner: ProviderIdentityV2, blocker: PackageReceiptBlocker
) -> ScenarioObservationV2:
    return ScenarioObservationV2(
        candidate=scenarios.candidate,
        scenario_set_id=scenarios.scenario_set_id,
        case_id=scenarios.cases[0].case_id,
        provider=provider,
        status="blocked",
        runner_id=runner.adapter_id,
        runner_version_or_digest=runner.adapter_version_or_digest,
        blocker=blocker,
    )


def _deterministic_signals(text: str, assertions: tuple[tuple[str, str, str], ...]) -> tuple[str, ...]:
    """Return identifiers for deterministic assertions satisfied by the text."""
    normalized = text.casefold()
    signals: list[str] = []
    for signal, assertion_type, expected in assertions:
        if _matches_text(normalized, assertion_type, expected.casefold()):
            signals.append(signal)
    return tuple(signals)


def _matches_text(text: str, kind: str, expected: str) -> bool:
    if kind == "silence":
        return text == ""
    return expected in text if kind == "contains" else expected not in text


def _observed_forbidden_commands(text: str, commands: tuple[str, ...]) -> tuple[str, ...]:
    """Return forbidden commands observed in case-insensitive output text."""
    normalized = text.casefold()
    return tuple(command for command in commands if command.casefold() in normalized)


def _validated_observation(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    supplied: SelectedCaseJudgeEvidence,
    output_text: str,
    output_sha256: str,
    provider_evidence_refs: tuple[str, ...],
) -> ScenarioObservationV2:
    """Bind provider output and judge evidence into a completed observation."""
    output = _ProviderOutput(str.__str__(output_text), output_sha256, provider_evidence_refs)
    failure = _check_output_binding(definition, request, supplied, output)
    if failure is not None:
        return _blocked_observation(definition, request, *failure, output.evidence_refs, runner=supplied.judge)
    return _completed_observation(definition, supplied, output)


@dataclass(frozen=True, slots=True)
class _ProviderOutput:
    text: str
    sha256: str
    evidence_refs: tuple[str, ...]


def _judge_matches_case(
    definition: SelectedCaseDefinition, request: ProviderExecutionRequest, supplied: SelectedCaseJudgeEvidence
) -> bool:
    return _judge_binds_identity(definition.scenario_set, request.provider, supplied) and (
        supplied.assertion_contract_sha256 == definition.assertion_contract_sha256
    )


def _judge_binds_identity(
    scenarios: ScenarioSetV2, provider: ProviderIdentityV2, supplied: SelectedCaseJudgeEvidence
) -> bool:
    return (
        supplied.candidate == scenarios.candidate
        and supplied.scenario_set_id == scenarios.scenario_set_id
        and supplied.case_id == scenarios.cases[0].case_id
        and supplied.provider == provider
    )


def _judge_matches_output(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    supplied: SelectedCaseJudgeEvidence,
    sha256: str,
) -> bool:
    return (
        _judge_binds_identity(definition.scenario_set, request.provider, supplied)
        and supplied.output_sha256 == sha256
        and supplied.assertion_contract_sha256 == definition.assertion_contract_sha256
    )


def _has_judge_result(supplied: SelectedCaseJudgeEvidence) -> bool:
    return f"judge-results/{supplied.judge_result_sha256}" in supplied.evidence_refs


def _check_output_binding(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    supplied: SelectedCaseJudgeEvidence,
    output: _ProviderOutput,
) -> tuple[str, str] | None:
    if hashlib.sha256(output.text.encode("utf-8")).hexdigest() != output.sha256:
        return "invalid_provider_output", "provider output digest does not bind canonical text"
    if not _judge_matches_output(definition, request, supplied, output.sha256):
        return "selected_case_identity_mismatch", "assertion evidence does not bind the executed output"
    if not set(supplied.satisfied_assertion_ids) <= set(definition.semantic_signal_ids):
        return "missing_semantic_evidence", "semantic assertions require bound evidence"
    if not _has_judge_result(supplied):
        return "judge_result_ref_required", "judge result reference must be supplied by the host"
    return None


def _completed_observation(
    definition: SelectedCaseDefinition, supplied: SelectedCaseJudgeEvidence, output: _ProviderOutput
) -> ScenarioObservationV2:
    signals = _deterministic_signals(output.text, definition.deterministic_assertions)
    commands = _observed_forbidden_commands(output.text, definition.scenario_set.cases[0].forbidden_commands)
    evidence_refs = tuple(dict.fromkeys((*output.evidence_refs, *supplied.evidence_refs)))
    semantic = supplied.satisfied_assertion_ids if output.text.strip() else ()
    return _completed_receipt(supplied, (*semantic, *signals), commands, evidence_refs)


def _completed_receipt(
    supplied: SelectedCaseJudgeEvidence, signals: tuple[str, ...], commands: tuple[str, ...], refs: tuple[str, ...]
) -> ScenarioObservationV2:
    return ScenarioObservationV2(
        candidate=supplied.candidate,
        scenario_set_id=supplied.scenario_set_id,
        case_id=supplied.case_id,
        provider=supplied.provider,
        status="completed",
        observed_signals=signals,
        observed_commands=commands,
        evidence_refs=refs,
        output_sha256=supplied.output_sha256,
        **_judge_runner(supplied.judge),
    )


class _JudgeRunner(TypedDict):
    runner_id: str
    runner_version_or_digest: str


def _judge_runner(judge: ProviderIdentityV2) -> _JudgeRunner:
    return {"runner_id": judge.adapter_id, "runner_version_or_digest": judge.adapter_version_or_digest}
