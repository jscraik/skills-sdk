"""Read-only assessment of candidate-bound held-out scorer artifacts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast

from skills_sdk.evaluation.calibration_artifacts import (
    _finding,
    _load_calibration_examples,
    _number,
    _read_manifest,
    _text,
)
from skills_sdk.models.scenario_quality import ScenarioQualityFinding
from skills_sdk.models.scorer_quality import (
    ScorerCalibrationAppliedPolicy,
    ScorerCalibrationMetrics,
    ScorerCalibrationRates,
    ScorerCalibrationReceipt,
    ScorerJudgeParameters,
    ScorerQualityReceipt,
)
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.validation import validate_skill_package

if TYPE_CHECKING:
    from skills_sdk.models.native_quality import NativeLocalCheckRequest, NativeScorerCalibrationReceipt
    from skills_sdk.models.observed_calibration import NativeCalibrationPlan, NativeCalibrationReceipt


_LIMITS = {
    "minimum_examples": (1, 1),
    "minimum_true_positives": (1, 1),
    "minimum_true_negatives": (1, 1),
    "max_false_positives": (0, 0),
    "max_false_negatives": (0, 0),
}
_MANIFEST_FIELDS = {
    "schema_version",
    "scorer_id",
    "scorer_version_or_digest",
    "prompt_version",
    "threshold",
    "split",
    "parameters",
    "examples_path",
    "raw_artifacts_dir",
    *_LIMITS,
}
_PARAMETER_FIELDS = {"model", "temperature", "trial_count"}


def _manifest_findings(manifest: Mapping[str, object]) -> list[ScenarioQualityFinding]:
    findings = _manifest_header_findings(manifest)
    findings.extend(_manifest_parameter_findings(manifest.get("parameters")))
    findings.extend(_limit_findings(manifest))
    return findings


def _manifest_header_findings(manifest: Mapping[str, object]) -> list[ScenarioQualityFinding]:
    findings: list[ScenarioQualityFinding] = []
    if set(manifest) - _MANIFEST_FIELDS:
        findings.append(_finding("unknown_calibration_bundle_field", "calibration bundle has unsupported fields"))
    if manifest.get("schema_version") != "skills-sdk.scorer-calibration-bundle.v1":
        findings.append(_finding("calibration_bundle_schema_version", "unsupported calibration bundle schema"))
    if manifest.get("split") != "held_out":
        findings.append(_finding("calibration_split_held_out", "calibration examples must be held out"))
    findings.extend(_manifest_identity_findings(manifest))
    if _valid_threshold(manifest) is None:
        findings.append(_finding("threshold_valid", "threshold must be a number in (0, 1]"))
    return findings


def _manifest_identity_findings(manifest: Mapping[str, object]) -> list[ScenarioQualityFinding]:
    return [
        _finding(f"{field}_present", f"{field} must be non-empty text")
        for field in ("scorer_id", "scorer_version_or_digest", "prompt_version")
        if not _text(manifest.get(field))
    ]


def _valid_threshold(manifest: Mapping[str, object]) -> float | None:
    threshold = _number(manifest.get("threshold"))
    return threshold if threshold is not None and 0 < threshold <= 1 else None


def _manifest_parameter_findings(parameters: object) -> list[ScenarioQualityFinding]:
    findings = []
    if isinstance(parameters, Mapping) and set(parameters) != _PARAMETER_FIELDS:
        message = "judge parameters must contain exactly model, temperature, and trial_count"
        findings.append(_finding("judge_parameters_fields", message))
    if _valid_parameter_values(parameters) is None:
        findings.append(_finding("judge_parameters_present", "model, temperature, and trial_count are required"))
    return findings


def _limit_findings(manifest: Mapping[str, object]) -> list[ScenarioQualityFinding]:
    return [
        _finding(field, f"{field} must be an integer at least {minimum}")
        for field, (default, minimum) in _LIMITS.items()
        if _integer_at_least(manifest.get(field, default), minimum) is None
    ]


def _integer_at_least(value: object, minimum: int) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        return None
    return value


_CONFUSION_KEYS = {
    ("pass", "pass"): "tp",
    ("fail", "fail"): "tn",
    ("fail", "pass"): "fp",
    ("pass", "fail"): "fn",
}


def _matrix(rows: list[dict[str, object]]) -> ScorerCalibrationMetrics:
    counts = {"tp": 0, "tn": 0, "fp": 0, "fn": 0}
    for row in rows:
        key = _confusion_key(row)
        if key is not None:
            counts[key] += 1
    return ScorerCalibrationMetrics(**counts)


def _confusion_key(row: Mapping[str, object]) -> str | None:
    expected = row.get("expected_label")
    predicted = row.get("predicted_label")
    if not isinstance(expected, str) or not isinstance(predicted, str):
        return None
    return _CONFUSION_KEYS.get((expected, predicted))


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _metrics(matrix: ScorerCalibrationMetrics) -> ScorerCalibrationRates:
    return ScorerCalibrationRates(
        tpr=_ratio(matrix.tp, matrix.tp + matrix.fn),
        tnr=_ratio(matrix.tn, matrix.tn + matrix.fp),
        precision=_ratio(matrix.tp, matrix.tp + matrix.fp),
        accuracy=_ratio(matrix.tp + matrix.tn, matrix.tp + matrix.tn + matrix.fp + matrix.fn),
    )


_COVERAGE_CODES = {
    "minimum_examples": "held_out_example_count",
    "minimum_true_positives": "true_positive_coverage",
    "minimum_true_negatives": "true_negative_coverage",
    "max_false_positives": "false_positive_limit",
    "max_false_negatives": "false_negative_limit",
}


def _coverage_findings(
    manifest: Mapping[str, object], rows: list[dict[str, object]], matrix: ScorerCalibrationMetrics
) -> list[ScenarioQualityFinding]:
    observed = _observed_counts(len(rows), matrix)
    findings = []
    for key, (default, _) in _LIMITS.items():
        if _limit_failed(key, observed[key], manifest.get(key, default)):
            findings.append(_finding(_COVERAGE_CODES[key], f"{key} limit is not met"))
    return findings


def _observed_counts(example_count: int, matrix: ScorerCalibrationMetrics) -> dict[str, int]:
    return {
        "minimum_examples": example_count,
        "minimum_true_positives": matrix.tp,
        "minimum_true_negatives": matrix.tn,
        "max_false_positives": matrix.fp,
        "max_false_negatives": matrix.fn,
    }


def _limit_failed(key: str, observed: int, limit: object) -> bool:
    if not isinstance(limit, int) or isinstance(limit, bool):
        return False
    return observed > limit if key.startswith("max_") else observed < limit


def _applied_policy(manifest: Mapping[str, object]) -> ScorerCalibrationAppliedPolicy | None:
    threshold = _valid_threshold(manifest)
    if threshold is None:
        return None
    limits = _applied_limits(manifest)
    return ScorerCalibrationAppliedPolicy(threshold=threshold, **limits) if limits is not None else None


def _applied_limits(manifest: Mapping[str, object]) -> dict[str, int] | None:
    limits: dict[str, int] = {}
    for field, (default, minimum) in _LIMITS.items():
        value = _integer_at_least(manifest.get(field, default), minimum)
        if value is None:
            return None
        limits[field] = value
    return limits


def _parameters(manifest: Mapping[str, object]) -> ScorerJudgeParameters | None:
    raw = manifest.get("parameters")
    if not isinstance(raw, Mapping) or set(raw) != _PARAMETER_FIELDS:
        return None
    values = _valid_parameter_values(raw)
    if values is None:
        return None
    model, temperature, trial_count = values
    return ScorerJudgeParameters(model=model, temperature=temperature, trial_count=trial_count)


def _valid_parameter_values(raw: object) -> tuple[str, float, int] | None:
    if not isinstance(raw, Mapping):
        return None
    model = raw.get("model")
    temperature = _number(raw.get("temperature"))
    trial_count = _integer_at_least(raw.get("trial_count"), 1)
    if not _text(model) or temperature is None or trial_count is None:
        return None
    return cast(str, model), temperature, trial_count


@dataclass(frozen=True, slots=True)
class _CalibrationEvidence:
    manifest: Mapping[str, object]
    rows: list[dict[str, object]]
    matrix: ScorerCalibrationMetrics


def assess_scorer_calibration(package_root: Path, *, source_revision: str) -> ScorerCalibrationReceipt:
    """Assess supplied held-out artifacts; this function never executes a judge."""
    validation = validate_skill_package(package_root, source_revision=source_revision)
    findings = _package_findings(validation)
    evidence = _calibration_evidence(package_root, validation, findings)
    if validation.status == "pass":
        _check_declarations(package_root, source_revision, validation, evidence.manifest, findings)
    return _calibration_receipt(validation, evidence, findings)


def _package_findings(validation: SkillPackageValidation) -> list[ScenarioQualityFinding]:
    return [
        ScenarioQualityFinding(code=item.code, message=item.message, evidence_refs=item.evidence_refs)
        for item in validation.findings
        if item.severity == "blocker"
    ]


def _calibration_evidence(
    root: Path, validation: SkillPackageValidation, findings: list[ScenarioQualityFinding]
) -> _CalibrationEvidence:
    manifest: dict[str, object] = {}
    rows: list[dict[str, object]] = []
    if validation.status == "pass":
        manifest = _read_manifest(root, validation, findings)
        findings.extend(_manifest_findings(manifest))
        rows = _load_calibration_examples(root, validation, manifest, findings)
    matrix = _matrix(rows)
    findings.extend(_coverage_findings(manifest, rows, matrix))
    return _CalibrationEvidence(manifest, rows, matrix)


def _check_declarations(
    root: Path,
    revision: str,
    validation: SkillPackageValidation,
    manifest: Mapping[str, object],
    findings: list[ScenarioQualityFinding],
) -> None:
    from skills_sdk.evaluation.scorer_quality import assess_scorer_quality

    declared = assess_scorer_quality(root, source_revision=revision)
    if not _declaration_matches(declared, validation, manifest):
        findings.append(_finding("scorer_identity_mismatch", "held-out bundle must match valid scorer declarations"))
    elif _declared_parameters_differ(declared, manifest):
        findings.append(_parameter_mismatch())


def _declared_parameters_differ(declared: ScorerQualityReceipt, manifest: Mapping[str, object]) -> bool:
    return declared.parameters is not None and _parameters(manifest) != declared.parameters


def _parameter_mismatch() -> ScenarioQualityFinding:
    return _finding("judge_parameters_mismatch", "held-out judge parameters must match scorer declarations")


def _declaration_matches(
    declared: ScorerQualityReceipt, validation: SkillPackageValidation, manifest: Mapping[str, object]
) -> bool:
    if declared.status != "pass" or declared.candidate != validation.candidate:
        return False
    return _same_scorer(declared, manifest)


def _same_scorer(declared: ScorerQualityReceipt, manifest: Mapping[str, object]) -> bool:
    return (
        manifest.get("scorer_id") == declared.scorer_id
        and manifest.get("scorer_version_or_digest") == declared.scorer_version_or_digest
        and _number(manifest.get("threshold")) == declared.pass_threshold
    )


def _calibration_receipt(
    validation: SkillPackageValidation, evidence: _CalibrationEvidence, findings: list[ScenarioQualityFinding]
) -> ScorerCalibrationReceipt:
    return ScorerCalibrationReceipt(
        candidate=validation.candidate,
        status="blocked" if findings else "pass",
        **_receipt_scorer_fields(evidence.manifest),
        example_count=len(evidence.rows),
        confusion_matrix=evidence.matrix,
        metrics=_metrics(evidence.matrix),
        findings=tuple(findings),
    )


class _ScorerFields(TypedDict):
    scorer_id: str
    scorer_version_or_digest: str
    prompt_version: str
    parameters: ScorerJudgeParameters | None
    effective_policy: ScorerCalibrationAppliedPolicy | None


def _receipt_scorer_fields(manifest: Mapping[str, object]) -> _ScorerFields:
    return {
        "scorer_id": str(manifest.get("scorer_id") or ""),
        "scorer_version_or_digest": str(manifest.get("scorer_version_or_digest") or ""),
        "prompt_version": str(manifest.get("prompt_version") or ""),
        "parameters": _parameters(manifest),
        "effective_policy": _applied_policy(manifest),
    }


def assess_native_calibration(
    request: NativeLocalCheckRequest, declaration: ScorerQualityReceipt, observation: object
) -> NativeScorerCalibrationReceipt:
    """Join exact expected plan and declaration; reject stale, partial or failed evidence."""
    from skills_sdk.models.native_quality import NativeScorerCalibrationReceipt

    plan = request.calibration_plan
    retained, blocker = _assess_native_join(plan, declaration, observation)
    values = _native_binding_fields(request, retained, blocker)
    if blocker is None and retained is not None:
        values.update(_native_calibration_fields(plan, retained))
    return NativeScorerCalibrationReceipt.model_validate(values)


def _native_binding_fields(
    request: NativeLocalCheckRequest,
    observation: NativeCalibrationReceipt | None,
    blocker: ScenarioQualityFinding | None,
) -> dict[str, object]:
    return {
        "candidate": request.candidate,
        "status": "blocked" if blocker is not None else "pass",
        "findings": (blocker,) if blocker is not None else (),
        "observation": observation,
    }


def _assess_native_join(
    plan: NativeCalibrationPlan, declaration: ScorerQualityReceipt, observation: object
) -> tuple[NativeCalibrationReceipt | None, ScenarioQualityFinding | None]:
    from skills_sdk.models.observed_calibration import NativeCalibrationReceipt

    retained = None
    try:
        retained = NativeCalibrationReceipt.model_validate(observation)
        _require_native_binding(plan, declaration, retained)
    except (ValueError, TypeError, RecursionError):
        return retained, _native_join_finding()
    return retained, None


def _require_native_binding(
    plan: NativeCalibrationPlan, declaration: ScorerQualityReceipt, retained: NativeCalibrationReceipt
) -> None:
    from skills_sdk.models.native_quality import require_native_declaration

    if retained.status != "pass" or retained.plan != plan:
        raise ValueError("native observation differs from the frozen passing plan")
    require_native_declaration(plan, declaration)


def _native_join_finding() -> ScenarioQualityFinding:
    return ScenarioQualityFinding(
        code="native_calibration_join_invalid",
        message="Native calibration requires complete evidence matching the frozen plan and scorer.",
        evidence_refs=("references/evals.yaml",),
    )


def _native_calibration_fields(plan: NativeCalibrationPlan, observation: NativeCalibrationReceipt) -> dict[str, object]:
    from skills_sdk.models.native_quality import native_calibration_matrix

    matrix = native_calibration_matrix(observation)
    return {
        "scorer_id": plan.scorer.scorer_id,
        "scorer_version_or_digest": plan.scorer.version_or_digest,
        "prompt_version": plan.assertion_contract_sha256,
        "parameters": plan.parameters,
        "example_count": len(observation.results),
        "effective_policy": plan.policy,
        "confusion_matrix": matrix,
        "metrics": _metrics(matrix),
    }
