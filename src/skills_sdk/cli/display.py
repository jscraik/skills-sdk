"""Render CLI receipts and keep untrusted output safe for terminals."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from skills_sdk.models.local_check import BlockedStage, LocalCheckResult, StageReceipt
    from skills_sdk.models.maintenance import EntrypointMaintenanceResult, RuntimeCopyComparison
    from skills_sdk.models.packaging import PackageReceiptBlocker
    from skills_sdk.models.quality_workflow import LocalCheckResultV2


def _visible_escape(character: str) -> str:
    """Render one nonprintable code point as an ASCII escape."""
    codepoint = ord(character)
    if codepoint <= 0xFF:
        return f"\\x{codepoint:02x}"
    if codepoint <= 0xFFFF:
        return f"\\u{codepoint:04x}"
    return f"\\U{codepoint:08x}"


def terminal_safe_text(value: object) -> str:
    """Preserve printable text while exposing terminal-active characters."""
    return "".join(
        character
        if character.isprintable() and unicodedata.category(character) not in {"Cc", "Cf"}
        else _visible_escape(character)
        for character in str(value)
    )


def print_human(value: object, *, file: TextIO | None = None) -> None:
    """Print one display-safe human-output line."""
    print(terminal_safe_text(value), file=file)


def _human_findings(command: str, result: Any) -> tuple[Any, ...]:
    """Return findings suitable for the human-readable command output."""
    if command in {
        "validate",
        "review-content",
        "scenario-quality",
        "scenario-coverage",
        "scorer-quality",
        "scorer-calibration",
    }:
        return tuple(result.findings)
    return (result.blocker,) if result.blocker is not None else ()


def _print_result(command: str, result: Any, *, json_output: bool) -> None:
    """Print a validation or build result in the requested output format."""
    if json_output:
        print(json.dumps(result.model_dump(mode="json"), sort_keys=True))
        return
    _print_candidate_header(command, result)
    if command == "intake":
        _show_decision(result)
    for finding in _human_findings(command, result):
        _print_finding(finding)
    if command == "selected-case":
        _print_selected_cases(result.case_results)


def _print_candidate_header(command: str, result: Any) -> None:
    package_id = result.candidate.package_id if result.candidate is not None else "unresolved-candidate"
    print_human(f"{command}: {result.status} ({package_id})")


def _print_selected_cases(cases: Sequence[Any]) -> None:
    for case in cases:
        _print_case(case)


def _print_finding(finding: Any) -> None:
    references = ", ".join(finding.evidence_refs)
    suffix = f" [{references}]" if references else ""
    print_human(f"  {finding.code}: {finding.message}{suffix}")


def _print_case(case: Any) -> None:
    print_human(f"  case {case.case_id}: {case.status}")
    if case.missing_signals:
        print_human(f"    missing_signals: {', '.join(case.missing_signals)}")
    if case.forbidden_commands_observed:
        print_human(f"    forbidden_commands_observed: {', '.join(case.forbidden_commands_observed)}")
    if case.blocker is not None:
        print_human(f"    {case.blocker.code}: {case.blocker.message}")


def _print_maintenance_result(result: EntrypointMaintenanceResult) -> None:
    print_human(f"maintain-entrypoint: {result.status}")
    if result.blocker is not None:
        print_human(f"  {result.blocker.code}: {result.blocker.message}")
    if result.backup_name is not None:
        print_human(f"  backup: {result.backup_name}")
    if result.recovery_name is not None:
        print_human(f"  recovery: {result.recovery_name}")


def _print_copy_comparison(comparison: RuntimeCopyComparison) -> None:
    print_human(f"compare-copy: {comparison.status}")
    for label, validation in (("source", comparison.source), ("runtime", comparison.runtime)):
        for finding in validation.findings:
            print_human(f"  {label}: {finding.code}: {finding.message}")
    for path in comparison.different_paths:
        print_human(f"  different: {path}")


def _show_local_stages(
    result: LocalCheckResult,
    stages: Sequence[tuple[str, StageReceipt]],
    blocked_stage: BlockedStage | None,
    blocker: PackageReceiptBlocker | None,
) -> None:
    print_human(f"local-check: {result.status}")
    for name, receipt in stages:
        print_human(f"  {name}: {receipt.status}")
    if blocked_stage:
        print_human(f"  blocked_stage: {blocked_stage}")
        _show_legacy_failure(stages, blocked_stage)
    if blocker is not None:
        print_human(f"  {blocker.code}: {blocker.message}")


def _show_legacy_failure(stages: Sequence[tuple[str, StageReceipt]], blocked_stage: BlockedStage) -> None:
    if stages and blocked_stage != "candidate_changed":
        receipt = stages[-1][1]
        _show_decision(receipt)
        _show_findings(getattr(receipt, "findings", ()))
        _show_receipt_blocker(receipt)


def _show_decision(receipt: object) -> None:
    decision = getattr(receipt, "decision", None)
    if decision is not None:
        print_human(f"  decision: {decision.decision.value}")
        for code in decision.blocker_codes:
            print_human(f"  decision_blocker: {code}")


def _show_findings(findings: Any) -> None:
    for finding in findings:
        print_human(f"  {finding.code}: {finding.message}")


def _show_receipt_blocker(receipt: object) -> None:
    blocker = getattr(receipt, "blocker", None)
    if blocker is not None:
        print_human(f"  {blocker.code}: {blocker.message}")


def _show_quality_result(result: LocalCheckResultV2) -> None:
    print_human(f"check-quality: {result.status}")
    if result.blocker is not None:
        print_human(f"  {result.blocked_stage}: {result.blocker.code}: {result.blocker.message}")
    if not _shows_stage_failure(result):
        return
    receipt = result.stages[-1].receipt
    _show_decision(receipt)
    validation = getattr(receipt, "validation", None)
    _show_findings(getattr(receipt, "findings", None) or getattr(validation, "findings", ()))
    _show_receipt_blocker(receipt)


def _shows_stage_failure(result: LocalCheckResultV2) -> bool:
    return (
        bool(result.stages)
        and result.blocked_stage not in {None, "candidate_changed", "final-capture"}
        and result.stages[-1].name == result.blocked_stage
    )
