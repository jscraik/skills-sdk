"""Explicit trusted-host review admission before the supplied-evidence executor.

These private host capabilities are not portable receipts or issuer discovery.
The host owns event retrieval, policy selection and restart-safe consumption.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol, cast

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.evaluation.matched_admission import MatchedCaseExecution, MatchedVariantExecution
from skills_sdk.evaluation.matched_execution import execute_matched_lane
from skills_sdk.evaluation.matched_plugin_context import PluginExecutionContext
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.models.matched_execution import MatchedExecutionReceipt
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.validation.plugin_evidence import verify_plugin_package_validation


@dataclass(frozen=True, slots=True)
class LocalReviewExpectation:
    """Host-selected source, native issuer/event and exact final-report commitment."""

    candidate: PackageCandidateIdentity
    files_sha256: str
    mode_manifest_sha256: str
    thread_id: str
    turn_id: str
    message_id: str
    event_sha256: str
    report_sha256: str
    completed_at: int


@dataclass(frozen=True, slots=True)
class LocalReviewPolicy:
    """One host-approved manual-source-review operation for an exact paired plan."""

    operation_id: str
    plan_sha256: str
    retrieved_at: float
    deadline: float
    reviews: tuple[LocalReviewExpectation, ...]
    purpose: str = "manual-source-review"


class LocalReviewHost(Protocol):
    """Trusted host integration; never select this capability from package data."""

    def resolve_review(self, expected: LocalReviewExpectation) -> bytes:
        """Return the exact independently retrieved native event, at most 256 KiB."""
        ...

    def consume(self, operation_id: str, policy_sha256: str) -> bool:
        """Atomically spend the operation across restart; True only for first use."""
        ...


@dataclass(frozen=True, slots=True)
class LocalReviewAuthority:
    """Keep trusted host policy and capabilities outside package-controlled data."""

    policy: LocalReviewPolicy
    host: LocalReviewHost


def _reject(code: str) -> ContractError:
    return ContractError(code, "Trusted local source-review admission was rejected.")


def _text(value: object, *, digest: bool = False) -> str:
    if type(value) is not str or not 1 <= len(value) <= 128:
        raise _reject("local_review_invalid_policy")
    if digest and re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise _reject("local_review_invalid_policy")
    return value


def _candidate_key(value: object) -> tuple[str, str, str]:
    if type(value) is not PackageCandidateIdentity:
        raise _reject("local_review_invalid_candidate")
    return (_text(value.package_id), _text(value.source_revision), _text(value.content_sha256, digest=True))


def _expectation_data(value: LocalReviewExpectation) -> dict[str, object]:
    _require_expectation_type(value)
    return {
        "candidate": _candidate_key(value.candidate),
        "files_sha256": _text(value.files_sha256, digest=True),
        "mode_manifest_sha256": _text(value.mode_manifest_sha256, digest=True),
        "thread_id": _text(value.thread_id),
        "turn_id": _text(value.turn_id),
        "message_id": _text(value.message_id),
        "event_sha256": _text(value.event_sha256, digest=True),
        "report_sha256": _text(value.report_sha256, digest=True),
        "completed_at": value.completed_at,
    }


def _require_expectation_type(value: LocalReviewExpectation) -> None:
    if type(value) is not LocalReviewExpectation:
        raise _reject("local_review_invalid_policy")
    if type(value.completed_at) is not int or value.completed_at < 0:
        raise _reject("local_review_invalid_policy")


def _policy_digest(policy: LocalReviewPolicy, plan: MatchedComparisonPlan) -> str:
    _require_manual_policy(policy)
    _validate_operation_window(policy)
    if _text(policy.plan_sha256, digest=True) != plan.digest:
        raise _reject("local_review_plan_mismatch")
    if not _review_count_allowed(policy.reviews):
        raise _reject("local_review_invalid_policy")
    reviews = [_expectation_data(item) for item in policy.reviews]
    return canonical_json_sha256(_policy_data(policy, reviews))


def _require_manual_policy(policy: LocalReviewPolicy) -> None:
    if type(policy) is not LocalReviewPolicy or policy.purpose != "manual-source-review":
        raise _reject("local_review_policy_required")


def _review_count_allowed(reviews: object) -> bool:
    return type(reviews) is tuple and 1 <= len(reviews) <= 2


def _validate_operation_window(policy: LocalReviewPolicy) -> None:
    for value in (policy.retrieved_at, policy.deadline):
        if not _finite_timestamp(value):
            raise _reject("local_review_invalid_policy")
    if not 0 < policy.deadline - policy.retrieved_at <= 600:
        raise _reject("local_review_invalid_policy")
    if not policy.retrieved_at <= time.time() <= policy.deadline:
        raise _reject("local_review_operation_expired")


def _finite_timestamp(value: object) -> bool:
    return type(value) in (float, int) and math.isfinite(cast(float | int, value))


def _policy_data(policy: LocalReviewPolicy, reviews: list[dict[str, object]]) -> dict[str, object]:
    return {
        "operation_id": _text(policy.operation_id),
        "plan_sha256": policy.plan_sha256,
        "retrieved_at": policy.retrieved_at,
        "deadline": policy.deadline,
        "purpose": policy.purpose,
        "reviews": reviews,
    }


def _contexts(executions: tuple[MatchedCaseExecution, ...]) -> tuple[PluginExecutionContext, ...]:
    if type(executions) is not tuple or len(executions) != 10:
        raise _reject("local_review_invalid_batch")
    result: list[PluginExecutionContext] = []
    for pair in executions:
        if type(pair) is not MatchedCaseExecution:
            raise _reject("local_review_invalid_batch")
        result.extend((_variant_context(pair.baseline), _variant_context(pair.candidate)))
    return tuple(result)


def _variant_context(item: MatchedVariantExecution) -> PluginExecutionContext:
    if type(item) is not MatchedVariantExecution or type(item.plugin_context) is not PluginExecutionContext:
        raise _reject("local_review_invalid_batch")
    return item.plugin_context


_CandidateKey = tuple[str, str, str]


def _check_sources(contexts: tuple[PluginExecutionContext, ...], policy: LocalReviewPolicy) -> None:
    by_candidate = {_candidate_key(item.candidate): item for item in policy.reviews}
    if len(by_candidate) != len(policy.reviews):
        raise _reject("local_review_duplicate_candidate")
    seen = {_confirm_source(context, by_candidate) for context in contexts}
    if seen != set(by_candidate):
        raise _reject("local_review_unused_candidate")


def _confirm_source(
    context: PluginExecutionContext, by_candidate: dict[_CandidateKey, LocalReviewExpectation]
) -> _CandidateKey:
    validation = context.validation
    key = _candidate_key(validation.candidate)
    expected = by_candidate.get(key)
    if expected is None:
        raise _reject("local_review_candidate_mismatch")
    fresh = verify_plugin_package_validation(context.root, validation, source_revision=key[1], policy=context.policy)
    if fresh.status != "pass" or fresh != validation:
        raise _reject("local_review_source_changed")
    if not _resources_match(fresh, expected):
        raise _reject("local_review_resources_mismatch")
    return key


def _resources_match(validation: PluginPackageValidation, expected: LocalReviewExpectation) -> bool:
    file_digest = canonical_json_sha256([item.model_dump(mode="json") for item in validation.files])
    return file_digest == expected.files_sha256 and validation.mode_manifest_sha256 == expected.mode_manifest_sha256


def _unique_pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate event key")
        result[key] = value
    return result


def _event_message(raw: bytes, expected: LocalReviewExpectation) -> None:
    event = _parse_review_event(raw, expected.event_sha256)
    turn = _review_turn(event, expected)
    _require_review_freshness(expected)
    message = _final_review_message(turn, expected.message_id)
    if hashlib.sha256((message + "\n").encode()).hexdigest() != expected.report_sha256:
        raise _reject("local_review_report_mismatch")


def _parse_review_event(raw: bytes, expected_digest: str) -> dict[str, Any]:
    if not _event_transport_matches(raw, expected_digest):
        raise _reject("local_review_transport_changed")
    event = json.loads(raw, object_pairs_hook=_unique_pairs)
    if type(event) is not dict or "policy" in event or "resolver" in event:
        raise _reject("local_review_invalid_origin")
    return event


def _event_transport_matches(raw: object, digest: str) -> bool:
    return type(raw) is bytes and len(raw) <= 262144 and hashlib.sha256(raw).hexdigest() == digest


def _review_turn(event: dict[str, Any], expected: LocalReviewExpectation) -> dict[str, Any]:
    if not _native_thread_matches(event["thread"], expected.thread_id):
        raise _reject("local_review_issuer_mismatch")
    turns = [turn for turn in event["turns"] if turn.get("id") == expected.turn_id]
    if len(turns) != 1:
        raise _reject("local_review_turn_mismatch")
    turn = turns[0]
    _require_completed_turn(turn, expected.completed_at)
    return turn


def _native_thread_matches(thread: dict[str, Any], thread_id: str) -> bool:
    return thread["id"] == thread_id and thread["kind"] == "codex"


def _require_completed_turn(turn: dict[str, Any], completed_at: int) -> None:
    if turn["status"] != "completed" or turn["error"] is not None:
        raise _reject("local_review_incomplete")
    if type(turn["completedAt"]) is not int or turn["completedAt"] != completed_at:
        raise _reject("local_review_completion_mismatch")


def _require_review_freshness(expectation: LocalReviewExpectation) -> None:
    if not 0 <= time.time() - expectation.completed_at <= 3600:
        raise _reject("local_review_stale")


def _final_review_message(turn: dict[str, Any], message_id: str) -> str:
    messages = [item for item in turn["items"] if item.get("id") == message_id]
    if len(messages) != 1:
        raise _reject("local_review_message_mismatch")
    message = messages[0]
    if not _message_is_final(message):
        raise _reject("local_review_not_final")
    return message["text"]


def _message_is_final(message: dict[str, Any]) -> bool:
    return message["type"] == "agentMessage" and message["phase"] == "final_answer" and type(message["text"]) is str


async def execute_reviewed_matched_lane(
    plan: object,
    lane: str,
    calibrations: tuple[object, object],
    executions: tuple[MatchedCaseExecution, ...],
    *,
    authority: LocalReviewAuthority,
) -> MatchedExecutionReceipt:
    """Require the host's source-review admission before running the existing executor."""
    parsed = _admit_reviewed_batch(plan, executions, authority)
    return await execute_matched_lane(parsed, lane, calibrations, executions)


def _admit_reviewed_batch(
    plan: object, executions: tuple[MatchedCaseExecution, ...], authority: LocalReviewAuthority
) -> MatchedComparisonPlan:
    try:
        if type(authority) is not LocalReviewAuthority:
            raise _reject("local_review_policy_required")
        policy, host = authority.policy, authority.host
        parsed = MatchedComparisonPlan.model_validate(plan)
        _consume_review_operation(parsed, executions, policy, host)
    except ContractError:
        raise
    except (OSError, RuntimeError, AttributeError, KeyError, IndexError, TypeError, ValueError, RecursionError):
        raise _reject("local_review_admission_failed") from None
    return parsed


def _consume_review_operation(
    plan: MatchedComparisonPlan,
    executions: tuple[MatchedCaseExecution, ...],
    policy: LocalReviewPolicy,
    host: LocalReviewHost,
) -> None:
    digest = _policy_digest(policy, plan)
    contexts = _contexts(executions)
    _check_sources(contexts, policy)
    _confirm_reviews(host, policy.reviews)
    _check_sources(contexts, policy)
    _require_unchanged_policy(policy, plan, digest)
    if host.consume(policy.operation_id, digest) is not True:
        raise _reject("local_review_consumption_rejected")
    _check_consumed_operation(contexts, policy, plan, digest)


def _confirm_reviews(host: LocalReviewHost, expectations: tuple[LocalReviewExpectation, ...]) -> None:
    for expected in expectations:
        _event_message(host.resolve_review(expected), expected)


def _check_consumed_operation(
    contexts: tuple[PluginExecutionContext, ...], policy: LocalReviewPolicy, plan: MatchedComparisonPlan, digest: str
) -> None:
    _check_sources(contexts, policy)
    for expected in policy.reviews:
        _require_review_freshness(expected)
    _require_unchanged_policy(policy, plan, digest)


def _require_unchanged_policy(policy: LocalReviewPolicy, plan: MatchedComparisonPlan, digest: str) -> None:
    if _policy_digest(policy, plan) != digest:
        raise _reject("local_review_policy_changed")


__all__ = [
    "LocalReviewAuthority",
    "LocalReviewExpectation",
    "LocalReviewHost",
    "LocalReviewPolicy",
    "execute_reviewed_matched_lane",
]
