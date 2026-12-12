"""Selected-case result obligations through the public supplied-provider API."""

from pathlib import Path

import pytest
import yaml
from test_selected_case_evaluation import _release_case, _run_supplied_output, _skill, _write_evals

from skills_sdk.core.errors import ContractError

_EXCLUDE = {"type": "not_contains", "value": "placeholder"}
_TITLE = {"type": "contains", "value": "review note"}
_ACTION = {"type": "contains", "value": "restore index"}
_JUDGE = {"type": "expected_signal", "value": "Review is actionable."}


def _package(root: Path, assertions: list[dict[str, str]], **fields: object) -> Path:
    package = _skill(root / "simplify")
    path = package / "references" / "evals.yaml"
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    payload["cases"][0].update(acceptance=assertions, **fields)
    _write_evals(path, payload)
    return package


@pytest.mark.parametrize("kind", ["not_contains", "must_not"])
def test_exclusions_need_a_declared_control(tmp_path: Path, kind: str) -> None:
    package = _package(tmp_path, [{"type": kind, "value": "placeholder"}])
    with pytest.raises(ContractError, match="missing_positive_assertion"):
        _release_case(package)


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("", "fail"),
        (" \n", "fail"),
        ("heading", "fail"),
        ("review note", "fail"),
        ("Review note: restore index", "pass"),
        ("review note: restore index placeholder", "fail"),
    ],
)
def test_optimistic_judge_cannot_supply_missing_results(tmp_path: Path, text: str, status: str) -> None:
    definition = _release_case(_package(tmp_path, [_JUDGE, _TITLE, _ACTION, _EXCLUDE]))
    receipt, _ = _run_supplied_output(definition, text)
    assert receipt.status == status
    assert receipt.candidate == definition.scenario_set.candidate


@pytest.mark.parametrize("text", ["", " \t\n"])
def test_blank_semantic_result_fails_even_with_positive_judgment(tmp_path: Path, text: str) -> None:
    definition = _release_case(_package(tmp_path, [_JUDGE]))
    receipt, _ = _run_supplied_output(definition, text)
    assert receipt.status == "fail"


@pytest.mark.parametrize(
    ("outcome", "text", "status"),
    [
        ("diagnostic", "", "pass"),
        ("diagnostic", "placeholder", "fail"),
        ("silence", "", "pass"),
        ("silence", "no change", "fail"),
        ("silence", " ", "fail"),
    ],
)
def test_limited_controls(tmp_path: Path, outcome: str, text: str, status: str) -> None:
    definition = _release_case(_package(tmp_path, [_EXCLUDE], expected_outcome=outcome))
    receipt, _ = _run_supplied_output(definition, text)
    assert receipt.status == status
    assert definition.scenario_set.cases[0].expected_signals[0].startswith(outcome)


@pytest.mark.parametrize("phrase", ["No change required", "I decline"])
def test_explicit_abstention_text(tmp_path: Path, phrase: str) -> None:
    definition = _release_case(_package(tmp_path, [{"type": "contains", "value": phrase}]))
    assert _run_supplied_output(definition, phrase)[0].status == "pass"
    assert _run_supplied_output(definition, "")[0].status == "fail"


@pytest.mark.parametrize(
    ("outcome", "checks"),
    [
        ("silence", [_TITLE]),
        ("silence", [_JUDGE]),
        ("unknown", [_TITLE]),
        ("text", [_TITLE, {"type": "must_not", "value": "NOTE"}]),
        ("text", [{"type": "contains", "value": "Run RM -RF"}]),
    ],
)
def test_impossible_or_unknown_outcome_blocks_loading(tmp_path: Path, outcome: str, checks: list) -> None:
    with pytest.raises(ContractError, match="invalid_selected_outcome"):
        _release_case(_package(tmp_path, checks, expected_outcome=outcome))


@pytest.mark.parametrize("kind", ["diagnostic", "silence"])
def test_control_cannot_reuse_a_positive_definition(tmp_path: Path, kind: str) -> None:
    checks = [_EXCLUDE]
    package = _package(tmp_path, checks, expected_outcome=kind)
    first = _release_case(package)
    path = package / "references" / "evals.yaml"
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    payload["cases"][0].update(acceptance=[_TITLE, _EXCLUDE], expected_outcome="text")
    _write_evals(path, payload)
    second = _release_case(package)
    assert first.check_contract_sha256 != second.check_contract_sha256
    assert first.scenario_set.candidate != second.scenario_set.candidate
    assert _run_supplied_output(second, "")[0].status == "fail"


def test_control_checks_differ_even_when_the_only_exclusion_is_identical(tmp_path: Path) -> None:
    package = _package(tmp_path, [_EXCLUDE], expected_outcome="diagnostic")
    diagnostic = _release_case(package)
    path = package / "references" / "evals.yaml"
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    payload["cases"][0]["expected_outcome"] = "silence"
    _write_evals(path, payload)
    silence = _release_case(package)
    assert diagnostic.check_contract_sha256 != silence.check_contract_sha256
    assert diagnostic.assertion_contract_sha256 == silence.assertion_contract_sha256
    assert _run_supplied_output(silence, "heading")[0].status == "fail"


@pytest.mark.parametrize("outcome", ["text", "diagnostic", "silence"])
def test_control_does_not_enable_structured_output(tmp_path: Path, outcome: str) -> None:
    package = _package(
        tmp_path,
        [_TITLE] if outcome == "text" else [_EXCLUDE],
        expected_outcome=outcome,
        output_contract={"required_fields": ["summary"]},
    )
    with pytest.raises(ContractError, match="unsupported_output_contract"):
        _release_case(package)


def test_phrase_only_checks_presence(tmp_path: Path) -> None:
    definition = _release_case(_package(tmp_path, [_TITLE]))
    result, _ = _run_supplied_output(definition, "review note")
    assert result.status == "pass"
    assert definition.semantic_signal_ids == ()
    assert definition.deterministic_assertions == (("acceptance-1", "contains", "review note"),)


def test_negative_diagnostic_still_checks_forbidden_commands(tmp_path: Path) -> None:
    definition = _release_case(_package(tmp_path, [_EXCLUDE], expected_outcome="diagnostic"))
    receipt, _ = _run_supplied_output(definition, "RM -RF")
    assert receipt.status == "fail"
    assert receipt.case_results[0].forbidden_commands_observed == ("rm -rf",)


def test_missing_action_is_identified_separately_from_the_judgment(tmp_path: Path) -> None:
    definition = _release_case(_package(tmp_path, [_JUDGE, _TITLE, _ACTION, _EXCLUDE]))
    receipt, _ = _run_supplied_output(definition, "Review note")
    assert receipt.status == "fail"
    assert receipt.case_results[0].missing_signals == ("acceptance-3",)
