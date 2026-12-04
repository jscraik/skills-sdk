"""Candidate-bound receipt parsing."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from skills_sdk.core.contract_values import _freeze_payload, _json_payload
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.core.schema_registry import SchemaRegistry

_Payload = Mapping[str, Any]

_RECEIPT_SCHEMAS = {
    "receipt-base/v1": "receipt-base.v1",
    "package-receipt/v1": "package-receipt.v1",
    "package-receipt/v2": "package-receipt.v2",
    "evaluation-receipt/v1": "evaluation-receipt.v1",
    "evaluation-receipt/v2": "evaluation-receipt.v2",
    "registry-preparation/v1": "registry-preparation.v1",
    "package-safety-evidence/v1": "package-safety-evidence.v1",
    "installation-result/v1": "installation-result.v1",
    "rollback-outcome/v1": "rollback-outcome.v1",
    "discovery-observation/v1": "discovery-observation.v1",
    "activation-observation/v1": "activation-observation.v1",
    "runtime-outcome/v1": "runtime-outcome.v1",
    "plugin-build/v1": "plugin-build.v1",
    "plugin-hardening/v1": "plugin-hardening.v1",
}
_PACKAGE_RECEIPT_VERSIONS = frozenset({"package-receipt/v1", "package-receipt/v2"})
_EVALUATION_RECEIPT_VERSIONS = frozenset({"evaluation-receipt/v1", "evaluation-receipt/v2"})
_REGISTRY_RECEIPT_VERSIONS = frozenset({"registry-preparation/v1"})
_SAFETY_RECEIPT_VERSIONS = frozenset({"package-safety-evidence/v1"})
_RUNTIME_EVIDENCE_RECEIPT_VERSIONS = frozenset(
    {
        "installation-result/v1",
        "rollback-outcome/v1",
        "discovery-observation/v1",
        "activation-observation/v1",
        "runtime-outcome/v1",
    }
)


_ARTIFACT_RECEIPT_VERSIONS = (
    _PACKAGE_RECEIPT_VERSIONS
    | _REGISTRY_RECEIPT_VERSIONS
    | _SAFETY_RECEIPT_VERSIONS
    | _RUNTIME_EVIDENCE_RECEIPT_VERSIONS
)
_CANDIDATE_RECEIPT_VERSIONS = _ARTIFACT_RECEIPT_VERSIONS | _EVALUATION_RECEIPT_VERSIONS
_ARTIFACT_STATUSES = {
    "built": "pass",
    "prepared": "pass",
    "reviewed_no_issue": "pass",
    "not_reviewed": "blocked",
    "issue_found": "blocked",
    "metadata_insufficient": "blocked",
    "blocked": "blocked",
    "completed": "pass",
    "rolled_back": "blocked",
    "discovered": "pass",
    "active": "pass",
    "failed": "blocked",
    "rollback_failed": "blocked",
    "not_discovered": "blocked",
    "inactive": "blocked",
    "indeterminate": "blocked",
}


@dataclass(frozen=True, slots=True)
class CandidateIdentity:
    """Immutable package source and content identity."""

    package_id: str
    source_revision: str
    content_sha256: str


@dataclass(frozen=True, slots=True)
class Blocker:
    """A typed reason that a proof lane could not complete."""

    code: str
    message: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Receipt:
    """One validated proof-lane result, candidate-bound when identity resolved."""

    receipt_id: str
    candidate: CandidateIdentity | None
    lane: str
    status: str
    evidence: tuple[str, ...]
    blocker: Blocker | None
    payload: Mapping[str, Any]
    artifact_status: str | None = None

    def require_candidate(self, expected: CandidateIdentity) -> None:
        if self.candidate is None:
            raise ContractError("candidate_unavailable", "receipt has no resolved candidate identity")
        if self.candidate != expected:
            raise ContractError("candidate_mismatch", "receipt is bound to a different candidate")


def _parse_blocker(payload: Mapping[str, Any] | None) -> Blocker | None:
    if payload is None:
        return None
    refs = tuple(str(ref) for ref in payload.get("evidence_refs", ()))
    for ref in refs:
        require_portable_relative_path(ref)
    return Blocker(code=str(payload["code"]), message=str(payload["message"]), evidence_refs=refs)


def parse_receipt(payload: Mapping[str, Any], registry: SchemaRegistry | None = None) -> Receipt:
    """Validate untrusted receipt data and return immutable public records."""
    active_registry = registry or SchemaRegistry()
    version, schema = _receipt_schema(payload.get("schema_version"))
    active_registry.validate(schema, payload)
    if version in {"plugin-build/v1", "plugin-hardening/v1"}:
        return _parse_plugin_local_receipt(payload)
    if version not in _CANDIDATE_RECEIPT_VERSIONS:
        active_registry.validate("package-identity.v1", payload.get("candidate"))
    evidence = _receipt_evidence(version, payload)
    blocker = _receipt_blocker(version, payload, active_registry)
    return _project_receipt(version, payload, evidence, blocker)


def _receipt_schema(version: object) -> tuple[str, str]:
    if not isinstance(version, str):
        raise ContractError("invalid_receipt_schema_version", "receipt schema_version must be a registered string")
    schema = _RECEIPT_SCHEMAS.get(version)
    if schema is None:
        raise ContractError("unsupported_receipt_family", "receipt schema_version is not registered")
    return version, schema


def _evaluation_evidence(payload: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(
        ref
        for result in payload.get("case_results", ())
        if isinstance(result, Mapping)
        for ref in result.get("evidence_refs", ())
    )


def _evidence_refs(version: str, payload: Mapping[str, Any]) -> Any:
    if version in _EVALUATION_RECEIPT_VERSIONS:
        return _evaluation_evidence(payload)
    evidence = payload.get("evidence", ())
    if version in _SAFETY_RECEIPT_VERSIONS:
        return tuple(str(item.get("ref")) for item in evidence if isinstance(item, Mapping))
    return evidence


def _receipt_evidence(version: str, payload: Mapping[str, Any]) -> tuple[str, ...]:
    evidence = tuple(str(ref) for ref in _evidence_refs(version, payload))
    for ref in evidence:
        require_portable_relative_path(ref)
    return evidence


def _receipt_blocker(version: str, payload: Mapping[str, Any], registry: SchemaRegistry) -> Mapping[str, Any] | None:
    blocker = payload.get("blocker")
    if version in _SAFETY_RECEIPT_VERSIONS and payload.get("status") == "not_reviewed":
        return {"code": "not_reviewed", "message": "package safety review was not performed", "evidence_refs": ()}
    if blocker is not None and version not in _CANDIDATE_RECEIPT_VERSIONS:
        registry.validate("blocker.v1", blocker)
    return blocker


def _receipt_candidate(payload: object) -> CandidateIdentity | None:
    if not isinstance(payload, Mapping):
        return None
    return CandidateIdentity(
        package_id=str(payload["package_id"]),
        source_revision=str(payload["source_revision"]),
        content_sha256=str(payload["content_sha256"]),
    )


def _receipt_status(version: str, payload: Mapping[str, Any]) -> tuple[str, str | None]:
    status = str(payload["status"])
    if version in _ARTIFACT_RECEIPT_VERSIONS:
        return _ARTIFACT_STATUSES.get(status, status), status
    return status, None


def _project_receipt(version: str, payload: _Payload, evidence: tuple[str, ...], blocker: _Payload | None) -> Receipt:
    candidate = _receipt_candidate(payload.get("candidate"))
    status, artifact_status = _receipt_status(version, payload)
    return Receipt(
        receipt_id=str(payload["receipt_id"]),
        candidate=candidate,
        lane=str(payload["lane"]),
        status=status,
        artifact_status=artifact_status,
        evidence=evidence,
        blocker=_parse_blocker(blocker),
        payload=_freeze_payload(payload),
    )


def _parse_plugin_local_receipt(payload: Mapping[str, Any]) -> Receipt:
    """Project validated local plugin families without inventing export or release evidence."""
    hardening = payload["schema_version"] == "plugin-hardening/v1"
    build = payload["build"] if hardening else payload
    capture = build["validation"]
    status = str(payload["status"])
    code = _plugin_blocker_code(payload, capture, hardening) if status == "blocked" else None
    return _project_plugin_receipt(payload, capture, status, hardening, code)


def _plugin_blocker_code(payload: Mapping[str, Any], capture: Mapping[str, Any], hardening: bool) -> str:
    if hardening:
        return payload["blockers"][0]
    return next(
        (item["code"] for item in capture.get("findings", ()) if item["severity"] == "blocker"),
        "plugin_build_blocked",
    )


def _project_plugin_receipt(
    payload: Mapping[str, Any], capture: Mapping[str, Any], status: str, hardening: bool, code: str | None
) -> Receipt:
    receipt_id = "plugin-local-" + canonical_json_sha256(_json_payload(payload))
    identity = capture.get("candidate")
    return Receipt(
        receipt_id=receipt_id,
        candidate=_plugin_candidate(identity),
        lane="hardening" if hardening else "validation",
        status="blocked" if status == "blocked" else "pass",
        artifact_status=status,
        evidence=tuple(item["path"] for item in capture.get("files", ())),
        blocker=_plugin_blocker(code),
        payload=_freeze_payload(payload),
    )


def _plugin_candidate(identity: Mapping[str, Any] | None) -> CandidateIdentity | None:
    if identity is None:
        return None
    return CandidateIdentity(
        package_id=identity["package_id"],
        source_revision=identity["source_revision"],
        content_sha256=identity["content_sha256"],
    )


def _plugin_blocker(code: str | None) -> Blocker | None:
    return Blocker(code=code, message="Local whole-plugin operation blocked.", evidence_refs=()) if code else None
