"""Static screening and freshness checks over captured package bytes."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.core.errors import ContractError
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.packaging import PackageManifest, PackageReceiptV2
from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.models.plugin_safety import PluginPreExecutionSafetyEvidence
from skills_sdk.models.pre_execution_safety import PreExecutionSafetyEvidence
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.risk import SecurityFinding, SecurityScreeningResult
from skills_sdk.models.safety import PackageSafetyBlocker, PackageSafetyEvidenceReceipt
from skills_sdk.models.validation import SkillPackageFinding
from skills_sdk.validation.plugin_evidence import verify_plugin_package_validation
from skills_sdk.validation.plugin_package import _validate_plugin_with_payloads
from skills_sdk.validation.security_signatures import source_security_indicators
from skills_sdk.validation.skill_package import SkillValidationPolicy, _scan_files

PLUGIN_SAFETY_MAX_AGE_SECONDS = 3600
_STATIC_SENSOR = "sdk-static-signature-v1"
type _Screening = SecurityScreeningResult | PackageSafetyBlocker
type _Indicators = Callable[[str, bytes], tuple[SecurityFinding, ...]]


def screen_package_security(package_root: Path, package_receipt: PackageReceiptV2) -> _Screening:
    """Screen bytes bound to a built skill-package receipt."""
    try:
        receipt = PackageReceiptV2.model_validate(package_receipt.model_dump(mode="json"))
        return _screen_skill_capture(package_root, receipt)
    except (AttributeError, TypeError, ValueError, OSError, RuntimeError, ValidationError, PydanticSerializationError):
        return PackageSafetyBlocker(
            code="invalid_security_source", message="Security capture requires a built readable package."
        )


def _screen_skill_capture(root: Path, receipt: PackageReceiptV2) -> _Screening:
    candidate, manifest = _require_built_skill(receipt)
    files, findings, captured = _scan_files(root, SkillValidationPolicy())
    if _capture_limit_reached(findings):
        return PackageSafetyBlocker(
            code="package_resource_limit", message="Security capture exceeded the package resource limit."
        )
    if findings or tuple(files) != manifest.files:
        return PackageSafetyBlocker(
            code="security_source_changed", message="Security capture must match the built package."
        )
    return _screening_result(candidate, tuple(sorted(captured)), captured, source_security_indicators)


def _require_built_skill(receipt: PackageReceiptV2) -> tuple[PackageCandidateIdentity, PackageManifest]:
    if receipt.status != "built" or receipt.manifest is None or receipt.candidate is None:
        raise ValueError("built upstream required")
    return receipt.candidate, receipt.manifest


def _capture_limit_reached(findings: list[SkillPackageFinding]) -> bool:
    return any(finding.code == "package_resource_limit" for finding in findings)


def _blocker(code: str) -> PackageSafetyBlocker:
    return PackageSafetyBlocker(code=code, message="Execution requires current bound whole-plugin safety evidence.")


def _plugin_indicators(path: str, content: bytes) -> tuple[SecurityFinding, ...]:
    """Preserve child evaluation semantics and retain plugin-relative findings."""
    parts = path.split("/")
    scanner_path = "/".join(parts[2:]) if len(parts) > 2 and parts[0] == "skills" else path
    return tuple(
        finding.model_copy(update={"evidence_refs": (path,)})
        for finding in source_security_indicators(scanner_path, content)
    )


def _aggregate_findings(payloads: dict[str, bytes], indicators: _Indicators) -> tuple[SecurityFinding, ...]:
    by_code: dict[str, SecurityFinding] = {}
    for path, content in sorted(payloads.items()):
        for finding in indicators(path, content):
            by_code[finding.code] = _merge_finding_refs(finding, by_code.get(finding.code))
    return tuple(by_code.values())


def _merge_finding_refs(finding: SecurityFinding, previous: SecurityFinding | None) -> SecurityFinding:
    refs = finding.evidence_refs + (previous.evidence_refs if previous is not None else ())
    return finding.model_copy(update={"evidence_refs": tuple(sorted(set(refs)))})


def _screening_result(
    candidate: PackageCandidateIdentity, paths: tuple[str, ...], payloads: dict[str, bytes], indicators: _Indicators
) -> SecurityScreeningResult:
    findings = _aggregate_findings(payloads, indicators)
    return SecurityScreeningResult(
        candidate=candidate,
        sensor_ids=(_STATIC_SENSOR,),
        status="needs_review" if findings else "pass",
        scanned_paths=paths,
        findings=findings,
    )


def screen_plugin_security(
    root: Path, validation: object, *, policy: PluginValidationPolicy | None = None
) -> _Screening:
    """Screen freshly verified complete plugin bytes."""
    try:
        active = PluginValidationPolicy.model_validate(policy if policy is not None else {})
        supplied = PluginPackageValidation.model_validate(validation)
        return _screen_plugin_capture(root, supplied, active)
    except (AttributeError, ContractError, OSError, TypeError, ValueError, ValidationError, RecursionError):
        return _blocker("invalid_plugin_security_source")


def _screen_plugin_capture(root: Path, supplied: PluginPackageValidation, policy: PluginValidationPolicy) -> _Screening:
    candidate = supplied.candidate
    if candidate is None:
        raise ValueError("plugin candidate is unavailable")
    result = _read_plugin_screening(root, supplied, candidate, policy)
    if isinstance(result, PackageSafetyBlocker):
        return result
    if not _verification_matches(root, supplied, candidate.source_revision, policy):
        return _blocker("plugin_security_source_changed")
    return result


def _verification_matches(
    root: Path, supplied: PluginPackageValidation, revision: str, policy: PluginValidationPolicy
) -> bool:
    observed = verify_plugin_package_validation(root, supplied, source_revision=revision, policy=policy)
    return observed.status == "pass" and observed == supplied


def _read_plugin_screening(
    root: Path, supplied: PluginPackageValidation, candidate: PackageCandidateIdentity, policy: PluginValidationPolicy
) -> _Screening:
    """Screen the confirmed inspection bytes and leave post-screen verification independent."""
    fresh, payloads = _validate_plugin_with_payloads(root, candidate.source_revision, policy)
    if fresh.status != "pass" or fresh != supplied or supplied.policy != policy:
        return _blocker("plugin_security_source_changed")
    paths = tuple(item.path for item in fresh.files)
    return _screening_result(candidate, paths, payloads, _plugin_indicators)


def assess_plugin_pre_execution_safety(
    root: Path,
    evidence: object,
    *,
    policy: PluginValidationPolicy | None = None,
    checked_at: datetime | None = None,
    max_age_seconds: int = PLUGIN_SAFETY_MAX_AGE_SECONDS,
) -> PackageSafetyBlocker | None:
    """Bind supplied no-issue evidence to fresh plugin source and host time."""
    if evidence is None:
        return _blocker("plugin_safety_evidence_required")
    if not _valid_age_limit(max_age_seconds):
        return _blocker("invalid_plugin_safety_freshness_policy")
    return _assess_current_plugin(root, evidence, policy, checked_at, max_age_seconds)


def _valid_age_limit(value: int) -> bool:
    return type(value) is int and 1 <= value <= 86400


def _assess_current_plugin(
    root: Path, evidence: object, policy: PluginValidationPolicy | None, checked_at: datetime | None, age: int
) -> PackageSafetyBlocker | None:
    if checked_at is not None and not _valid_check_time(checked_at):
        return _blocker("invalid_plugin_safety_check_time")
    try:
        parsed = PluginPreExecutionSafetyEvidence.model_validate(evidence)
    except (AttributeError, TypeError, ValueError, ValidationError, RecursionError):
        return _blocker("invalid_plugin_safety_evidence")
    return _validate_observed_screening(root, parsed, policy, checked_at, age)


def _valid_check_time(now: object) -> bool:
    return isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() is not None


def _validate_observed_screening(
    root: Path,
    parsed: PluginPreExecutionSafetyEvidence,
    policy: PluginValidationPolicy | None,
    checked_at: datetime | None,
    age: int,
) -> PackageSafetyBlocker | None:
    start = checked_at if checked_at is not None else datetime.now(UTC)
    observed = screen_plugin_security(root, parsed.validation, policy=policy)
    if isinstance(observed, PackageSafetyBlocker):
        return observed
    if observed != parsed.screening:
        return _blocker("plugin_security_screening_mismatch")
    end = checked_at if checked_at is not None else datetime.now(UTC)
    return plugin_freshness(parsed.observed_at, start, end, age)


def plugin_freshness(
    observed: datetime, start: datetime, end: datetime, age: int = PLUGIN_SAFETY_MAX_AGE_SECONDS
) -> PackageSafetyBlocker | None:
    """Check a validated observation at both ends of a screening or handoff."""
    if observed > min(start, end):
        return _blocker("plugin_safety_evidence_future")
    if max(start, end) - observed > timedelta(seconds=age):
        return _blocker("plugin_safety_evidence_stale")
    return None


def _skill_safety_blocker(code: str) -> PackageSafetyBlocker:
    return PackageSafetyBlocker(code=code, message="Execution requires current bound package safety evidence.")


def assess_pre_execution_safety(
    request: ProviderExecutionRequest,
    evidence: object,
    *,
    checked_at: datetime | None = None,
    max_age_seconds: int = 3600,
    package_root: Path | None = None,
) -> PackageSafetyBlocker | None:
    """Reject missing, contradictory or stale artifacts before adapter access."""
    if evidence is None:
        return _skill_safety_blocker("package_safety_evidence_required")
    if not _valid_age_limit(max_age_seconds):
        return _skill_safety_blocker("invalid_safety_freshness_policy")
    return _assess_current_skill(request, evidence, checked_at, max_age_seconds, package_root)


def _assess_current_skill(
    request: ProviderExecutionRequest,
    evidence: object,
    checked_at: datetime | None,
    max_age_seconds: int,
    root: Path | None,
) -> PackageSafetyBlocker | None:
    now = datetime.now(UTC) if checked_at is None else checked_at
    if not _valid_check_time(now):
        return _skill_safety_blocker("invalid_safety_check_time")
    return _assess_bound_safety(request, evidence, now, max_age_seconds, root)


def _assess_bound_safety(
    request: ProviderExecutionRequest, evidence: object, now: datetime, max_age_seconds: int, root: Path | None
) -> PackageSafetyBlocker | None:
    try:
        parsed = _bound_skill_evidence(request, evidence)
    except (AttributeError, TypeError, ValueError, ValidationError, PydanticSerializationError):
        return _skill_safety_blocker("invalid_package_safety_evidence")
    if isinstance(parsed, PackageSafetyBlocker):
        return parsed
    blocker = _review_bound_skill(parsed, now, max_age_seconds)
    if blocker is not None or root is None:
        return blocker
    return _check_skill_screening(root, parsed)


def _bound_skill_evidence(
    request: ProviderExecutionRequest, evidence: object
) -> PreExecutionSafetyEvidence | PackageSafetyBlocker:
    request = ProviderExecutionRequest.model_validate(request.model_dump(mode="json"))
    if request.status != "prepared":
        return _skill_safety_blocker("provider_request_blocked")
    parsed = PreExecutionSafetyEvidence.model_validate(evidence)
    parsed.safety_receipt.validate_against_package_receipt(parsed.package_receipt)
    request.validate_against_package_safety_evidence(parsed.safety_receipt)
    return parsed


def _review_bound_skill(
    parsed: PreExecutionSafetyEvidence, now: datetime, max_age_seconds: int
) -> PackageSafetyBlocker | None:
    if parsed.safety_receipt.observed_at < parsed.package_receipt.finished_at:
        return _skill_safety_blocker("package_safety_evidence_predates_build")
    return _review_recency_blocker(parsed.safety_receipt, now, max_age_seconds)


def _check_skill_screening(root: Path, parsed: PreExecutionSafetyEvidence) -> PackageSafetyBlocker | None:
    observed = screen_package_security(root, parsed.package_receipt)
    if isinstance(observed, PackageSafetyBlocker):
        return observed
    if observed != parsed.screening:
        return _skill_safety_blocker("security_screening_mismatch")
    return None


def _review_recency_blocker(
    receipt: PackageSafetyEvidenceReceipt, checked_at: datetime, max_age_seconds: int
) -> PackageSafetyBlocker | None:
    if receipt.status != "reviewed_no_issue" or receipt.reviewer.method == "metadata":
        return _skill_safety_blocker("package_safety_review_required")
    if receipt.observed_at > checked_at:
        return _skill_safety_blocker("package_safety_evidence_future")
    if checked_at - receipt.observed_at > timedelta(seconds=max_age_seconds):
        return _skill_safety_blocker("package_safety_evidence_stale")
    return None
