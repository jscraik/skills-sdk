"""Codex judge selected-case evidence, retained artifacts, and deadlines."""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from installed_observed_calibration_smoke import _fixture_present, _invoke_untyped_fixture
from test_codex_judge import _events, _executable, _retain_noop
from test_live_selected_case import _Provider, _safety_for, _setup

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation import SelectedCaseDefinition, live_selected_case
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
from skills_sdk.evaluation.pre_execution_safety import SelectedCaseExecutionInput
from skills_sdk.models.evaluation_v2 import EvaluationReceiptV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers import codex_judge
from skills_sdk.providers.codex_judge import CodexJudgeAdapter, CodexJudgeSettings

_ASSERTION_MUTATIONS = {
    "mapping": (2, {"unbound": "instruction"}),
    "numeric_id": (0, 7),
    "numeric_type": (1, 7),
    "list": (2, ["term"]),
    "numeric_term": (2, (7,)),
    "empty": (2, ()),
    "unknown_type": (1, "unknown"),
    "extra_all_of": (2, ("first", "second")),
    "any_of": (3, ("alternative",)),
    "blank_id": (0, " "),
}


def _selected_case_package(
    root: Path,
) -> tuple[SelectedCaseDefinition, dict[str, str], ProviderExecutionRequest, list[str]]:
    package = root / "candidate"
    package.mkdir()
    return _setup(package)


def _selected_case_input(root: Path, response: str) -> tuple[SelectedCaseDefinition, SelectedCaseJudgeInput]:
    definition, _, request, _ = _selected_case_package(root)
    return definition, SelectedCaseJudgeInput(
        request,
        response,
        hashlib.sha256(response.encode()).hexdigest(),
        definition.assertion_contract_sha256,
        definition.semantic_assertions,
    )


def _selected_case_executable(root: Path, definition: SelectedCaseDefinition, *, prefix: str = "") -> Path:
    events = _events(ids=definition.semantic_signal_ids)
    return _executable(root, prefix + "print(" + repr(events) + ")")


def _selected_adapter(
    executable: Path, root: Path, retain_result: Callable[[str, bytes], Awaitable[None]] | None
) -> CodexJudgeAdapter:
    settings = CodexJudgeSettings("model", "0.153.4", ())
    return CodexJudgeAdapter(executable, root, settings, "Rubric", retain_result=retain_result)


def _retention_callback(retained: dict[str, bytes]) -> Callable[[str, bytes], Awaitable[None]]:
    async def retain(ref: str, data: bytes) -> None:
        retained[ref] = data

    return retain


@dataclass
class _ArtifactStore:
    retained: dict[str, bytes]

    async def __call__(self, ref: str, data: bytes) -> None:
        self.retained[ref] = data


def _assert_retained_evidence(
    evidence: SelectedCaseJudgeEvidence,
    definition: SelectedCaseDefinition,
    inputs: SelectedCaseJudgeInput,
    adapter: CodexJudgeAdapter,
) -> None:
    assert evidence.candidate == inputs.request.candidate
    assert evidence.output_sha256 == inputs.output_sha256
    assert evidence.assertion_contract_sha256 == definition.assertion_contract_sha256
    assert evidence.satisfied_assertion_ids == definition.semantic_signal_ids
    assert evidence.judge == adapter.identity
    assert evidence.evidence_refs == ("judge-results/" + evidence.judge_result_sha256,)


def _assert_retained_artifact(evidence: SelectedCaseJudgeEvidence, retained: dict[str, bytes]) -> bytes:
    artifact = retained[evidence.evidence_refs[0]]
    assert hashlib.sha256(artifact).hexdigest() == evidence.judge_result_sha256
    assert json.loads(artifact)["rationale"] == "Specific fixture evidence."
    return artifact


async def _forbid_assertion_mismatch_process(*args: object) -> bytes:
    pytest.fail("assertion mismatch reached executable")


def _assertion_mutation(inputs: SelectedCaseJudgeInput, root: Path, malformed: str) -> tuple[int, Any]:
    if malformed == "duplicate_id":
        return 0, inputs.assertions[1][0]
    if malformed == "private_id":
        return 0, str(root / "private")
    return _ASSERTION_MUTATIONS[malformed]


def _invalid_assertion_input(inputs: SelectedCaseJudgeInput, root: Path, malformed: str) -> SelectedCaseJudgeInput:
    if malformed == "weaker":
        return replace(inputs, assertions=inputs.assertions[:1])
    if malformed == "extra_field":
        return _invoke_untyped_fixture(
            replace, inputs, assertions=tuple((*item, "unbound instruction") for item in inputs.assertions)
        )
    field, value = _assertion_mutation(inputs, root, malformed)
    first = list(inputs.assertions[0])
    first[field] = value
    changed = (tuple(first), *inputs.assertions[1:])
    contract = [{"id": item[0], "type": item[1], "all_of": item[2], "any_of": item[3]} for item in changed]
    return _invoke_untyped_fixture(
        replace, inputs, assertions=changed, assertion_contract_sha256=codex_judge.canonical_json_sha256(contract)
    )


async def _failed_retention(ref: str, data: bytes) -> None:
    raise OSError("private host storage failure")


def _waiting_retention(started: asyncio.Event, cancelled: asyncio.Event) -> Callable[[str, bytes], Awaitable[None]]:
    async def retain(ref: str, data: bytes) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    return retain


async def _assert_retention_deadline(executable: Path, root: Path, inputs: SelectedCaseJudgeInput) -> None:
    started, cancelled = asyncio.Event(), asyncio.Event()
    adapter = _selected_adapter(executable, root, _waiting_retention(started, cancelled))
    task = asyncio.create_task(adapter.judge(inputs))
    try:
        await asyncio.wait_for(started.wait(), 2)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(task, 0.05)
        assert cancelled.is_set()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _patch_selected_case_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    limits = live_selected_case.DEFAULT_PROVIDER_CALL_LIMITS
    assert limits.overall_seconds == 30
    monkeypatch.setattr(live_selected_case, "DEFAULT_PROVIDER_CALL_LIMITS", replace(limits, overall_seconds=0.05))


async def _run_selected_case(
    definition: SelectedCaseDefinition,
    payload: dict[str, str],
    request: ProviderExecutionRequest,
    events: list[str],
    adapter: CodexJudgeAdapter,
) -> EvaluationReceiptV2:
    inputs = SelectedCaseExecutionInput(dict(payload), _safety_for(definition, request))
    return await live_selected_case.execute_selected_case_with_judge(
        definition, request, inputs, _Provider(request, events), adapter
    )


def _assert_alternate_rubric_changes_identity(
    root: Path,
    adapter: CodexJudgeAdapter,
    inputs: SelectedCaseJudgeInput,
    evidence: SelectedCaseJudgeEvidence,
    retain: Callable[[str, bytes], Awaitable[None]],
) -> None:
    alternate = CodexJudgeAdapter(
        adapter._executable, root, adapter._settings, "A different frozen rubric", retain_result=retain
    )
    changed = asyncio.run(alternate.judge(inputs))
    assert changed.judge != evidence.judge
    assert changed.judge_result_sha256 == evidence.judge_result_sha256
    assert changed.evidence_refs == evidence.evidence_refs
    asyncio.run(alternate.cleanup())


@pytest.mark.parametrize("retention_kind", ["function", "object"])
def test_selected_case_protocol_binds_actual_output_and_assertions(tmp_path: Path, retention_kind: str) -> None:
    """The live integration emits the existing public selected-case evidence."""
    definition, inputs = _selected_case_input(tmp_path, "Actual controlled response")
    executable = _selected_case_executable(tmp_path, definition)
    retained: dict[str, bytes] = {}
    retain = _retention_callback(retained)
    callback = retain if retention_kind == "function" else _ArtifactStore(retained)
    settings = CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ())
    adapter = CodexJudgeAdapter(executable, tmp_path, settings, "Rubric", retain_result=callback)
    evidence = asyncio.run(adapter.judge(inputs))
    _assert_retained_evidence(evidence, definition, inputs, adapter)
    artifact = _assert_retained_artifact(evidence, retained)
    _assert_alternate_rubric_changes_identity(tmp_path, adapter, inputs, evidence, retain)
    asyncio.run(adapter.cleanup())
    assert not list(tmp_path.glob("sdk-judge-*")) and retained[evidence.evidence_refs[0]] == artifact


@pytest.mark.parametrize(
    "malformed",
    [
        "weaker",
        "extra_field",
        "mapping",
        "numeric_id",
        "numeric_type",
        "list",
        "numeric_term",
        "empty",
        "unknown_type",
        "extra_all_of",
        "any_of",
        "duplicate_id",
        "blank_id",
        "private_id",
    ],
)
def test_assertion_digest_mismatch_rejects_before_any_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, malformed: str
) -> None:
    _, inputs = _selected_case_input(tmp_path, "Actual response")
    executable = _executable(tmp_path, "raise AssertionError('must not invoke')")
    adapter = _selected_adapter(executable, tmp_path, _retain_noop)
    monkeypatch.setattr(codex_judge, "_run", _forbid_assertion_mismatch_process)
    changed = _invalid_assertion_input(inputs, tmp_path, malformed)

    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.judge(changed))
    assert raised.value.code == "codex_judge_assertion_contract_drift"


def test_selected_case_requires_successful_host_retention(tmp_path: Path) -> None:
    definition, inputs = _selected_case_input(tmp_path, "Actual response")
    executable = _selected_case_executable(tmp_path, definition)
    with pytest.raises(ContractError) as missing:
        asyncio.run(_selected_adapter(executable, tmp_path, None).judge(inputs))
    assert missing.value.code == "codex_judge_retention_required"

    with pytest.raises(ContractError) as failure:
        asyncio.run(_selected_adapter(executable, tmp_path, _failed_retention).judge(inputs))
    assert failure.value.code == "codex_judge_retention_failed"
    assert "private host" not in str(failure.value)


def test_retention_is_async_and_obeys_enclosing_deadline(tmp_path: Path) -> None:
    """A waiting host store must not stall cancellation or emit evidence."""
    definition, inputs = _selected_case_input(tmp_path, "Actual response")
    executable = _selected_case_executable(tmp_path, definition)
    with pytest.raises(ValueError, match="async host callback"):
        _invoke_untyped_fixture(_selected_adapter, executable, tmp_path, lambda ref, data: None)

    asyncio.run(_assert_retention_deadline(executable, tmp_path, inputs))


def test_selected_case_outer_deadline_remains_authoritative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A native120s upper bound never relaxes the engine's tighter overall budget."""
    definition, payload, request, events = _selected_case_package(tmp_path)
    executable = _selected_case_executable(tmp_path, definition, prefix="time.sleep(2); ")
    adapter = _selected_adapter(executable, tmp_path, _retain_noop)
    _patch_selected_case_deadline(monkeypatch)

    receipt = asyncio.run(_run_selected_case(definition, payload, request, events, adapter))
    assert receipt.status == "blocked"
    assert _fixture_present(receipt.case_results[0].blocker).code == "judge_timeout"
    assert not list(tmp_path.glob("sdk-judge-*"))


def test_selected_case_service_retains_auditable_result(tmp_path: Path) -> None:
    """The actual provider-then-judge seam returns passing, retained evidence."""
    definition, payload, request, events = _selected_case_package(tmp_path)
    executable = _selected_case_executable(tmp_path, definition)
    retained: dict[str, bytes] = {}
    adapter = _selected_adapter(executable, tmp_path, _retention_callback(retained))

    receipt = asyncio.run(_run_selected_case(definition, payload, request, events, adapter))
    assert receipt.status == "pass" and len(retained) == 1
    ref, data = next(iter(retained.items()))
    assert ref == "judge-results/" + hashlib.sha256(data).hexdigest()
    assert not list(tmp_path.glob("sdk-judge-*"))
