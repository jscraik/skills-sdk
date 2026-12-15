from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.receipts import parse_receipt
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import assess_scenario_quality
from skills_sdk.evaluation import quality as quality_module
from skills_sdk.models.scenario_quality import ScenarioQualityFinding, ScenarioQualityReceipt, ScenarioQualityReceiptV2
from skills_sdk.validation import validate_skill_package

REVISION = "1" * 40


def _case(case_id: str = "happy", *, category: str = "happy") -> dict[str, object]:
    return {
        "id": case_id,
        "category": category,
        "unit": "portable quality",
        "given": "A candidate has package-local scenarios.",
        "should": "Assess the definitions deterministically.",
        "realistic": True,
        "why_realistic": "Maintainers need pre-execution quality proof.",
        "prompt": "Review this bounded candidate.",
        "reproduce": "skills-sdk eval scenario-quality . --source-revision <revision>",
        "eval_modes": ["smoke", "release"],
        "deterministic_checks": {"forbidden_commands": ["rm -rf"]},
        "acceptance": [{"type": "expected_signal", "value": "bounded result"}],
    }


def _release_set(
    case_ids: list[object],
    *,
    set_id: str = "release",
    flat: bool = False,
    budget: tuple[object, object, object] = (5, 8, 10),
) -> dict[str, object]:
    selector: dict[str, object] = {
        "id": set_id,
        "minimum_scenarios": budget[0],
        "target_scenarios": budget[1],
        "maximum_scenarios": budget[2],
    }
    selector["cases" if flat else "groups"] = case_ids if flat else {"all": case_ids}
    return selector


def _skill(root: Path, payload: dict[str, object]) -> Path:
    root.mkdir()
    (root / "SKILL.md").write_text(
        f"---\nname: {root.name}\ndescription: Example skill.\n---\n",
        encoding="utf-8",
    )
    references = root / "references"
    references.mkdir()
    (references / "evals.yaml").write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return root


def test_assessment_passes_valid_neighbor_without_mutation(tmp_path: Path) -> None:
    root = _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]})
    before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
    first = assess_scenario_quality(root, source_revision=REVISION)
    second = assess_scenario_quality(root, source_revision=REVISION)
    after = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    assert first == second
    assert first.status == "pass"
    assert first.scenario_count == 1
    assert first.mutation_performed is first.network_used is first.execution_performed is False
    assert before == after
    SchemaRegistry().validate("scenario-quality.v1", first.model_dump(mode="json"))


def test_field_obligations_require_field_aware_assertions(tmp_path: Path) -> None:
    case = _case()
    case["output_contract"] = {"required_fields": ["outcome"]}
    blocked = _assess_single_case(tmp_path / "example", case)
    assert blocked.status == "blocked"
    assert [finding.code for finding in blocked.findings] == ["missing_field_assertion"]
    case["acceptance"] = [{"type": "text_field_equals", "field": "outcome", "value": "pass"}]
    assert _assess_single_case(tmp_path / "neighbor", case).status == "pass"


def _assess_single_case(root: Path, case: dict[str, object]) -> ScenarioQualityReceipt | ScenarioQualityReceiptV2:
    payload: dict[str, object] = {"schema_version": "2.0", "skill_name": root.name, "cases": [case]}
    return assess_scenario_quality(_skill(root, payload), source_revision=REVISION)


@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        (lambda payload: payload["cases"].append(_case()), "duplicate_scenario_id"),
        (lambda payload: payload["cases"][0].update({"unknown": True}), "unsupported_scenario_field"),
        (
            lambda payload: payload["cases"][0].update({"acceptance": [{"type": "unknown"}]}),
            "unsupported_acceptance_assertion",
        ),
    ],
)
def test_invalid_definition_neighbors_are_typed(
    tmp_path: Path,
    mutation: Callable[[dict[str, Any]], None],
    code: str,
) -> None:
    payload: dict[str, Any] = {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]}
    mutation(payload)
    result = assess_scenario_quality(_skill(tmp_path / "example", dict(payload)), source_revision=REVISION)
    assert result.status == "blocked"
    assert code in {finding.code for finding in result.findings}


def test_malformed_yaml_aliases_duplicate_keys_and_invalid_revision_block(tmp_path: Path) -> None:
    for name, text in (
        ("malformed", "schema_version: [unterminated\n"),
        ("duplicate", "schema_version: '2.0'\nskill_name: one\nskill_name: two\ncases: []\n"),
        ("alias", "schema_version: '2.0'\nskill_name: &name one\ncases: [*name]\n"),
    ):
        root = _skill(tmp_path / name, {"cases": [_case()]})
        (root / "references/evals.yaml").write_text(text, encoding="utf-8")
        assert assess_scenario_quality(root, source_revision=REVISION).status == "blocked"
    result = assess_scenario_quality(tmp_path / "duplicate", source_revision="invalid")
    assert result.status == "blocked"
    assert result.candidate is None
    assert result.findings[0].code == "invalid_source_revision"


def test_changed_candidate_snapshot_is_a_typed_blocker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]})

    def changed(_: Path, __: str) -> bytes:
        raise ValueError("evals_source_changed")

    monkeypatch.setattr(quality_module, "_capture_evals", changed)
    result = assess_scenario_quality(root, source_revision=REVISION)
    assert result.status == "blocked"
    assert result.findings[0].code == "evals_source_changed"


def test_capture_rejects_fifo_without_blocking(tmp_path: Path) -> None:
    root = tmp_path / "example"
    references = root / "references"
    references.mkdir(parents=True)
    os.mkfifo(references / "evals.yaml")

    with pytest.raises(ValueError, match="invalid_evals_file_type"):
        quality_module._capture_evals(root, "0" * 64)


def test_capture_reads_regular_files_until_eof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "example"
    references = root / "references"
    references.mkdir(parents=True)
    payload = b"schema_version: '2.0'\n"
    (references / "evals.yaml").write_bytes(payload)
    original_read = os.read

    def short_read(descriptor: int, size: int) -> bytes:
        return original_read(descriptor, min(size, 3))

    monkeypatch.setattr(quality_module.os, "read", short_read)
    assert quality_module._capture_evals(root, quality_module.hashlib.sha256(payload).hexdigest()) == payload


def test_validation_finding_preserves_upstream_evidence_refs(tmp_path: Path) -> None:
    root = tmp_path / "missing"
    validation = validate_skill_package(root, source_revision=REVISION)
    result = assess_scenario_quality(root, source_revision=REVISION)

    assert result.findings[0].evidence_refs == validation.findings[0].evidence_refs
    assert "blocker" not in result.model_dump(mode="json")


def test_untrusted_mapping_key_returns_a_typed_blocker_through_service_and_cli(tmp_path: Path) -> None:
    root = _skill(tmp_path / "example", {"cases": [_case()]})
    (root / "references/evals.yaml").write_text("? [a, b]\n: value\n", encoding="utf-8")

    result = assess_scenario_quality(root, source_revision=REVISION)
    assert result.status == "blocked"
    assert result.findings[0].code == "invalid_evals_yaml"
    completed = _run_quality_json(root)
    assert completed.returncode == 2, completed.stderr
    assert json.loads(completed.stdout)["findings"][0]["code"] == "invalid_evals_yaml"


def _run_quality_json(root: Path) -> subprocess.CompletedProcess[str]:
    command = ["skills-sdk", "eval", "scenario-quality", str(root), "--source-revision", REVISION, "--json", "--robot"]
    return subprocess.run(command, check=False, capture_output=True, text=True, timeout=30)


def test_assertion_payloads_are_closed_and_field_obligations_need_real_proof(tmp_path: Path) -> None:
    case = _case()
    case["output_contract"] = {"required_fields": ["outcome"]}
    case["acceptance"] = [{"type": "text_field_equals", "field": "outcome"}]
    result = _assess_single_case(tmp_path / "example", case)
    assert {finding.code for finding in result.findings} == {"invalid_acceptance_assertion", "missing_field_assertion"}

    case["acceptance"] = [{"type": "text_field_equals", "field": "outcome", "value": "pass", "unexpected": True}]
    case["output_contract"] = {"required_fields": ["outcome"], "unexpected": True}
    result = _assess_single_case(tmp_path / "neighbor", case)
    assert {finding.code for finding in result.findings} == {"invalid_acceptance_assertion", "invalid_output_contract"}


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("eval_modes", [{}], "invalid_eval_modes"),
        ("eval_modes", 42, "invalid_eval_modes"),
        ("acceptance", [{"type": []}], "unsupported_acceptance_assertion"),
        ("deterministic_checks", {"forbidden_commands": [{}]}, "missing_deterministic_checks"),
    ],
)
def test_untrusted_nested_types_return_typed_findings(tmp_path: Path, field: str, value: object, code: str) -> None:
    case = _case()
    case[field] = value
    result = assess_scenario_quality(
        _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [case]}),
        source_revision=REVISION,
    )
    assert code in {finding.code for finding in result.findings}


def test_deep_yaml_and_empty_selector_return_typed_blockers(tmp_path: Path) -> None:
    deep = _skill(tmp_path / "deep", {"cases": [_case()]})
    (deep / "references/evals.yaml").write_text("value: " + "[" * 1200 + "0" + "]" * 1200, encoding="utf-8")
    assert assess_scenario_quality(deep, source_revision=REVISION).findings[0].code == "invalid_evals_yaml"

    root = _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]})
    result = assess_scenario_quality(root, source_revision=REVISION, scenario_set_id="   ")
    assert result.status == "blocked"
    assert result.findings[0].code == "invalid_scenario_set"


def test_receipt_records_policy_and_enforces_state_scope_and_paths(tmp_path: Path) -> None:
    root = _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]})
    result = assess_scenario_quality(root, source_revision=REVISION)
    assert result.effective_policy.minimum_release_cases == 5
    assert result.effective_policy.target_release_cases == 8
    assert result.effective_policy.maximum_release_cases == 10
    _verify_invalid_receipt_variants(result.model_dump(mode="json"))
    with pytest.raises(ValidationError):
        ScenarioQualityFinding(code="invalid", message="bad", evidence_refs=("/etc/passwd",))


def _verify_invalid_receipt_variants(payload: dict[str, Any]) -> None:
    for mutation in (
        lambda item: item.update({"scenario_count": 0}),
        lambda item: item.update({"scope": "release", "scenario_set_id": None}),
        lambda item: item.update({"scope": "all", "scenario_set_id": "release"}),
    ):
        invalid = dict(payload)
        mutation(invalid)
        with pytest.raises(ValidationError):
            ScenarioQualityReceipt.model_validate(invalid)


def test_published_schema_enforces_receipt_state_invariants(tmp_path: Path) -> None:
    root = _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]})
    payload = assess_scenario_quality(root, source_revision=REVISION).model_dump(mode="json")
    schema = SchemaRegistry().load("scenario-quality.v1")
    validator = Draft202012Validator(schema)
    for field, value in {"candidate": None, "scenario_count": 0}.items():
        assert list(validator.iter_errors({**payload, field: value}))
    blocked = assess_scenario_quality(root, source_revision=REVISION, scenario_set_id="missing").model_dump(mode="json")
    blocked["findings"] = []
    assert list(validator.iter_errors(blocked))
    with pytest.raises(ValidationError):
        ScenarioQualityReceipt.model_validate(blocked)


@pytest.mark.parametrize(
    ("schema_version", "skill_name", "code"),
    [("1.0", "example", "unsupported_evals_schema"), ("2.0", "other", "skill_name_mismatch")],
)
def test_evals_identity_matches_candidate(
    tmp_path: Path,
    schema_version: str,
    skill_name: str,
    code: str,
) -> None:
    result = assess_scenario_quality(
        _skill(
            tmp_path / "example",
            {"schema_version": schema_version, "skill_name": skill_name, "cases": [_case()]},
        ),
        source_revision=REVISION,
    )
    assert code in {finding.code for finding in result.findings}


def test_cli_executes_real_json_route(tmp_path: Path) -> None:
    root = _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]})
    completed = subprocess.run(
        ["skills-sdk", "eval", "scenario-quality", str(root), "--source-revision", REVISION, "--json", "--robot"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["schema_version"] == "scenario-quality/v1"


def test_cli_human_output_prints_every_scenario_finding(tmp_path: Path) -> None:
    case = _case()
    case.pop("given")
    case.pop("should")
    root = _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [case]})
    completed = subprocess.run(
        ["skills-sdk", "eval", "scenario-quality", str(root), "--source-revision", REVISION, "--robot"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 2
    assert completed.stdout.count("missing_scenario_field") == 2


def test_cli_requires_an_eval_lane() -> None:
    completed = subprocess.run(
        ["skills-sdk", "eval"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 2
    assert "required" in completed.stderr


def test_absence_assertion_does_not_prove_required_output_field(tmp_path: Path) -> None:
    case = _case()
    case["output_contract"] = {"required_fields": ["outcome"]}
    case["acceptance"] = [{"type": "text_field_absent", "field": "outcome"}]
    result = assess_scenario_quality(
        _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [case]}),
        source_revision=REVISION,
    )
    assert "missing_field_assertion" in {finding.code for finding in result.findings}


@pytest.mark.parametrize("assertion_type", ["regex", "not_regex"])
def test_invalid_regular_expression_is_typed(tmp_path: Path, assertion_type: str) -> None:
    case = _case()
    case["acceptance"] = [{"type": assertion_type, "value": "["}]
    result = assess_scenario_quality(
        _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [case]}),
        source_revision=REVISION,
    )
    assert "invalid_acceptance_assertion" in {finding.code for finding in result.findings}


@pytest.mark.parametrize(
    ("field", "value"),
    [("name", {}), ("task", []), ("should_trigger", []), ("prepend_skill", "true"), ("claim_ids", [{}])],
)
def test_optional_case_fields_validate_their_shapes(tmp_path: Path, field: str, value: object) -> None:
    case = _case()
    case[field] = value
    result = assess_scenario_quality(
        _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [case]}),
        source_revision=REVISION,
    )
    assert "invalid_scenario_field" in {finding.code for finding in result.findings}


def test_blank_case_id_and_empty_yaml_return_typed_findings(tmp_path: Path) -> None:
    case = _case(" ")
    blank = assess_scenario_quality(
        _skill(tmp_path / "blank", {"schema_version": "2.0", "skill_name": "blank", "cases": [case]}),
        source_revision=REVISION,
    )
    assert blank.status == "blocked"
    assert "missing_scenario_field" in {finding.code for finding in blank.findings}

    empty_root = _skill(tmp_path / "empty", {"cases": [_case()]})
    (empty_root / "references/evals.yaml").write_text("# empty\n", encoding="utf-8")
    empty = assess_scenario_quality(empty_root, source_revision=REVISION)
    assert empty.status == "blocked"
    assert empty.findings[0].code == "invalid_evals_document"


def test_validation_receipt_preserves_every_upstream_finding(tmp_path: Path) -> None:
    root = tmp_path / "missing"
    validation = validate_skill_package(root, source_revision="invalid")
    result = assess_scenario_quality(root, source_revision="invalid")
    assert len(validation.findings) > 1
    assert [finding.code for finding in result.findings] == [finding.code for finding in validation.findings]


def test_scenario_quality_receipt_is_intentionally_registry_only(tmp_path: Path) -> None:
    payload = assess_scenario_quality(
        _skill(tmp_path / "example", {"schema_version": "2.0", "skill_name": "example", "cases": [_case()]}),
        source_revision=REVISION,
    ).model_dump(mode="json")
    SchemaRegistry().validate("scenario-quality.v1", payload)
    with pytest.raises(ContractError) as error:
        parse_receipt(payload)
    assert error.value.code == "unsupported_receipt_family"


def test_yaml_field_diagnostics_escape_controls_and_redact_private_text(tmp_path: Path) -> None:
    case = _case("case\x1b[31m")
    case["line\nfield"] = True
    case["api_key=private-value"] = True
    payload = {"schema_version": "2.0", "skill_name": "example", "top\u202efield": True, "cases": [case]}
    result = assess_scenario_quality(_skill(tmp_path / "example", dict(payload)), source_revision=REVISION)
    messages = "\n".join(item.message for item in result.findings)
    _assert_safe_messages(messages, ("\x1b", "\u202e", "private-value"))
    assert json.dumps(r"line\x0afield") in messages
    assert json.dumps(r"top\u202efield") in messages
    assert json.dumps("<redacted identifier>") in messages
    unsupported = _finding_by_code(result, "unsupported_scenario_field")
    assert unsupported.case_id is None


def _assert_safe_messages(messages: str, private: tuple[str, ...]) -> None:
    for value in private:
        assert value not in messages


def _finding_by_code(result: ScenarioQualityReceipt | ScenarioQualityReceiptV2, code: str) -> ScenarioQualityFinding:
    return next(item for item in result.findings if item.code == code)
