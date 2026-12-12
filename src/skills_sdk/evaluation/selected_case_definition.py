"""Candidate-bound loading and validation of selected evaluation cases."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import TypeAdapter, ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.quality import _capture_evals
from skills_sdk.evaluation.selected_case_checks import (
    _DETERMINISTIC_ASSERTIONS,
    _SEMANTIC_ASSERTIONS,
    _assertion_signals,
    _category,
    _check_contract_digest,
    _nonempty_text,
    _public_identity,
)
from skills_sdk.evaluation.selected_case_checks import (
    SemanticAssertion as SemanticAssertion,
)
from skills_sdk.evaluation.selected_case_checks import (
    _contract_error as _contract_error,
)
from skills_sdk.models.evaluation import ScorerProfile
from skills_sdk.models.evaluation_v2 import ScenarioCaseV2, ScenarioSetV2
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageManifestFile
from skills_sdk.models.risk import SkillPackageValidation
from skills_sdk.models.safety import _public_text_is_redaction_safe
from skills_sdk.providers import (
    DEFAULT_PROVIDER_CALL_LIMITS,
)
from skills_sdk.validation import validate_skill_package
from skills_sdk.validation.yaml_cache import load_closed_yaml

EvaluationMode = Literal["smoke", "release"]
_SUPPORTED_MODES = {"smoke", "release"}
_EXECUTION_ID_PATTERN = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
_MAX_DETERMINISTIC_PATTERNS = 128
_MAX_DETERMINISTIC_PATTERN_BYTES = 16_384


@dataclass(frozen=True, slots=True)
class SelectedCaseDefinition:
    """Validated package-local inputs for one selected behavioral case."""

    scenario_set: ScenarioSetV2
    scorer: ScorerProfile
    semantic_assertions: tuple[SemanticAssertion, ...]
    deterministic_assertions: tuple[tuple[str, str, str], ...]
    _package_root: Path
    _source_revision: str
    _mode: EvaluationMode

    @property
    def semantic_signal_ids(self) -> tuple[str, ...]:
        """Return the declared semantic signal identifiers in stable order."""
        return tuple(item[0] for item in self.semantic_assertions)

    @property
    def assertion_contract_sha256(self) -> str:
        """Return the digest binding the normalized semantic assertions."""
        payload = [
            {"id": item[0], "type": item[1], "all_of": item[2], "any_of": item[3]} for item in self.semantic_assertions
        ]
        return canonical_json_sha256(payload)

    @property
    def check_contract_sha256(self) -> str:
        """Bind semantic and deterministic checks without changing judge evidence v1."""
        return _check_contract_digest(self)


def _evals_digest(validation_files: tuple[PackageManifestFile, ...]) -> str:
    """Return the validated digest for the package evaluation definitions."""
    for item in validation_files:
        if item.path == "references/evals.yaml":
            return item.sha256
    raise _contract_error("missing_eval_definitions", "package does not contain references/evals.yaml")


def _load_cases(package_root: Path, expected_sha256: str, package_id: str) -> list[object]:
    """Load candidate-bound cases from the validated evaluation document."""
    try:
        payload = load_closed_yaml(_capture_evals(package_root, expected_sha256).decode("utf-8"))
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise _contract_error("invalid_eval_definitions", "package eval definitions could not be loaded") from exc
    return _definition_cases(payload, package_id)


def _definition_cases(payload: object, package_id: str) -> list[object]:
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise _contract_error("invalid_eval_definitions", "package eval definitions require a cases list")
    if payload.get("schema_version") != "2.0":
        raise _contract_error("unsupported_evals_schema", "package eval definitions require schema_version 2.0")
    if payload.get("skill_name") != package_id:
        raise _contract_error("skill_name_mismatch", "package eval definitions must match the candidate")
    return cast(list[object], payload["cases"])


def _case_supports_mode(case: dict[str, object], mode: EvaluationMode) -> bool:
    modes = case.get("eval_modes")
    return _valid_modes(modes) and mode in cast(list[str], modes)


def _selected_case(cases: list[object], case_id: str, mode: EvaluationMode) -> dict[str, object]:
    """Select exactly one case that declares the requested evaluation mode."""
    matches = _matching_cases(cases, case_id)
    if len(matches) != 1:
        raise _contract_error("selected_case_not_found", "selected case must exist exactly once")
    case = cast(dict[str, object], matches[0])
    if not _case_supports_mode(case, mode):
        raise _contract_error("selected_case_mode_mismatch", "selected case does not declare the requested mode")
    return case


def _matching_cases(cases: list[object], case_id: str) -> list[object]:
    return [item for item in cases if isinstance(item, dict) and item.get("id") == case_id]


def _supported_mode(value: object) -> bool:
    return isinstance(value, str) and value in _SUPPORTED_MODES


def _valid_modes(modes: object) -> bool:
    return isinstance(modes, list) and all(map(_supported_mode, modes)) and len(modes) == len(set(modes))


def _deterministic_patterns_are_bounded(
    assertions: tuple[tuple[str, str, str], ...], commands: tuple[str, ...]
) -> bool:
    """Bound repeated scans over a provider output for one selected case."""
    patterns = (*(item[2] for item in assertions), *commands)
    try:
        pattern_bytes = sum(len(pattern.encode("utf-8")) for pattern in patterns)
    except UnicodeError:
        return False
    return len(patterns) <= _MAX_DETERMINISTIC_PATTERNS and pattern_bytes <= _MAX_DETERMINISTIC_PATTERN_BYTES


def load_selected_case(
    package_root: Path,
    *,
    source_revision: str,
    case_id: str,
    mode: EvaluationMode,
) -> SelectedCaseDefinition:
    """Load one validated package-local eval case without executing it."""
    mode, case_id = _normalize_selection(mode, case_id)
    validation = validate_skill_package(package_root, source_revision=source_revision)
    return _definition_from_validation(validation, package_root, source_revision, case_id, mode)


def _definition_from_validation(
    validation: SkillPackageValidation, root: Path, revision: str, case_id: str, mode: EvaluationMode
) -> SelectedCaseDefinition:
    candidate = _validated_candidate(validation)
    cases = _load_cases(root, _evals_digest(validation.files), candidate.package_id)
    selected, semantic, deterministic = _build_selected(_selected_case(cases, case_id, mode), case_id)
    scenario_set = _build_scenario_set(candidate, selected, mode)
    scorer = _selected_scorer(candidate)
    return SelectedCaseDefinition(scenario_set, scorer, semantic, deterministic, root.resolve(), revision, mode)


def _normalize_selection(mode: str, case_id: str) -> tuple[EvaluationMode, str]:
    if not isinstance(mode, str) or str.__str__(mode) not in _SUPPORTED_MODES:
        raise _contract_error("invalid_selected_case", "selected case mode is unsupported")
    if not isinstance(case_id, str):
        raise _contract_error("invalid_selected_case", "selected case id must use provider execution id syntax")
    return cast(EvaluationMode, str.__str__(mode)), str.__str__(case_id)


def _validated_candidate(validation: SkillPackageValidation) -> PackageCandidateIdentity:
    if validation.status != "pass" or validation.candidate is None:
        raise _contract_error("package_validation_blocked", "selected-case evaluation requires a valid package")
    if not _public_identity(validation.candidate.package_id):
        raise _contract_error("invalid_selected_case", "candidate package id must not contain private values")
    return validation.candidate


def _forbidden_commands(case: dict[str, object]) -> tuple[str, ...]:
    raw_checks = case.get("deterministic_checks")
    if not isinstance(raw_checks, dict):
        raise _contract_error("invalid_selected_case", "deterministic_checks must be a mapping")
    raw_forbidden = raw_checks.get("forbidden_commands")
    if not isinstance(raw_forbidden, list) or not all(map(_nonempty_text, raw_forbidden)):
        raise _contract_error("invalid_selected_case", "forbidden_commands must be a list of non-empty text")
    return _validated_commands(raw_forbidden)


def _validated_commands(commands: list[str]) -> tuple[str, ...]:
    if not all(map(_public_identity, commands)):
        raise _contract_error("invalid_selected_case", "forbidden_commands must not contain private values")
    if any(item != item.strip() for item in commands):
        raise _contract_error("invalid_selected_case", "forbidden_commands must preserve exact text")
    return tuple(commands)


def _checked_prompt(case: dict[str, object]) -> str:
    prompt = case.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise _contract_error("invalid_selected_case", "selected case requires a prompt")
    if prompt != prompt.strip():
        raise _contract_error("invalid_selected_case", "selected case prompt must preserve exact text")
    try:
        prompt.encode("utf-8")
    except UnicodeError:
        raise _contract_error("invalid_selected_case", "selected case prompt must be valid UTF-8") from None
    _verify_prompt_bytes(prompt)
    return prompt


def _verify_prompt_bytes(prompt: str) -> None:
    prompt_bytes = len(json.dumps({"prompt": prompt}, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    if prompt_bytes > DEFAULT_PROVIDER_CALL_LIMITS.input_bytes:
        raise _contract_error("invalid_selected_case", "selected case prompt exceeds provider input limit")


def _verify_case_id(case_id: str) -> None:
    if _EXECUTION_ID_PATTERN.fullmatch(case_id) is None:
        raise _contract_error("invalid_selected_case", "selected case id must use provider execution id syntax")
    if not _public_identity(case_id):
        raise _contract_error("invalid_selected_case", "selected case id must not contain private values")


def _build_selected(
    case: dict[str, object], case_id: str
) -> tuple[ScenarioCaseV2, tuple[SemanticAssertion, ...], tuple[tuple[str, str, str], ...]]:
    _require_unstructured(case)
    semantic, deterministic = _assertion_signals(case)
    forbidden = _forbidden_commands(case)
    if not _deterministic_patterns_are_bounded(deterministic, forbidden):
        raise _contract_error("invalid_selected_case", "selected case deterministic checks exceed limits")
    deterministic = _outcome_checks(case.get("expected_outcome", "text"), semantic, deterministic, forbidden)
    prompt = _checked_prompt(case)
    _verify_case_id(case_id)
    scenario = _scenario_case(case, case_id, prompt, forbidden, _signal_ids(semantic, deterministic))
    return scenario, semantic, deterministic


def _require_unstructured(case: dict[str, object]) -> None:
    if case.get("output_contract") is not None:
        raise _contract_error(
            "unsupported_output_contract", "selected-case execution cannot prove structured output fields"
        )


def _outcome_checks(
    outcome: object,
    semantic: tuple[SemanticAssertion, ...],
    checks: tuple[tuple[str, str, str], ...],
    forbidden: tuple[str, ...],
) -> tuple[tuple[str, str, str], ...]:
    required, excluded = _literal_terms(checks)
    _reject_conflicts(required, (*excluded, *map(str.casefold, forbidden)))
    positive = bool(required or semantic)
    if outcome == "text":
        _require_positive(positive)
        return checks
    return _control_checks(outcome, checks, positive)


def _literal_terms(checks: tuple[tuple[str, str, str], ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    required = tuple(value.casefold() for _, kind, value in checks if kind == "contains")
    excluded = tuple(value.casefold() for _, kind, value in checks if kind != "contains")
    return required, excluded


def _require_positive(positive: bool) -> None:
    if not positive:
        raise _contract_error("missing_positive_assertion", "text requires a positive assertion")


def _control_checks(
    outcome: object, checks: tuple[tuple[str, str, str], ...], positive: bool
) -> tuple[tuple[str, str, str], ...]:
    if outcome not in ("diagnostic", "silence") or positive:
        raise _contract_error("invalid_selected_outcome", "controls allow only exclusions")
    if outcome == "silence":
        return (("silence", "silence", "empty"), *checks)
    return tuple((f"diagnostic-{signal}", kind, value) for signal, kind, value in checks)


def _reject_conflicts(required: tuple[str, ...], excluded: tuple[str, ...]) -> None:
    if any(term in phrase for phrase in required for term in excluded):
        raise _contract_error("invalid_selected_outcome", "required text contains excluded text")


def _signal_ids(
    semantic: tuple[SemanticAssertion, ...], deterministic: tuple[tuple[str, str, str], ...]
) -> tuple[str, ...]:
    return tuple(item[0] for item in semantic) + tuple(item[0] for item in deterministic)


def _scenario_case(
    case: dict[str, object], case_id: str, prompt: str, forbidden: tuple[str, ...], signals: tuple[str, ...]
) -> ScenarioCaseV2:
    return ScenarioCaseV2(
        case_id=case_id,
        category=_category(case.get("category")),
        prompt=prompt,
        expected_signals=signals,
        forbidden_commands=forbidden,
        oracle="expected_signal",
    )


def _build_scenario_set(
    candidate: PackageCandidateIdentity, case: ScenarioCaseV2, mode: EvaluationMode
) -> ScenarioSetV2:
    scenario_set_id = f"{candidate.package_id}-{case.case_id}-{mode}"
    if not _public_identity(scenario_set_id):
        raise _contract_error("invalid_selected_case", "composed scenario set id must not contain private values")
    return ScenarioSetV2(candidate=candidate, scenario_set_id=scenario_set_id, release=False, cases=(case,))


def _selected_scorer(candidate: PackageCandidateIdentity) -> ScorerProfile:
    return ScorerProfile(
        candidate=candidate,
        scorer_id="selected-case-deterministic-v1",
        scorer_type="deterministic",
        version_or_digest="selected-case-v1",
        pass_threshold=1.0,
        deterministic_checks_first=True,
        calibration_required=False,
    )


_DEFINITION_ERRORS = (
    AttributeError,
    TypeError,
    ValueError,
    OSError,
    RuntimeError,
    ContractError,
    ValidationError,
    PydanticSerializationError,
)


def _revalidate_definition(definition: SelectedCaseDefinition) -> SelectedCaseDefinition:
    """Revalidate a selected-case definition at the execution boundary."""
    try:
        return _reload_checked_definition(definition)
    except _DEFINITION_ERRORS:
        raise _contract_error(
            "invalid_selected_case_definition", "selected-case definition failed revalidation"
        ) from None


def _reload_checked_definition(definition: SelectedCaseDefinition) -> SelectedCaseDefinition:
    scenario_set = ScenarioSetV2.model_validate(definition.scenario_set.model_dump(mode="json"))
    scorer = ScorerProfile.model_validate(definition.scorer.model_dump(mode="json"))
    semantic = TypeAdapter(tuple[SemanticAssertion, ...]).validate_python(definition.semantic_assertions)
    deterministic = TypeAdapter(tuple[tuple[str, str, str], ...]).validate_python(definition.deterministic_assertions)
    case = _case_from_projection(scenario_set, scorer)
    _check_signal_projection(case, semantic, deterministic)
    _check_projection_privacy(scenario_set, case)
    reloaded = _reload_source(definition, case.case_id)
    if (scenario_set, scorer, semantic, deterministic) != _definition_projection(reloaded):
        raise ValueError("selected case no longer matches its loaded source")
    return reloaded


def _reload_source(definition: SelectedCaseDefinition, case_id: str) -> SelectedCaseDefinition:
    return load_selected_case(
        definition._package_root, source_revision=definition._source_revision, case_id=case_id, mode=definition._mode
    )


def _definition_projection(definition: SelectedCaseDefinition) -> tuple[object, ...]:
    return (
        definition.scenario_set,
        definition.scorer,
        definition.semantic_assertions,
        definition.deterministic_assertions,
    )


def _case_from_projection(scenario_set: ScenarioSetV2, scorer: ScorerProfile) -> ScenarioCaseV2:
    if len(scenario_set.cases) != 1 or scorer.candidate != scenario_set.candidate:
        raise ValueError("selected case must have one matching candidate")
    if scorer != _selected_scorer(scenario_set.candidate):
        raise ValueError("selected case scorer contract does not match the loaded route")
    return scenario_set.cases[0]


def _check_signal_projection(
    case: ScenarioCaseV2, semantic: tuple[SemanticAssertion, ...], deterministic: tuple[tuple[str, str, str], ...]
) -> None:
    signal_ids = _signal_ids(semantic, deterministic)
    if case.expected_signals != signal_ids or case.oracle != "expected_signal":
        raise ValueError("selected case assertion projection does not match its scenario")
    if len(signal_ids) != len(set(signal_ids)):
        raise ValueError("selected case projected signal ids must be unique")
    _check_semantic_projection(semantic)
    _check_deterministic_projection(deterministic, case.forbidden_commands)


def _check_semantic_projection(assertions: tuple[SemanticAssertion, ...]) -> None:
    if any(item[1] not in _SEMANTIC_ASSERTIONS for item in assertions):
        raise ValueError("selected case semantic assertion type is unsupported")
    if not all(map(_valid_semantic_operands, assertions)):
        raise ValueError("selected case semantic assertion operands are invalid")


def _valid_semantic_operands(assertion: SemanticAssertion) -> bool:
    _, assertion_type, all_of, any_of = assertion
    terms = (*all_of, *any_of)
    return (
        bool(terms)
        and all(map(_nonempty_text, terms))
        and (assertion_type == "semantic_requirements" or (len(all_of) == 1 and not any_of))
    )


def _check_deterministic_projection(assertions: tuple[tuple[str, str, str], ...], forbidden: tuple[str, ...]) -> None:
    if not _deterministic_types_supported(assertions):
        raise ValueError("selected case deterministic assertion type is unsupported")
    if any(not item[2].strip() for item in assertions):
        raise ValueError("selected case deterministic assertion operand must not be empty")
    patterns = _literal_patterns(assertions)
    if not _deterministic_patterns_are_bounded(patterns, forbidden):
        raise ValueError("selected case deterministic checks exceed limits")


def _literal_patterns(assertions: tuple[tuple[str, str, str], ...]) -> tuple[tuple[str, str, str], ...]:
    return tuple(item for item in assertions if item[1] != "silence")


def _deterministic_types_supported(assertions: tuple[tuple[str, str, str], ...]) -> bool:
    return all(item[1] in _DETERMINISTIC_ASSERTIONS or item[1] == "silence" for item in assertions)


def _check_projection_privacy(scenario_set: ScenarioSetV2, case: ScenarioCaseV2) -> None:
    public_values = (
        scenario_set.candidate.package_id,
        scenario_set.scenario_set_id,
        case.case_id,
        *case.forbidden_commands,
        *case.expected_signals,
    )
    if not all(map(_public_text_is_redaction_safe, public_values)):
        raise ValueError("selected case projected fields contain private values")
