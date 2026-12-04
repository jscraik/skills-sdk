"""Read-only quality assessment for package-local scenario definitions."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.evaluation.scenario_case_quality import _EVALS_PATH, _case_findings, _finding, _text
from skills_sdk.evaluation.scenario_release_quality import (
    ScenarioQualityPolicy as ScenarioQualityPolicy,
)
from skills_sdk.evaluation.scenario_release_quality import (
    _release_scope_counts,
)
from skills_sdk.evaluation.scenario_release_quality import (
    _release_sets as _release_sets,
)
from skills_sdk.evaluation.scenario_release_quality import (
    _select_release_cases as _select_release_cases,
)
from skills_sdk.models.coverage import ScenarioCoveragePlan, ScenarioCoverageResult
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.scenario_quality import (
    ScenarioQualityAppliedPolicy as AppliedPolicy,
)
from skills_sdk.models.scenario_quality import (
    ScenarioQualityAppliedPolicyV2,
    ScenarioQualityFinding,
    ScenarioQualityReceipt,
    ScenarioQualityReceiptV2,
)
from skills_sdk.models.validation import SkillPackageValidation
from skills_sdk.validation import validate_skill_package
from skills_sdk.validation.diagnostics import render_untrusted_identifiers, safe_diagnostic_identifier
from skills_sdk.validation.yaml_cache import load_closed_yaml

_MAX_EVALS_BYTES = 1_048_576
_MAX_YAML_NODES = 20_000
_MAX_YAML_DEPTH = 128
_TOP_FIELDS = {"schema_version", "skill_name", "scorer_quality", "claims", "release_scenario_sets", "cases"}


def _capture_evals(root: Path, expected_sha256: str) -> bytes:
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    refs_fd = -1
    file_fd = -1
    try:
        refs_fd = os.open("references", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        file_fd = os.open("evals.yaml", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=refs_fd)
        return _checked_eval_bytes(file_fd, expected_sha256)
    finally:
        for descriptor in (file_fd, refs_fd, root_fd):
            if descriptor >= 0:
                os.close(descriptor)


def _checked_eval_bytes(descriptor: int, expected_sha256: str) -> bytes:
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("invalid_evals_file_type")
    if before.st_size > _MAX_EVALS_BYTES:
        raise ValueError("evals_file_too_large")
    payload = _read_eval_bytes(descriptor)
    after = os.fstat(descriptor)
    if _eval_file_identity(before) != _eval_file_identity(after):
        raise ValueError("evals_source_changed")
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("evals_source_changed")
    return payload


def _eval_file_identity(value: os.stat_result) -> tuple[int, int, int]:
    return value.st_size, value.st_mtime_ns, value.st_ino


def _read_eval_bytes(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    remaining = _MAX_EVALS_BYTES + 1
    while remaining > 0:
        chunk = os.read(descriptor, min(65_536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    if remaining <= 0:
        raise ValueError("evals_file_too_large")
    return b"".join(chunks)


def _blocked_validation_receipt(
    validation: SkillPackageValidation,
    scenario_set_id: str | None,
    effective_policy: AppliedPolicy,
) -> ScenarioQualityReceipt:
    return ScenarioQualityReceipt(
        candidate=validation.candidate,
        scenario_set_id=scenario_set_id,
        scope="release" if scenario_set_id else "all",
        status="blocked",
        scenario_count=0,
        effective_policy=effective_policy,
        findings=_validation_findings(validation),
    )


def _validation_findings(validation: SkillPackageValidation) -> tuple[ScenarioQualityFinding, ...]:
    return tuple(
        ScenarioQualityFinding(code=item.code, message=item.message, evidence_refs=item.evidence_refs)
        for item in validation.findings
    )


def _document_cases(
    payload: object,
    package_id: str,
    findings: list[ScenarioQualityFinding],
) -> list[object]:
    if not isinstance(payload, Mapping):
        findings.append(_finding("invalid_evals_document", "evals.yaml must contain a mapping"))
        return []
    _check_document_fields(payload, package_id, findings)
    raw_cases = payload.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        findings.append(_finding("missing_scenarios", "evals.yaml requires a non-empty cases list"))
        return []
    return list(raw_cases)


def _check_document_fields(
    payload: Mapping[object, object], package_id: str, findings: list[ScenarioQualityFinding]
) -> None:
    unsupported = sorted(cast(set[str], set(payload)) - _TOP_FIELDS)
    if unsupported:
        names = render_untrusted_identifiers(unsupported)
        findings.append(_finding("unsupported_evals_field", f"unsupported eval fields: {names}"))
    if payload.get("schema_version") != "2.0":
        findings.append(_finding("unsupported_evals_schema", "evals.yaml schema_version must be 2.0"))
    if payload.get("skill_name") != package_id:
        findings.append(_finding("skill_name_mismatch", "evals.yaml skill_name must match the candidate"))


def _load_evals_payload(
    package_root: Path,
    expected_sha256: str,
    findings: list[ScenarioQualityFinding],
) -> object:
    try:
        raw = _capture_evals(package_root, expected_sha256)
        return load_closed_yaml(raw.decode("utf-8"))
    except UnicodeDecodeError:
        findings.append(_finding("invalid_evals_utf8", "evals.yaml must be UTF-8"))
    except (OSError, ValueError, RecursionError, TypeError, yaml.YAMLError) as error:
        findings.append(_eval_load_failure(error))
    return None


def _eval_load_failure(error: Exception) -> ScenarioQualityFinding:
    code = "invalid_evals_yaml"
    if isinstance(error, ValueError) and str(error) in {
        "evals_file_too_large",
        "evals_source_changed",
        "invalid_evals_file_type",
    }:
        code = str(error)
    return _finding(code, f"evals.yaml could not be safely loaded: {type(error).__name__}")


def _versioned_receipt(
    receipt: ScenarioQualityReceipt, contract_version: Literal["v1", "v2"]
) -> ScenarioQualityReceipt | ScenarioQualityReceiptV2:
    if contract_version == "v1":
        return receipt
    return ScenarioQualityReceiptV2.model_validate(
        {
            **receipt.model_dump(mode="json"),
            "schema_version": "scenario-quality/v2",
            "effective_policy": _active_set_policy().model_dump(mode="json"),
        }
    )


def _active_set_policy() -> ScenarioQualityAppliedPolicyV2:
    return ScenarioQualityAppliedPolicyV2(
        minimum_release_cases=10,
        target_release_cases=10,
        maximum_release_cases=10,
        minimum_pressure_or_regression=1,
        minimum_negative_or_edge=1,
    )


def assess_scenario_quality(
    package_root: Path,
    *,
    source_revision: str,
    scenario_set_id: str | None = None,
    policy: ScenarioQualityPolicy | None = None,
    contract_version: Literal["v1", "v2"] = "v1",
) -> ScenarioQualityReceipt | ScenarioQualityReceiptV2:
    selection = _quality_selection(scenario_set_id, policy, contract_version)
    validation = validate_skill_package(package_root, source_revision=source_revision)
    receipt = _assess_validated_package(package_root, validation, selection)
    return _versioned_receipt(receipt, contract_version)


@dataclass(frozen=True, slots=True)
class _QualitySelection:
    identifier: str | None
    selector_invalid: bool
    explicit_selector: bool
    policy: ScenarioQualityPolicy
    version: Literal["v1", "v2"]

    @property
    def scope(self) -> Literal["all", "release"]:
        return "release" if self.identifier else "all"


def _quality_selection(
    identifier: str | None, policy: ScenarioQualityPolicy | None, version: Literal["v1", "v2"]
) -> _QualitySelection:
    _validate_policy_request(policy, version)
    invalid = identifier is not None and not _valid_selector(identifier)
    return _QualitySelection(
        None if invalid else identifier, invalid, identifier is not None, policy or ScenarioQualityPolicy(), version
    )


def _validate_policy_request(policy: ScenarioQualityPolicy | None, version: Literal["v1", "v2"]) -> None:
    if version not in {"v1", "v2"}:
        raise ValueError("unsupported scenario quality contract version")
    if version == "v2" and policy is not None:
        raise ValueError("scenario-quality/v2 uses a fixed ten-case policy")


def _valid_selector(identifier: str) -> bool:
    return _text(identifier) and identifier == identifier.strip() and safe_diagnostic_identifier(identifier) is not None


def _assess_validated_package(
    root: Path, validation: SkillPackageValidation, selection: _QualitySelection
) -> ScenarioQualityReceipt:
    effective_policy = AppliedPolicy.model_validate(asdict(selection.policy))
    candidate = validation.candidate
    if candidate is None or validation.status == "blocked":
        return _blocked_validation_receipt(validation, selection.identifier, effective_policy)
    review = _review_scenarios(root, validation, candidate, selection)
    return _quality_receipt(candidate, selection, effective_policy, review)


@dataclass(frozen=True, slots=True)
class _ScenarioReview:
    count: int
    pressure_count: int
    negative_count: int
    findings: tuple[ScenarioQualityFinding, ...]


def _quality_receipt(
    candidate: PackageCandidateIdentity, selection: _QualitySelection, policy: AppliedPolicy, review: _ScenarioReview
) -> ScenarioQualityReceipt:
    return ScenarioQualityReceipt(
        candidate=candidate,
        scenario_set_id=selection.identifier,
        scope=selection.scope,
        status="blocked" if review.findings else "pass",
        scenario_count=review.count,
        pressure_or_regression_count=review.pressure_count,
        negative_or_edge_count=review.negative_count,
        effective_policy=policy,
        findings=review.findings,
    )


def _review_scenarios(
    root: Path, validation: SkillPackageValidation, candidate: PackageCandidateIdentity, selection: _QualitySelection
) -> _ScenarioReview:
    findings: list[ScenarioQualityFinding] = []
    payload, loaded = _read_candidate_evals(root, validation, selection, findings)
    cases = _document_cases(payload, candidate.package_id, findings) if loaded else []
    selected = _review_selected_cases(cases, payload, selection, findings)
    pressure, negative = _release_scope_counts(selected, findings, selection.policy, selection.version, selection.scope)
    findings.sort(key=lambda item: (item.case_id or "", item.code, item.message))
    return _ScenarioReview(len(selected), pressure, negative, tuple(findings))


def _read_candidate_evals(
    root: Path, validation: SkillPackageValidation, selection: _QualitySelection, findings: list[ScenarioQualityFinding]
) -> tuple[object, bool]:
    sha256 = _eval_manifest_digest(validation)
    if selection.version == "v2" and not selection.explicit_selector:
        findings.append(_finding("active_scenario_set_required", "v2 requires an explicit active scenario set"))
    if selection.selector_invalid:
        findings.append(_finding("invalid_scenario_set", "scenario set identifier must be non-empty text"))
        return None, False
    if sha256 is None:
        findings.append(_finding("missing_evals_yaml", "package requires references/evals.yaml"))
        return None, False
    return _try_load_candidate_evals(root, sha256, findings)


def _eval_manifest_digest(validation: SkillPackageValidation) -> str | None:
    return next((item.sha256 for item in validation.files if item.path == _EVALS_PATH), None)


def _try_load_candidate_evals(root: Path, sha256: str, findings: list[ScenarioQualityFinding]) -> tuple[object, bool]:
    before = len(findings)
    payload = _load_evals_payload(root, sha256, findings)
    return payload, len(findings) == before


def _review_selected_cases(
    cases: list[object], payload: object, selection: _QualitySelection, findings: list[ScenarioQualityFinding]
) -> list[object]:
    release_sets = _read_release_sets(payload, selection, findings)
    _check_duplicate_ids(cases, findings)
    selected = _select_release_cases(cases, release_sets, selection.identifier, findings)
    _check_duplicate_ids(selected, findings)
    for case in selected:
        findings.extend(_case_findings(case))
    return selected


def _read_release_sets(
    payload: object, selection: _QualitySelection, findings: list[ScenarioQualityFinding]
) -> list[Mapping[object, object]]:
    if not isinstance(payload, Mapping):
        return []
    return _release_sets(payload, findings, active_v2=selection.version == "v2", selected_set_id=selection.identifier)


def _check_duplicate_ids(cases: list[object], findings: list[ScenarioQualityFinding]) -> None:
    ids = [case.get("id") for case in cases if isinstance(case, Mapping) and _text(case.get("id"))]
    if len(ids) != len(set(ids)):
        findings.append(_finding("duplicate_scenario_id", "scenario ids must be unique"))


def assess_scenario_coverage(
    package_root: Path, *, source_revision: str, scenario_set_id: str, coverage_plan: object
) -> ScenarioCoverageResult:
    """Audit caller-declared claims and gaps; never execute or approve a judge."""
    quality = _assess_active_set(package_root, source_revision, scenario_set_id)
    findings = list(quality.findings)
    plan = _parse_coverage_plan(coverage_plan, findings)
    ids = _active_ids(package_root, source_revision, quality, findings) if quality.status == "pass" else ()
    _audit_coverage_plan(plan, quality, ids, findings)
    if ids:
        _check_coverage_candidate(package_root, source_revision, quality, findings)
    findings.sort(key=lambda item: (item.code, item.message))
    return _coverage_result(quality, plan, ids, tuple(findings))


def _assess_active_set(root: Path, revision: str, identifier: str) -> ScenarioQualityReceiptV2:
    quality = assess_scenario_quality(root, source_revision=revision, scenario_set_id=identifier, contract_version="v2")
    if not isinstance(quality, ScenarioQualityReceiptV2):
        raise TypeError("v2 quality assessment required")
    return quality


def _parse_coverage_plan(value: object, findings: list[ScenarioQualityFinding]) -> ScenarioCoveragePlan | None:
    try:
        raw = value.model_dump(mode="json", warnings="error") if isinstance(value, ScenarioCoveragePlan) else value
        return ScenarioCoveragePlan.model_validate(raw)
    except (ValidationError, ValueError, TypeError, RecursionError, PydanticSerializationError):
        findings.append(
            _coverage_finding("invalid_coverage_plan", "coverage plan must match the closed versioned contract")
        )
    return None


def _coverage_finding(code: str, message: str) -> ScenarioQualityFinding:
    return ScenarioQualityFinding(code=code, message=message)


def _active_ids(
    root: Path, revision: str, quality: ScenarioQualityReceiptV2, findings: list[ScenarioQualityFinding]
) -> tuple[str, ...]:
    validation = validate_skill_package(root, source_revision=revision)
    if validation.status != "pass" or validation.candidate != quality.candidate:
        findings.append(_coverage_finding("candidate_changed", "candidate changed after scenario quality assessment"))
        return ()
    manifest = next(item for item in validation.files if item.path == _EVALS_PATH)
    payload = _load_evals_payload(root, manifest.sha256, findings)
    candidate = cast(PackageCandidateIdentity, validation.candidate)
    return _collect_active_ids(payload, candidate.package_id, quality.scenario_set_id, findings)


def _collect_active_ids(
    payload: object, package_id: str, identifier: str | None, findings: list[ScenarioQualityFinding]
) -> tuple[str, ...]:
    cases = _document_cases(payload, package_id, findings)
    if not isinstance(payload, Mapping):
        return ()
    sets = _release_sets(payload, findings, active_v2=True, selected_set_id=identifier)
    selected = _select_release_cases(cases, sets, identifier, findings)
    return _selected_case_ids(selected)


def _selected_case_ids(cases: list[object]) -> tuple[str, ...]:
    return tuple(str(case["id"]) for case in cases if isinstance(case, Mapping))


def _audit_coverage_plan(
    plan: ScenarioCoveragePlan | None,
    quality: ScenarioQualityReceiptV2,
    ids: tuple[str, ...],
    findings: list[ScenarioQualityFinding],
) -> None:
    if plan is None:
        return
    if plan.candidate != quality.candidate or plan.scenario_set_id != quality.scenario_set_id:
        findings.append(
            _coverage_finding("coverage_identity_mismatch", "coverage plan must bind the current candidate and set")
        )
    if ids:
        findings.extend(plan.audit(ids))


def _check_coverage_candidate(
    root: Path, revision: str, quality: ScenarioQualityReceiptV2, findings: list[ScenarioQualityFinding]
) -> None:
    validation = validate_skill_package(root, source_revision=revision)
    if validation.status != "pass" or validation.candidate != quality.candidate:
        findings.append(_coverage_finding("candidate_changed", "candidate changed during coverage assessment"))


_Findings = tuple[ScenarioQualityFinding, ...]


def _coverage_result(
    quality: ScenarioQualityReceiptV2, plan: ScenarioCoveragePlan | None, ids: tuple[str, ...], findings: _Findings
) -> ScenarioCoverageResult:
    gaps = _open_gap_ids(plan)
    return ScenarioCoverageResult(
        candidate=quality.candidate,
        scenario_set_id=quality.scenario_set_id,
        status="blocked" if findings else "pass",
        quality=quality,
        plan=plan,
        active_case_ids=ids,
        open_gap_ids=gaps,
        coverage_complete=not findings and plan is not None and not gaps,
        findings=findings,
    )


def _open_gap_ids(plan: ScenarioCoveragePlan | None) -> tuple[str, ...]:
    return tuple(sorted(gap.id for gap in plan.gaps)) if plan is not None else ()


__all__ = ["ScenarioQualityPolicy", "assess_scenario_coverage", "assess_scenario_quality"]
