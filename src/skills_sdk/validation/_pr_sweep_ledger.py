"""Read bounded PR-sweep ledgers and verify their declared evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit

from jsonschema import Draft202012Validator, FormatChecker

from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.pr_sweep import PrSweepFinding, PrSweepValidationResult


def _failure(kind: str, status: str, code: str, message: str) -> PrSweepValidationResult:
    return PrSweepValidationResult.model_validate(
        {"kind": kind, "status": status, "findings": (PrSweepFinding(code=code, message=message),)}
    )


def _unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("non-finite JSON number")


_MAX_LEDGER_BYTES = 2 * 1024 * 1024
_PATH_FIELDS = frozenset({"path", "file", "files", "paths", "changed_files", "dirty_paths", "ledgered_paths"})


def _read_ledger(path: Path) -> Any:
    """Read bounded regular JSON input without following a final symlink."""
    flags = os.O_RDONLY | os.O_NONBLOCK
    if not hasattr(os, "O_NOFOLLOW"):
        raise OSError("no-follow file opening is unavailable")
    descriptor = os.open(path, flags | os.O_NOFOLLOW)
    try:
        data = _read_ledger_bytes(descriptor)
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_members, parse_constant=_reject_constant)
    finally:
        os.close(descriptor)


def _read_ledger_bytes(descriptor: int) -> bytes:
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        raise ValueError("ledger is not a regular file")
    with os.fdopen(descriptor, "rb", closefd=False) as stream:
        data = stream.read(_MAX_LEDGER_BYTES + 1)
    if len(data) > _MAX_LEDGER_BYTES:
        raise ValueError("ledger exceeds size limit")
    return data


def _occurrence_reference_matches(item: dict[str, Any]) -> bool:
    reference = item["evidence_ref"]
    if not reference.startswith("https://github.com/"):
        return True
    parsed = urlsplit(reference)
    parts = parsed.path.strip("/").split("/")
    if not _github_reference_has_path(parsed, parts) or f"{parts[0]}/{parts[1]}" != item["repository"]:
        return False
    return _matches_occurrence_path(parts, item["pull_request"])


def _github_reference_has_path(parsed: SplitResult, parts: list[str]) -> bool:
    return parsed.netloc == "github.com" and not parsed.query and not parsed.fragment and len(parts) >= 4


def _matches_occurrence_path(parts: list[str], pull_request: int) -> bool:
    if parts[2] == "pull":
        return len(parts) == 4 and parts[3] == str(pull_request)
    return len(parts) == 5 and parts[2:4] == ["actions", "runs"]


def _local_evidence_reference_is_safe(reference: str) -> bool:
    match = re.fullmatch(r"(.+):([0-9]+)", reference)
    if match is None:
        return True
    try:
        require_portable_relative_path(match.group(1))
    except ContractError:
        return False
    return True


def validate_recurring_findings(ledger_path: Path) -> PrSweepValidationResult:
    """Check a supplied recurring-finding ledger and its evidence references."""
    try:
        ledger = _read_ledger(ledger_path)
    except (OSError, UnicodeError, ValueError, RecursionError):
        return _ledger_failure("ledger_unreadable", "could not read or parse ledger JSON")
    return _validate_ledger(ledger)


def _validate_ledger(ledger: Any) -> PrSweepValidationResult:
    schema = SchemaRegistry().load("pr-sweep-recurring-findings.v1")
    try:
        errors = _schema_errors(schema, ledger)
    except RecursionError:
        return _ledger_failure("ledger_schema", "ledger structure exceeds validation depth")
    if errors or not isinstance(ledger, dict):
        return _ledger_result(errors, "ledger_schema", passed=False)
    errors = _unsafe_reference_errors(ledger["classes"])
    errors.extend(_recurring_finding_errors(ledger["classes"]))
    return _ledger_result(errors, "ledger_invariant", passed=not errors)


def _schema_errors(schema: dict[str, Any], ledger: Any) -> list[str]:
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    return [f"ledger schema constraint failed: {error.validator}" for error in validator.iter_errors(ledger)]


def _ledger_result(errors: list[str], code: str, *, passed: bool) -> PrSweepValidationResult:
    return PrSweepValidationResult(
        kind="recurring_findings",
        status="pass" if passed else "fail",
        findings=tuple(PrSweepFinding(code=code, message=message) for message in sorted(errors)),
    )


def _ledger_failure(code: str, message: str) -> PrSweepValidationResult:
    return _failure("recurring_findings", "fail", code, message)


def _unsafe_reference_errors(classes: list[dict[str, Any]]) -> list[str]:
    return [
        "ledger contains an unsafe local evidence reference"
        for finding in classes
        if not all(map(_local_evidence_reference_is_safe, _evidence_references(finding)))
    ]


def _evidence_references(finding: dict[str, Any]) -> list[str]:
    references = [item["evidence_ref"] for item in finding["occurrences"]]
    guardrail = finding["guardrail"]
    return [*references, guardrail.get("artifact_ref", guardrail.get("blocker_ref", ""))]


def _recurring_finding_errors(classes: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    seen_ids: set[str] = set()
    seen_fingerprints: set[str] = set()
    for finding in classes:
        errors.extend(_finding_identity_errors(finding, seen_ids, seen_fingerprints))
        errors.extend(_occurrence_errors(finding))
    return errors


def _finding_identity_errors(finding: dict[str, Any], seen_ids: set[str], seen_fingerprints: set[str]) -> list[str]:
    errors: list[str] = []
    identifier, fingerprint = finding["finding_class_id"], finding["fingerprint_sha256"]
    expected = hashlib.sha256(finding["normalized_invariant"].strip().lower().encode("utf-8")).hexdigest()
    if identifier in seen_ids:
        errors.append(f"duplicate finding_class_id: {identifier}")
    if fingerprint in seen_fingerprints:
        errors.append(f"duplicate fingerprint_sha256: {fingerprint}")
    if fingerprint != expected:
        errors.append(f"fingerprint_sha256 does not match normalized_invariant: {identifier}")
    seen_ids.add(identifier)
    seen_fingerprints.add(fingerprint)
    return errors


def _occurrence_errors(finding: dict[str, Any]) -> list[str]:
    identifier = finding["finding_class_id"]
    occurrences = finding["occurrences"]
    errors: list[str] = []
    if not _occurrences_unique(occurrences):
        errors.append(f"duplicate occurrence evidence: {identifier}")
    if not all(map(_occurrence_reference_matches, occurrences)):
        errors.append(f"occurrence evidence does not match repository and pull request: {identifier}")
    expected_eligible = len(occurrences) < 3 or finding["guardrail"]["status"] == "validated"
    if finding["merge_eligible"] != expected_eligible:
        errors.append(f"merge_eligible must be {str(expected_eligible).lower()}: {identifier}")
    return errors


def _occurrences_unique(occurrences: list[dict[str, Any]]) -> bool:
    keys = {(item["repository"], item["pull_request"], item["evidence_ref"]) for item in occurrences}
    return len(keys) == len(occurrences)


def _ledger_paths(value: Any) -> set[str]:
    if isinstance(value, list):
        return _paths_from_items(value, _ledger_paths)
    if isinstance(value, dict):
        return _paths_from_fields(value)
    return set()


def _paths_from_fields(value: dict[str, Any]) -> set[str]:
    paths: set[str] = set()
    for key, item in value.items():
        parser = _recognized_paths if key in _PATH_FIELDS else _ledger_paths
        paths.update(parser(item))
    return paths


def _paths_from_items(items: list[Any], parser: Callable[[Any], set[str]]) -> set[str]:
    paths: set[str] = set()
    for item in items:
        paths.update(parser(item))
    return paths


def _recognized_paths(value: Any) -> set[str]:
    if isinstance(value, str) and value:
        return {value}
    if isinstance(value, list):
        return _paths_from_items(value, _recognized_paths)
    return _ledger_paths(value)
