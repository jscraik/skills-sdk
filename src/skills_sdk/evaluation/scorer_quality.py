"""Read-only quality checks for a candidate's declared scorer metadata."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import yaml

from skills_sdk.evaluation.quality import _TOP_FIELDS
from skills_sdk.evaluation.scorer_artifacts import read_candidate_artifact
from skills_sdk.evaluation.scorer_probes import _finding, _number, _probe_findings, _text
from skills_sdk.models.scenario_quality import ScenarioQualityFinding
from skills_sdk.models.scorer_quality import ScorerJudgeParameters, ScorerQualityReceipt
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.validation import validate_skill_package
from skills_sdk.validation.yaml_cache import load_closed_yaml

_EVALS = "references/evals.yaml"
_SCORER_TYPES = {"deterministic", "llm_judge", "hybrid", "external_tessl"}
_JUDGE_TYPES = _SCORER_TYPES - {"deterministic"}
_SCOPES = {"span", "trace", "suite"}
_FIELDS = {
    "schema_version",
    "scorer_id",
    "scorer_type",
    "scope",
    "scorer_version_or_digest",
    "pass_threshold",
    "deterministic_checks_first",
    "parameters",
    "rationale_audit",
    "bias_probes",
    "segmentation_fields",
    "calibration_cases",
}


def _strict_metadata(metadata: Mapping[object, object], *, native: bool = False) -> list[ScenarioQualityFinding]:
    findings = _metadata_header_findings(metadata, native)
    findings.extend(_scoring_policy_findings(metadata))
    findings.extend(_judge_findings(metadata, metadata.get("scorer_type"), native=native))
    findings.extend(_probe_findings(metadata))
    return findings


def _metadata_header_findings(metadata: Mapping[object, object], native: bool) -> list[ScenarioQualityFinding]:
    findings = []
    if set(metadata) - _FIELDS:
        findings.append(_finding("unknown_scorer_field", "scorer_quality contains unsupported fields"))
    schema = "skills-sdk.native-scorer-quality.v1" if native else "skills-sdk.scorer-quality.v1"
    if metadata.get("schema_version") != schema:
        findings.append(_finding("invalid_scorer_schema", "scorer_quality schema_version is unsupported"))
    findings.extend(_scorer_identity_findings(metadata))
    return findings


def _scorer_identity_findings(metadata: Mapping[object, object]) -> list[ScenarioQualityFinding]:
    return [
        _finding(f"invalid_{field}", f"{field} must be non-empty text")
        for field in ("scorer_id", "scorer_version_or_digest")
        if not _text(metadata.get(field))
    ]


def _recognized(value: object, options: set[str]) -> bool:
    return isinstance(value, str) and value in options


def _scoring_policy_findings(metadata: Mapping[object, object]) -> list[ScenarioQualityFinding]:
    findings = []
    if not _recognized(metadata.get("scorer_type"), _SCORER_TYPES):
        findings.append(_finding("invalid_scorer_type", "scorer_type is unsupported"))
    if not _recognized(metadata.get("scope"), _SCOPES):
        findings.append(_finding("invalid_scorer_scope", "scope is unsupported"))
    if _pass_threshold(metadata) is None:
        findings.append(_finding("invalid_pass_threshold", "pass_threshold must be a number in (0, 1]"))
    if metadata.get("deterministic_checks_first") is not True:
        findings.append(_finding("deterministic_checks_first", "deterministic checks must run first"))
    return findings


def _pass_threshold(metadata: Mapping[object, object]) -> float | None:
    threshold = _number(metadata.get("pass_threshold"))
    return threshold if threshold is not None and 0 < threshold <= 1 else None


def _valid_parameters(value: object) -> bool:
    if not isinstance(value, Mapping) or set(value) != {"model", "temperature", "trial_count"}:
        return False
    return (
        _text(value.get("model"))
        and _number(value.get("temperature")) is not None
        and _integer_at_least(value.get("trial_count"), 1)
    )


def _integer_at_least(value: object, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _declared_parameters(value: object) -> ScorerJudgeParameters | None:
    if not _valid_parameters(value) or not isinstance(value, Mapping):
        return None
    return ScorerJudgeParameters(
        model=cast(str, value["model"]),
        temperature=cast(float, _number(value["temperature"])),
        trial_count=cast(int, value["trial_count"]),
    )


def _valid_rationale(value: object) -> bool:
    return (
        isinstance(value, Mapping)
        and set(value) == {"required", "sampled_count"}
        and isinstance(value.get("required"), bool)
        and _integer_at_least(value.get("sampled_count"), 0)
    )


def _judge_findings(
    metadata: Mapping[object, object], scorer_type: object, *, native: bool = False
) -> list[ScenarioQualityFinding]:
    judge = _recognized(scorer_type, _JUDGE_TYPES)
    findings: list[ScenarioQualityFinding] = []
    if _invalid_parameters(metadata.get("parameters"), judge, native):
        findings.append(
            _finding("judge_parameters_versioned", "judge parameters must match the declared parameter family")
        )
    findings.extend(_rationale_findings(metadata.get("rationale_audit"), judge))
    return findings


def _invalid_parameters(parameters: object, judge: bool, native: bool) -> bool:
    if native:
        return _native_parameters(parameters) is None
    return (parameters is not None or judge) and not _valid_parameters(parameters)


def _rationale_findings(rationale: object, judge: bool) -> list[ScenarioQualityFinding]:
    findings = []
    if (rationale is not None or judge) and not _valid_rationale(rationale):
        findings.append(_finding("invalid_rationale_audit", "rationale audit has invalid fields or types"))
    if judge:
        findings.extend(_required_rationale(rationale))
    return findings


def _required_rationale(value: object) -> list[ScenarioQualityFinding]:
    rationale = value if isinstance(value, Mapping) else {}
    findings = []
    if rationale.get("required") is not True:
        findings.append(_finding("rationale_audit_required", "judge rationale audit must be required"))
    if not _integer_at_least(rationale.get("sampled_count"), 3):
        findings.append(_finding("rationale_audit_sampled", "judge rationale audit needs at least three samples"))
    return findings


def assess_scorer_quality(package_root: Path, *, source_revision: str) -> ScorerQualityReceipt:
    """Assess legacy scorer declarations without native interpretation."""
    return _assess_scorer_quality(package_root, source_revision=source_revision)


def _native_parameters(value: object) -> object:
    from skills_sdk.models.native_judge import CodexNativeJudgeParameters

    try:
        return CodexNativeJudgeParameters.model_validate(value)
    except (TypeError, ValueError):
        return None


def _assess_scorer_quality(package_root: Path, *, source_revision: str, native: bool = False) -> ScorerQualityReceipt:
    """Assess declarations without claiming the held-out calibration ran here."""
    validation = validate_skill_package(package_root, source_revision=source_revision)
    findings = _validation_blockers(validation)
    metadata = _scorer_metadata(package_root, validation, findings, native=native)
    fields = _scorer_receipt_fields(validation, metadata, findings)
    if native:
        return _make_native_receipt(fields, metadata)
    fields["parameters"] = _declared_parameters(metadata.get("parameters"))
    return ScorerQualityReceipt.model_validate(fields)


def _validation_blockers(validation: SkillPackageValidation) -> list[ScenarioQualityFinding]:
    return [
        ScenarioQualityFinding(code=item.code, message=item.message, evidence_refs=item.evidence_refs)
        for item in validation.findings
        if item.severity == "blocker"
    ]


def _scorer_metadata(
    root: Path, validation: SkillPackageValidation, findings: list[ScenarioQualityFinding], *, native: bool
) -> Mapping[object, object]:
    if validation.status != "pass":
        return {}
    try:
        raw = read_candidate_artifact(root, validation, _EVALS)
        payload = load_closed_yaml(raw.decode("utf-8"))
        return _check_scorer_document(payload, validation, findings, native=native)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        findings.append(_finding("invalid_evals_yaml", f"cannot safely load scorer metadata: {type(exc).__name__}"))
    return {}


def _check_scorer_document(
    payload: object, validation: SkillPackageValidation, findings: list[ScenarioQualityFinding], *, native: bool
) -> Mapping[object, object]:
    if isinstance(payload, Mapping):
        _check_scorer_document_header(payload, validation, findings)
        metadata = payload.get("scorer_quality")
        if isinstance(metadata, Mapping):
            return _check_scorer_metadata(metadata, findings, native=native)
    findings.append(_finding("scorer_quality_declared", "references/evals.yaml must declare scorer_quality"))
    return {}


def _check_scorer_metadata(
    metadata: Mapping[object, object], findings: list[ScenarioQualityFinding], *, native: bool
) -> Mapping[object, object]:
    try:
        findings.extend(_strict_metadata(metadata, native=native))
    except ValueError as exc:
        findings.append(_finding("invalid_evals_yaml", f"cannot safely load scorer metadata: {type(exc).__name__}"))
    return metadata


def _check_scorer_document_header(
    payload: Mapping[object, object], validation: SkillPackageValidation, findings: list[ScenarioQualityFinding]
) -> None:
    if set(payload) - _TOP_FIELDS:
        findings.append(_finding("unsupported_evals_field", "evals.yaml has unsupported fields"))
    if payload.get("schema_version") != "2.0":
        findings.append(_finding("unsupported_evals_schema", "evals.yaml schema_version must be 2.0"))
    if validation.candidate is not None and payload.get("skill_name") != validation.candidate.package_id:
        findings.append(_finding("skill_name_mismatch", "evals.yaml skill_name must match the candidate"))


def _scorer_receipt_fields(
    validation: SkillPackageValidation, metadata: Mapping[object, object], findings: list[ScenarioQualityFinding]
) -> dict[str, object]:
    cases = metadata.get("calibration_cases")
    return {
        "candidate": validation.candidate,
        "status": "blocked" if findings else "pass",
        "scorer_id": str(metadata.get("scorer_id") or ""),
        "scorer_version_or_digest": str(metadata.get("scorer_version_or_digest") or ""),
        "pass_threshold": _pass_threshold(metadata),
        "calibration_probe_count": len(cases) if isinstance(cases, list) else 0,
        "findings": tuple(findings),
    }


def _make_native_receipt(fields: dict[str, object], metadata: Mapping[object, object]) -> ScorerQualityReceipt:
    from skills_sdk.models.native_quality import NativeScorerQualityReceipt

    cases = _calibration_mappings(metadata.get("calibration_cases"))
    native = {
        "calibration_probe_ids": _native_probe_ids(cases),
        "calibration_expected_labels": _native_expected_labels(cases),
        "scorer_type": _native_scorer_type(metadata.get("scorer_type")),
        "parameters": _native_parameters(metadata.get("parameters")),
    }
    return NativeScorerQualityReceipt.model_validate(fields | native)


def _calibration_mappings(cases: object) -> tuple[Mapping[object, object], ...]:
    if not isinstance(cases, list):
        return ()
    return tuple(case for case in cases if isinstance(case, Mapping))


def _native_probe_ids(cases: tuple[Mapping[object, object], ...]) -> tuple[object, ...]:
    return tuple(case["id"] for case in cases if _text(case.get("id")))


def _native_expected_labels(cases: tuple[Mapping[object, object], ...]) -> tuple[str, ...]:
    return tuple("pass" if case.get("probe_type") == "obvious_correct" else "fail" for case in cases)


def _native_scorer_type(value: object) -> object:
    if not _recognized(value, _SCORER_TYPES):
        return None
    return "external" if value == "external_tessl" else value
