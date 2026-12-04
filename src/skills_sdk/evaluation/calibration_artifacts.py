"""Bounded reading and binding of selected held-out calibration artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from skills_sdk.models.packaging import PackageManifestFile
from skills_sdk.models.scenario_quality import ScenarioQualityFinding
from skills_sdk.models.validation import SkillPackageValidation

_MAX_ARTIFACT_BYTES = 1_048_576


@dataclass(frozen=True, slots=True)
class _CandidateFileIndex:
    validation: SkillPackageValidation
    files: Mapping[str, PackageManifestFile]


def index_candidate_files(validation: SkillPackageValidation) -> _CandidateFileIndex:
    """Bind one path lookup table to the validated candidate file manifest."""
    files = {item.path: item for item in validation.files}
    if len(files) != len(validation.files):
        raise ValueError("duplicate_candidate_file")
    return _CandidateFileIndex(validation=validation, files=MappingProxyType(files))


_BUNDLE = "references/scorer-calibration/"
_MANIFEST = _BUNDLE + "manifest.json"


def _finding(code: str, message: str, path: str = _MANIFEST) -> ScenarioQualityFinding:
    return ScenarioQualityFinding(code=code, message=message, evidence_refs=(path,))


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


def _json_object(payload: bytes) -> dict[str, object]:
    try:
        loaded = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_members, parse_constant=_reject_constant)
    except RecursionError as exc:
        raise ValueError("json_nesting_exceeded") from exc
    if not isinstance(loaded, dict):
        raise ValueError("json_root_not_object")
    return loaded


def _reject_constant(value: str) -> object:
    raise ValueError(f"nonstandard_json_constant:{value}")


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_member")
        result[key] = value
    return result


def _bundle_path(value: object, default: str) -> str:
    raw = default if value is None else value
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("invalid_bundle_path")
    path = Path(raw)
    if not _safe_relative_path(path):
        raise ValueError("invalid_bundle_path")
    return _BUNDLE + path.as_posix()


def _safe_relative_path(path: Path) -> bool:
    return not path.is_absolute() and bool(path.parts) and all(part not in {".", ".."} for part in path.parts)


def _read_manifest(
    root: Path, validation: SkillPackageValidation, findings: list[ScenarioQualityFinding]
) -> dict[str, object]:
    try:
        return _json_object(read_candidate_artifact(root, validation, _MANIFEST))
    except (OSError, UnicodeError, ValueError) as exc:
        findings.append(_finding("calibration_bundle_parse", f"cannot load bundle: {type(exc).__name__}"))
    return {}


def _read_examples(
    root: Path, validation: SkillPackageValidation, path: str
) -> tuple[list[dict[str, object]], list[ScenarioQualityFinding]]:
    try:
        payload = read_candidate_artifact(root, validation, path).decode("utf-8")
        return _parse_example_lines(payload, path)
    except (OSError, UnicodeError, ValueError) as exc:
        finding = _finding("calibration_examples_parse", f"cannot load examples: {type(exc).__name__}", path)
        return [], [finding]


def _parse_example_lines(payload: str, path: str) -> tuple[list[dict[str, object]], list[ScenarioQualityFinding]]:
    rows: list[dict[str, object]] = []
    for line_number, line in enumerate(payload.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(_json_object(line.encode("utf-8")))
        except (UnicodeError, ValueError) as exc:
            finding = _finding("calibration_examples_parse", f"line {line_number}: {type(exc).__name__}", path)
            return rows, [finding]
    return rows, []


def _row_findings(row: Mapping[str, object], path: str) -> list[ScenarioQualityFinding]:
    findings = []
    if not _row_has_ids(row):
        findings.append(_finding("calibration_example_shape", "example needs id, probe_type, and raw_artifact", path))
    if not _labels_valid(row):
        findings.append(_finding("calibration_example_shape", "example labels must be pass or fail", path))
    score = _number(row.get("score"))
    if score is None or not 0 <= score <= 1:
        findings.append(_finding("calibration_example_shape", "example score must be in [0, 1]", path))
    return findings


def _row_has_ids(row: Mapping[str, object]) -> bool:
    return all(_text(row.get(field)) for field in ("id", "probe_type", "raw_artifact"))


def _labels_valid(row: Mapping[str, object]) -> bool:
    return all(_is_label(row.get(field)) for field in ("expected_label", "predicted_label"))


def _is_label(value: object) -> bool:
    return isinstance(value, str) and value in {"pass", "fail"}


def _duplicate_findings(rows: list[dict[str, object]], path: str) -> list[ScenarioQualityFinding]:
    identifiers = _row_identifiers(rows)
    raw_paths = _row_paths(rows)
    if len(identifiers) != len(set(identifiers)) or len(raw_paths) != len(set(raw_paths)):
        return [_finding("duplicate_calibration_example", "held-out ids and raw artifacts must be unique", path)]
    return []


def _row_identifiers(rows: list[dict[str, object]]) -> list[str]:
    return [value.strip() for row in rows if isinstance((value := row.get("id")), str) and value.strip()]


def _row_paths(rows: list[dict[str, object]]) -> list[str]:
    raw_paths = []
    for row in rows:
        try:
            raw_paths.append(_bundle_path(row.get("raw_artifact"), ""))
        except ValueError:
            continue
    return raw_paths


@dataclass(frozen=True, slots=True)
class _BundleArtifacts:
    root: Path
    validation: SkillPackageValidation
    examples_path: str
    raw_dir: str
    file_index: _CandidateFileIndex


def _load_calibration_examples(
    root: Path,
    validation: SkillPackageValidation,
    manifest: Mapping[str, object],
    findings: list[ScenarioQualityFinding],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    try:
        examples_path, raw_dir = _example_locations(manifest)
        rows, parse_findings = _read_examples(root, validation, examples_path)
        findings.extend(parse_findings)
        _check_calibration_examples(root, validation, manifest, examples_path, raw_dir, rows, findings)
    except ValueError:
        findings.append(_finding("calibration_examples_parse", "examples path is unsafe"))
    return rows


def _example_locations(manifest: Mapping[str, object]) -> tuple[str, str]:
    return _bundle_path(manifest.get("examples_path"), "examples.jsonl"), _bundle_path(
        manifest.get("raw_artifacts_dir"), "raw"
    )


def _check_calibration_examples(
    root: Path,
    validation: SkillPackageValidation,
    manifest: Mapping[str, object],
    examples_path: str,
    raw_dir: str,
    rows: list[dict[str, object]],
    findings: list[ScenarioQualityFinding],
) -> None:
    duplicates = _duplicate_findings(rows, examples_path)
    findings.extend(duplicates)
    if not duplicates:
        artifacts = _BundleArtifacts(root, validation, examples_path, raw_dir, index_candidate_files(validation))
        findings.extend(_artifact_findings(artifacts, manifest, rows))


def _artifact_findings(
    artifacts: _BundleArtifacts, manifest: Mapping[str, object], rows: list[dict[str, object]]
) -> list[ScenarioQualityFinding]:
    findings: list[ScenarioQualityFinding] = []
    threshold = _number(manifest.get("threshold"))
    for row in rows:
        findings.extend(_row_findings(row, artifacts.examples_path))
        if _prediction_conflicts(row, threshold):
            findings.append(
                _finding("score_threshold_consistent", "prediction conflicts with threshold", artifacts.examples_path)
            )
        mismatch = _raw_artifact_finding(artifacts, row, manifest.get("scorer_id"))
        if mismatch is not None:
            findings.append(mismatch)
    return findings


def _prediction_conflicts(row: Mapping[str, object], threshold: float | None) -> bool:
    score = _number(row.get("score"))
    if threshold is None or score is None:
        return False
    predicted = "pass" if score >= threshold else "fail"
    return row.get("predicted_label") != predicted


def _raw_artifact_finding(
    artifacts: _BundleArtifacts, row: Mapping[str, object], scorer_id: object
) -> ScenarioQualityFinding | None:
    try:
        path, raw = _read_raw_artifact(artifacts, row.get("raw_artifact"))
    except (OSError, UnicodeError, ValueError) as exc:
        return _finding(
            "raw_artifacts_present", f"raw artifact unavailable: {type(exc).__name__}", artifacts.examples_path
        )
    if not _raw_matches_example(raw, row, scorer_id):
        return _finding("raw_artifacts_match_examples", "raw artifact does not match example", path)
    return None


def _read_raw_artifact(artifacts: _BundleArtifacts, relative: object) -> tuple[str, dict[str, object]]:
    path = _bundle_path(relative, "")
    if not path.startswith(artifacts.raw_dir + "/"):
        raise ValueError("raw_artifact_outside_declared_dir")
    data = read_candidate_artifact(artifacts.root, artifacts.validation, path, file_index=artifacts.file_index)
    return path, _json_object(data)


def _raw_matches_example(raw: Mapping[str, object], row: Mapping[str, object], scorer_id: object) -> bool:
    if _number(raw.get("score")) is None or raw.get("scorer_id") != scorer_id:
        return False
    return all(raw.get(field) == row.get(field) for field in ("id", "predicted_label", "score"))


def read_candidate_artifact(
    root: Path, validation: SkillPackageValidation, relative_path: str, *, file_index: _CandidateFileIndex | None = None
) -> bytes:
    """Read a regular candidate file without following links or accepting changed bytes."""
    path = Path(relative_path)
    if not _artifact_path_is_safe(path):
        raise ValueError("invalid_artifact_path")
    manifest = _candidate_file(validation, relative_path, file_index)
    return _read_bound_bytes(root, path.parts, manifest.sha256)


def _artifact_path_is_safe(path: Path) -> bool:
    return not path.is_absolute() and bool(path.parts) and all(part not in {"", ".", ".."} for part in path.parts)


def _candidate_file(
    validation: SkillPackageValidation, relative: str, file_index: _CandidateFileIndex | None
) -> PackageManifestFile:
    if file_index is None:
        item = _uncached_candidate_file(validation, relative)
    else:
        if file_index.validation is not validation:
            raise ValueError("candidate_index_mismatch")
        item = file_index.files.get(relative)
    if item is None:
        raise ValueError("artifact_not_in_candidate")
    return item


def _uncached_candidate_file(validation: SkillPackageValidation, relative: str) -> PackageManifestFile | None:
    return next((item for item in validation.files if item.path == relative), None)


def _read_bound_bytes(root: Path, parts: tuple[str, ...], expected_sha256: str) -> bytes:
    directory_flag, nofollow_flag = _safe_open_flags()
    directory = os.open(root, os.O_RDONLY | directory_flag | nofollow_flag)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | directory_flag | nofollow_flag, dir_fd=directory)
            os.close(directory)
            directory = child
        return _read_child_bytes(directory, parts[-1], nofollow_flag, expected_sha256)
    finally:
        os.close(directory)


def _safe_open_flags() -> tuple[int, int]:
    directory = getattr(os, "O_DIRECTORY", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not directory or not nofollow or os.open not in os.supports_dir_fd:
        raise ValueError("safe_artifact_read_unavailable")
    return directory, nofollow


def _read_child_bytes(directory: int, name: str, nofollow: int, expected_sha256: str) -> bytes:
    descriptor = os.open(name, os.O_RDONLY | os.O_NONBLOCK | nofollow, dir_fd=directory)
    try:
        return _capture_bound_bytes(descriptor, expected_sha256)
    finally:
        os.close(descriptor)


def _capture_bound_bytes(descriptor: int, expected_sha256: str) -> bytes:
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_ARTIFACT_BYTES:
        raise ValueError("invalid_artifact_file")
    payload = _bounded_artifact_bytes(descriptor)
    after = os.fstat(descriptor)
    if not _same_artifact(before, after, payload):
        raise ValueError("artifact_changed")
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("artifact_changed")
    return payload


def _bounded_artifact_bytes(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    remaining = _MAX_ARTIFACT_BYTES + 1
    while remaining > 0:
        chunk = os.read(descriptor, min(65_536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _same_artifact(before: os.stat_result, after: os.stat_result, payload: bytes) -> bool:
    return len(payload) <= _MAX_ARTIFACT_BYTES and _artifact_stat_identity(before) == _artifact_stat_identity(after)


def _artifact_stat_identity(value: os.stat_result) -> tuple[int, int, int]:
    return value.st_size, value.st_mtime_ns, value.st_ino
