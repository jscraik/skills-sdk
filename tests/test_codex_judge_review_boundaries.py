"""Input budgets and public evidence boundaries for the native Codex judge."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any

import pytest
from test_codex_judge import _events, _executable, _retain_noop
from test_live_selected_case import _setup

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
from skills_sdk.providers import codex_judge
from skills_sdk.providers.codex_judge import CodexJudgeAdapter, CodexJudgeSettings, _decode_events


@pytest.mark.parametrize("number", ["1e9999", "-1e9999"])
def test_overflowed_event_numbers_are_protocol_blockers(number: str) -> None:
    events = _events().splitlines()
    events[-1] = '{"type":"turn.completed","usage":{"tokens":' + number + "}}"
    with pytest.raises(ContractError) as raised:
        _decode_events("\n".join(events).encode(), ("scope",))
    assert raised.value.code == "codex_judge_protocol_invalid"


@pytest.mark.parametrize(
    "assertions",
    [
        (),
        ("ab",),
        (("scope", "One"), ("scope", "Two")),
        ((),),
        (("scope",),),
        (
            (
                "scope",
                (),
            ),
        ),
    ],
)
def test_invalid_direct_assertions_are_typed_before_execution(tmp_path: Path, assertions: tuple) -> None:
    executable = _executable(tmp_path, "raise AssertionError('must not execute')")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", assertions))
    assert raised.value.code == "codex_judge_input_invalid"


def test_observation_representation_omits_private_assertion_ids(tmp_path: Path) -> None:
    private_id = "private-customer-assertion-id"
    events = _events(ids=(private_id,))
    executable = _executable(tmp_path, "print(" + repr(events) + ")")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    result = asyncio.run(adapter.assess("Task", "Response", ((private_id, "Scope"),)))
    assert result.satisfied_assertion_ids == (private_id,)
    assert private_id not in repr(result)


def test_finite_metadata_numbers_remain_accepted() -> None:
    events = _events().splitlines()
    events[-1] = '{"type":"turn.completed","usage":{"tokens":1e308,"tiny":1e-9999}}'
    assert _decode_events("\n".join(events).encode(), ("scope",)).score == 0.9


@pytest.mark.parametrize("number", ["1e9999", "-1e9999"])
def test_overflowed_verdict_numbers_are_protocol_blockers(number: str) -> None:
    from test_codex_judge import _events

    payload = _events().replace("0.9", number).encode()
    with pytest.raises(ContractError) as raised:
        _decode_events(payload, ("scope",))
    assert raised.value.code == "codex_judge_protocol_invalid"


@pytest.mark.parametrize("term", [chr(0xD800), chr(0xDFFF)])
def test_selected_assertion_surrogates_are_rejected_before_invocation(tmp_path: Path, term: str) -> None:
    package = tmp_path / "candidate"
    package.mkdir()
    _definition, _payload, request, _events_seen = _setup(package)
    assertions = (("scope", "semantic_requirements", (term,), ()),)
    digest = canonical_json_sha256([{"id": "scope", "type": "semantic_requirements", "all_of": (term,), "any_of": ()}])
    executable = _executable(tmp_path, "print(" + repr(_events()) + ")")
    adapter = CodexJudgeAdapter(
        executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric", retain_result=_retain_noop
    )
    inputs = SelectedCaseJudgeInput(request, "Response", hashlib.sha256(b"Response").hexdigest(), digest, assertions)
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.judge(inputs))
    assert raised.value.code == "codex_judge_assertion_contract_drift"


def test_valid_unicode_assertion_terms_remain_bound(tmp_path: Path) -> None:
    package = tmp_path / "candidate"
    package.mkdir()
    _definition, _payload, request, _events_seen = _setup(package)
    term = "Café 文档 ✅"
    assertions = (("scope", "semantic_requirements", (term,), ()),)
    digest = canonical_json_sha256([{"id": "scope", "type": "semantic_requirements", "all_of": (term,), "any_of": ()}])
    executable = _executable(tmp_path, "print(" + repr(_events()) + ")")
    adapter = CodexJudgeAdapter(
        executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric", retain_result=_retain_noop
    )
    inputs = SelectedCaseJudgeInput(request, "Response", hashlib.sha256(b"Response").hexdigest(), digest, assertions)
    evidence = asyncio.run(adapter.judge(inputs))
    assert evidence.assertion_contract_sha256 == digest
    assert evidence.satisfied_assertion_ids == ("scope",)


@pytest.mark.parametrize(
    "field", ["task", "response", "assertion_id", "assertion_text", "assertion_count", "aggregate"]
)
def test_oversized_prompt_is_rejected_before_serialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    """Oversize private fields and collections never reach the JSON allocator."""
    executable = _executable(tmp_path, "raise AssertionError('not reached')")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    task, response, assertions = _oversized_direct_prompt(field)
    monkeypatch.setattr(codex_judge.json, "dumps", _forbid_json_serialization)
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess(task, response, assertions))
    assert raised.value.code == "codex_judge_input_limit"


def test_near_limit_prompt_and_encoded_overflow_keep_distinct_outcomes(tmp_path: Path) -> None:
    """The raw preflight preserves valid inputs without replacing byte limits."""
    executable = _executable(tmp_path, "print(" + repr(_events()) + ")")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    assert asyncio.run(adapter.assess("a" * 64000, "Response", (("scope", "Scope"),))).score == 0.9
    for value in ("é" * 32768, "\n" * 33000):
        with pytest.raises(ContractError) as raised:
            asyncio.run(adapter.assess(value, "Response", (("scope", "Scope"),)))
        assert raised.value.code == "codex_judge_input_limit"


@pytest.mark.parametrize("field", ["output", "assertions", "terms", "term_size", "aggregate"])
def test_selected_case_preflight_runs_before_encoding_and_contract_expansion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    """The higher-level seam cannot hash or copy oversized forged input trees."""
    inputs = _oversized_selected_inputs(tmp_path, field)
    executable = _executable(tmp_path, "raise AssertionError('not reached')")
    adapter = CodexJudgeAdapter(
        executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric", retain_result=_retain_noop
    )
    monkeypatch.setattr(codex_judge, "_utf8", _forbid_selected_encoding)
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.judge(inputs))
    assert raised.value.code == "codex_judge_input_limit"


def test_rubric_raw_limit_precedes_encoding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Construction cannot allocate an encoded copy of an oversized rubric."""
    executable = _executable(tmp_path, "raise AssertionError('not reached')")

    def forbidden(*args: object) -> bytes:
        pytest.fail("oversize rubric reached encoding")

    monkeypatch.setattr(codex_judge, "_utf8", forbidden)
    with pytest.raises(ValueError):
        CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "x" * 32001)


def _oversized_direct_prompt(field: str) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    oversized = "x" * 65537
    standard = (("scope", "Scope"),)
    return {
        "task": (oversized, "Response", standard),
        "response": ("Task", oversized, standard),
        "assertion_id": ("Task", "Response", ((oversized, "Scope"),)),
        "assertion_text": ("Task", "Response", (("scope", oversized),)),
        "assertion_count": ("Task", "Response", tuple((f"assertion_{i}", "") for i in range(8193))),
        "aggregate": ("a" * 30000, "b" * 30000, (("scope", "c" * 6000),)),
    }[field]


def _forbid_json_serialization(*args: object, **kwargs: object) -> str:
    pytest.fail("oversize input reached JSON serialization")


def _forbid_selected_encoding(*args: object, **kwargs: object) -> bytes:
    pytest.fail("oversize selected-case input reached encoding")


def _oversized_selected_inputs(tmp_path: Path, field: str) -> SelectedCaseJudgeInput:
    package = tmp_path / "candidate"
    package.mkdir()
    definition, _, request, _ = _setup(package)
    output, assertions = _oversized_semantic_evidence(field, definition.semantic_assertions)
    return SelectedCaseJudgeInput(request, output, "0" * 64, definition.assertion_contract_sha256, assertions)


def _oversized_semantic_evidence(field: str, assertions: Any) -> tuple[str, Any]:
    if field == "output":
        return "x" * 65537, assertions
    if field == "assertions":
        oversized = tuple((f"signal_{i}", "semantic_requirements", ("x",), ()) for i in range(65537))
        return "Response", oversized
    choices = {
        "terms": ("Response", ("",) * 65537),
        "term_size": ("Response", ("x" * 65537,)),
        "aggregate": ("x" * 33000, ("x" * 33000,)),
    }
    output, terms = choices[field]
    return output, (("scope", "semantic_requirements", terms, ()),)
