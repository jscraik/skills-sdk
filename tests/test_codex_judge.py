"""Controlled subprocess protocol for the optional Codex judge integration."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from test_live_selected_case import _setup

from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput
from skills_sdk.providers import codex_judge
from skills_sdk.providers.codex_judge import CodexJudgeAdapter, CodexJudgeSettings

_PROMPT_CHECKS = (
    "assert 'expected_label' not in str(data)\n"
    "assert '--sandbox' in sys.argv and 'read-only' in sys.argv\n"
    "assert 'mcp_servers.docs.enabled=false' in sys.argv\n"
    "assert 'features.shell_tool=false' in sys.argv\n"
    "assert 'gpt-6.1-sol' in sys.argv\n"
)


async def _forbid_invalid_unicode_process(*args: object) -> bytes:
    pytest.fail("invalid Unicode reached process")


def _submit_invalid_unicode(root: Path, executable: Path, field: str, malformed: str) -> None:
    rubric = malformed if field == "rubric" else "Rubric"
    settings = CodexJudgeSettings("model", "0.153.4", ())
    adapter = CodexJudgeAdapter(executable, root, settings, rubric, retain_result=_retain_noop)
    if field == "judge_output":
        asyncio.run(adapter.judge(_invalid_selected_case_input(root, malformed)))
        return
    text = {"task": "Task", "response": "Response", "assertion": "Scope"}
    text[field] = malformed
    asyncio.run(adapter.assess(text["task"], text["response"], (("scope", text["assertion"]),)))


def _invalid_selected_case_input(root: Path, malformed: str) -> SelectedCaseJudgeInput:
    package = root / "candidate"
    package.mkdir()
    definition, _, request, _ = _setup(package)
    return SelectedCaseJudgeInput(
        request, malformed, "0" * 64, definition.assertion_contract_sha256, definition.semantic_assertions
    )


def _assert_closed_adapter_rejects_new_assessment(adapter: CodexJudgeAdapter) -> None:
    asyncio.run(adapter.cleanup())
    with pytest.raises(ContractError, match="closed"):
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))


def _executable(root: Path, behavior: str) -> Path:
    executable = root / "codex-fixture"
    executable.write_text(
        f"#!{sys.executable}\nimport sys,json,time\n"
        "if '--version' in sys.argv:\n print('codex-cli 0.153.4'); sys.exit(0)\n"
        "data=json.load(sys.stdin)\n" + behavior + "\n"
    )
    executable.chmod(0o755)
    return executable


def _events(score: float = 0.9, ids: tuple[str, ...] = ("scope",)) -> str:
    verdict = {"score": score, "satisfied_assertion_ids": list(ids), "rationale": "Specific fixture evidence."}
    return "\n".join(
        json.dumps(event)
        for event in (
            {"type": "thread.started", "thread_id": "fixture"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(verdict)}},
            {"type": "turn.completed", "usage": {}},
        )
    )


@pytest.mark.parametrize("name", ["café", "文档"])
def test_mcp_overrides_reject_non_ascii_bare_keys(name: str) -> None:
    """Unsupported TOML bare keys must fail before executable configuration."""
    with pytest.raises(ValueError):
        CodexJudgeSettings("model", "0.153.4", (name,))


@pytest.mark.parametrize("field", ["task", "response", "rubric", "assertion", "judge_output"])
def test_invalid_utf8_is_a_typed_blocker_before_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    """Malformed private text must not reach a subprocess or raw diagnostic."""
    monkeypatch.setattr(codex_judge, "_run", _forbid_invalid_unicode_process)
    executable = _executable(tmp_path, "raise AssertionError('not reached')")
    malformed = chr(0xD800)

    with pytest.raises(ContractError) as raised:
        _submit_invalid_unicode(tmp_path, executable, field, malformed)
    assert raised.value.code == "codex_judge_input_invalid"
    assert malformed not in str(raised.value)


async def _retain_noop(ref: str, data: bytes) -> None:
    return None


def test_observation_repr_does_not_disclose_private_rationale(tmp_path: Path) -> None:
    """Model explanations may repeat private inputs and must stay out of repr."""
    private = "private-fixture-rationale"
    events = _events().replace("Specific fixture evidence.", private)
    executable = _executable(tmp_path, f"print({events!r})")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    observation = asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert observation.rationale == private
    assert private not in repr(observation)


@pytest.mark.parametrize("missing", ["executable", "parent"])
def test_missing_trusted_paths_have_safe_constructor_errors(tmp_path: Path, missing: str) -> None:
    """Missing host configuration must not disclose absolute paths in diagnostics."""
    executable = _executable(tmp_path, "raise AssertionError('not reached')")
    absent = tmp_path / "private-missing-path"
    with pytest.raises(ValueError) as raised:
        CodexJudgeAdapter(
            absent if missing == "executable" else executable,
            absent if missing == "parent" else tmp_path,
            CodexJudgeSettings("model", "0.153.4", ()),
            "Rubric",
        )
    assert str(tmp_path) not in str(raised.value)
    assert raised.value.__cause__ is None


def test_blank_rationale_is_rejected_before_observation(tmp_path: Path) -> None:
    """A whitespace-only explanation cannot become retained judge evidence."""
    events = _events().replace("Specific fixture evidence.", "   ")
    executable = _executable(tmp_path, f"print({events!r})")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError):
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert adapter.last_observation is None


def test_real_subprocess_judgment_binds_prompt_and_cleans_scratch(tmp_path: Path) -> None:
    """The production path sends no labels and consumes actual process output."""
    executable = _executable(tmp_path, _PROMPT_CHECKS + "print(" + repr(_events()) + ")")
    settings = CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ("docs",))
    adapter = CodexJudgeAdapter(executable, tmp_path, settings, "Frozen rubric")
    result = asyncio.run(adapter.assess("Task facts", "Review response", (("scope", "Retain scope"),)))

    assert result.score == 0.9 and result.satisfied_assertion_ids == ("scope",)
    assert len(result.prompt_sha256) == len(result.event_sha256) == 64
    assert not list(tmp_path.glob("sdk-judge-*"))
    assert settings.public_settings()["temperature"] is None
    assert adapter.parameters == settings.calibration_parameters()
    assert adapter.parameters.temperature is None
    _assert_closed_adapter_rejects_new_assessment(adapter)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("sys.exit(3)", "codex_judge_process_failed"),
        ("print(" + repr(_events(ids=("foreign",))) + ")", "codex_judge_assertions"),
        ("print(" + repr(_events(ids=("scope", "scope"))) + ")", "codex_judge_assertions"),
        ("print('{}')", "codex_judge_protocol_invalid"),
        ("print(json.dumps({'type':'thread.started'}))", "codex_judge_incomplete"),
        ("print(json.dumps({'type':'turn.failed'}))", "codex_judge_turn_failed"),
        ("print(json.dumps({'type':'item.completed','item':{'type':'command_execution'}}))", "codex_judge_tool_use"),
        ("sys.stderr.write('x'*70000)", "codex_judge_output_limit"),
        ("sys.stdout.write('x'*3000000)", "codex_judge_output_limit"),
    ],
)
def test_failed_or_foreign_output_never_becomes_judge_evidence(tmp_path: Path, body: str, code: str) -> None:
    """Process, resource, protocol and assertion failures retain their boundary."""
    executable = _executable(tmp_path, body)
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == code
    assert adapter.last_observation is None
    assert not list(tmp_path.glob("sdk-judge-*"))


def test_version_drift_rejects_before_model_invocation(tmp_path: Path) -> None:
    executable = _executable(tmp_path, "raise AssertionError('must not invoke')")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("gpt-6.1-sol", "0.153.3", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_version_drift"


def test_nonexecutable_and_removed_programs_return_typed_startup_failure(tmp_path: Path) -> None:
    """An unusable trusted program cannot leak an OSError or its host path."""
    executable = _executable(tmp_path, "raise AssertionError('must not invoke')")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    for removed in (False, True):
        if removed:
            executable.unlink()
        else:
            executable.chmod(0o644)
        with pytest.raises(ContractError) as raised:
            asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
        assert raised.value.code == "codex_judge_start_failed"
        assert str(tmp_path) not in str(raised.value)
        assert not list(tmp_path.glob("sdk-judge-*"))


def test_invalid_version_bytes_are_a_typed_drift_blocker(tmp_path: Path) -> None:
    """Version comparison is exact bytes; incompatible output is never decoded."""
    executable = tmp_path / "invalid-version"
    executable.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.buffer.write(bytes([255]))\n")
    executable.chmod(0o755)
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_version_drift"


def test_invalid_controls_and_oversized_input_do_not_start_process(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ("name.enabled=true",))
    executable = _executable(tmp_path, "raise AssertionError('must not invoke')")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("x" * 65537, "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_input_limit"


def test_judge_identity_binds_the_exact_frozen_rubric(tmp_path: Path) -> None:
    """Equal verdicts cannot hide a change to the policy used to produce them."""
    executable = _executable(tmp_path, "print(" + repr(_events()) + ")")
    settings = CodexJudgeSettings("fixture-model", "0.153.4", ())
    first = CodexJudgeAdapter(executable, tmp_path, settings, "Rubric one")
    second = CodexJudgeAdapter(executable, tmp_path, settings, "Rubric two")
    assert first.identity != second.identity
    assert first.identity == CodexJudgeAdapter(executable, tmp_path, settings, "Rubric one").identity


def test_settings_snapshot_rejects_forgery_and_preserves_applied_identity(tmp_path: Path) -> None:
    """Reported parameters must describe the frozen arguments, not mutable caller state."""
    for model, names in ((" padded ", ()), ("model", ("docs", "docs"))):
        with pytest.raises(ValueError):
            CodexJudgeSettings(model, "0.153.4", names)
    settings = CodexJudgeSettings("fixture-model", "0.153.4", ())
    executable = _executable(tmp_path, "print(" + repr(_events()) + ")")
    adapter = CodexJudgeAdapter(executable, tmp_path, settings, "Rubric")
    object.__setattr__(settings, "model", "changed-model")
    assert adapter.identity.model_id == "fixture-model"
    assert adapter.parameters.model == "fixture-model"
    object.__setattr__(settings, "timeout_seconds", True)
    with pytest.raises(ValueError):
        CodexJudgeAdapter(executable, tmp_path, settings, "Rubric")


def test_version_failure_retains_safe_diagnostic(tmp_path: Path) -> None:
    executable = tmp_path / "bad-version"
    executable.write_text(f"#!{sys.executable}\nimport sys\nsys.stderr.write('private startup'); sys.exit(7)\n")
    executable.chmod(0o755)
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError):
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert adapter.last_failure is not None and adapter.last_failure.exit_code == 7


def test_adapter_retains_failed_invocation_diagnostic_and_cleans_scratch(tmp_path: Path) -> None:
    executable = _executable(tmp_path, "sys.stderr.write('private model failure'); sys.exit(9)")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError):
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert adapter.last_failure is not None
    assert adapter.last_failure.exit_code == 9
    assert adapter.last_failure is not None
    assert adapter.last_failure.category == "unknown_process_failure"
    assert adapter.last_observation is None
    assert not list(tmp_path.glob("sdk-judge-*"))


def test_backend_schema_rejection_remains_a_typed_unaccepted_result(tmp_path: Path) -> None:
    """Controlled proof does not assume backend schema acceptance."""
    executable = _executable(tmp_path, "sys.stderr.write('invalid schema'); sys.exit(3)")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("model", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_process_failed"
    assert adapter.last_failure is not None
    assert adapter.last_failure.category == "output_schema_rejected"
    assert adapter.last_observation is None


@pytest.mark.parametrize(
    "raw",
    [
        "not JSON",
        "[]",
        '{"type":"item.completed","item":null}',
        '{"type":"item.completed","item":{"type":"agent_message"}}',
        '{"type":"item.completed","item":{"type":"agent_message","text":7}}',
        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}})
        + '\n{"type":"turn.completed"}',
        '{"type":"turn.completed","type":"thread.started"}',
        '{"type":"unknown.tool.event"}\n' + _events(),
        _events() + '\n{"type":"thread.started"}',
    ],
)
def test_malformed_events_are_typed_protocol_blockers(tmp_path: Path, raw: str) -> None:
    """Untrusted output cannot leak parser exceptions or raw private payloads."""
    executable = _executable(tmp_path, "print(" + repr(raw) + ")")
    adapter = CodexJudgeAdapter(executable, tmp_path, CodexJudgeSettings("gpt-6.1-sol", "0.153.4", ()), "Rubric")
    with pytest.raises(ContractError) as raised:
        asyncio.run(adapter.assess("Task", "Response", (("scope", "Scope"),)))
    assert raised.value.code == "codex_judge_protocol_invalid"
    assert adapter.last_observation is None
    assert not list(tmp_path.glob("sdk-judge-*"))
