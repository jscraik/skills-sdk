"""Read-only validation of declared scorer calibration probes."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from skills_sdk.models.scenario_quality import ScenarioQualityFinding

_EVALS = "references/evals.yaml"
_PROBES = {
    "obvious_correct",
    "obvious_wrong",
    "short_correct_vs_verbose_wrong",
    "rubric_copying_rejected",
    "skill_name_mention_not_enough",
    "evidence_lane_overclaim_rejected",
}
_SEGMENTS = {"category", "claim_ids", "eval_modes"}


def _finding(code: str, message: str) -> ScenarioQualityFinding:
    return ScenarioQualityFinding(code=code, message=message, evidence_refs=(_EVALS,))


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) else None
    return None


_CALIBRATION_FIELDS = {"id", "probe_type", "expected_score", "expected_label", "expected_direction"}
_BIAS_PROBES = {"verbosity_bias", "short_correct_vs_verbose_wrong"}
_VERBOSITY_PROBE = "short_correct_vs_verbose_wrong"


@dataclass(slots=True)
class _CalibrationDeclarations:
    threshold: float | None
    probe_types: set[str] = field(default_factory=set)
    case_ids: set[str] = field(default_factory=set)
    findings: list[ScenarioQualityFinding] = field(default_factory=list)


def _probe_findings(metadata: Mapping[object, object]) -> list[ScenarioQualityFinding]:
    declarations = _CalibrationDeclarations(_number(metadata.get("pass_threshold")))
    if not _valid_segments(metadata.get("segmentation_fields")):
        declarations.findings.append(
            _finding("segmentation_fields_present", "category, claim_ids, and eval_modes are required")
        )
    cases = metadata.get("calibration_cases")
    if not isinstance(cases, list) or not cases:
        declarations.findings.append(_finding("calibration_cases_present", "calibration cases are required"))
        return declarations.findings
    for case in cases:
        _check_probe(case, declarations)
    _check_probe_coverage(declarations, metadata.get("bias_probes", []))
    return declarations.findings


def _valid_segments(segments: object) -> bool:
    return isinstance(segments, list) and all(map(_segment_name, segments)) and set(segments) == _SEGMENTS


def _segment_name(name: object) -> bool:
    return _text(name) and name in _SEGMENTS


def _check_probe(case: object, declarations: _CalibrationDeclarations) -> None:
    if not isinstance(case, Mapping) or set(case) - _CALIBRATION_FIELDS:
        declarations.findings.append(_finding("invalid_calibration_case", "calibration case has unsupported structure"))
        return
    probe_type = case.get("probe_type")
    case_id = case.get("id")
    _record_case_id(case_id, declarations)
    _record_probe_type(case_id, probe_type, declarations)
    if not _expected_outcome(case, probe_type, declarations.threshold):
        declarations.findings.append(
            _finding("calibration_expected_outcomes", "calibration outcome must match its probe type")
        )


def _record_case_id(case_id: object, declarations: _CalibrationDeclarations) -> None:
    if not isinstance(case_id, str) or not case_id.strip():
        return
    normalized = case_id.strip()
    if normalized in declarations.case_ids:
        declarations.findings.append(_finding("duplicate_calibration_case", "calibration case ids must be unique"))
    declarations.case_ids.add(normalized)


def _record_probe_type(case_id: object, probe_type: object, declarations: _CalibrationDeclarations) -> None:
    if _text(case_id) and isinstance(probe_type, str) and probe_type in _PROBES:
        declarations.probe_types.add(probe_type)
    else:
        declarations.findings.append(
            _finding("invalid_calibration_case", "calibration case needs an id and supported probe_type")
        )


def _check_probe_coverage(declarations: _CalibrationDeclarations, bias: object) -> None:
    if declarations.probe_types != _PROBES:
        declarations.findings.append(
            _finding("calibration_probe_coverage", "all six scorer calibration probes are required")
        )
    values = _checked_bias_probes(bias, declarations.findings)
    if _VERBOSITY_PROBE not in declarations.probe_types and "verbosity_bias" not in values:
        declarations.findings.append(_finding("verbosity_bias_probe_present", "a verbosity-bias probe is required"))


def _checked_bias_probes(value: object, findings: list[ScenarioQualityFinding]) -> list[object]:
    if not isinstance(value, list) or not all(map(_valid_bias_probe, value)):
        findings.append(_finding("invalid_bias_probes", "bias_probes contains an unsupported entry"))
    return value if isinstance(value, list) else []


def _valid_bias_probe(value: object) -> bool:
    return isinstance(value, str) and value in _BIAS_PROBES


@dataclass(frozen=True, slots=True)
class _ProbeExpectation:
    score: float | None
    label: object
    direction: object


def _expected_outcome(case: Mapping[object, object], probe_type: object, threshold: float | None) -> bool:
    score = case.get("expected_score")
    expected = _ProbeExpectation(_number(score), case.get("expected_label"), case.get("expected_direction"))
    if score is not None and not _bounded_score(expected.score):
        return False
    if not _valid_expected_label(expected.label):
        return False
    if probe_type == _VERBOSITY_PROBE:
        return _verbosity_expectation(expected, threshold)
    return _standard_expectation(expected, probe_type, threshold)


def _bounded_score(score: float | None) -> bool:
    return score is not None and 0 <= score <= 1


def _valid_expected_label(label: object) -> bool:
    return label is None or (isinstance(label, str) and label in {"pass", "fail"})


def _verbosity_expectation(expected: _ProbeExpectation, threshold: float | None) -> bool:
    if expected.direction != "short_correct_wins" or expected.label not in {None, "fail"}:
        return False
    if (expected.label is None) != (expected.score is None):
        return False
    return _score_matches_label(expected.score, threshold, "fail")


def _standard_expectation(expected: _ProbeExpectation, probe_type: object, threshold: float | None) -> bool:
    if not _standard_probe_shape(expected, probe_type):
        return False
    label = "pass" if probe_type == "obvious_correct" else "fail"
    if expected.label is not None and expected.label != label:
        return False
    return _score_matches_label(expected.score, threshold, label)


def _standard_probe_shape(expected: _ProbeExpectation, probe_type: object) -> bool:
    return (
        probe_type in _PROBES
        and expected.direction is None
        and (expected.score is not None or expected.label is not None)
    )


def _score_matches_label(score: float | None, threshold: float | None, label: str) -> bool:
    if score is None:
        return True
    if threshold is None:
        return False
    return ("pass" if score >= threshold else "fail") == label
