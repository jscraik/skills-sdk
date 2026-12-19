"""CLI orchestration and rendering for local checks and supplied content reviews."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from skills_sdk.cli.display import _show_local_stages, _show_quality_result, print_human

if TYPE_CHECKING:
    from skills_sdk.models.intake import SkillPackageIntakeContext, SkillPackageIntakeReceipt
    from skills_sdk.models.local_check import BlockedStage, LocalCheckResult, StageName, StageReceipt
    from skills_sdk.models.packaging import PackageReceiptBlocker
    from skills_sdk.models.quality_workflow import LocalCheckResultV2


class _UnsupportedContextRead(OSError):
    """Safe context traversal is unavailable on this host."""


type _Stages = list[tuple[StageName, StageReceipt]]
type _QualityChecks = tuple[tuple[StageName, Callable[[], StageReceipt]], ...]


class _ContextReadLimitExceeded(ValueError):
    """The supplied regular file exceeds this command's read budget."""


class _JSONReader(Protocol):
    def __call__(self, path: Path, *, max_bytes: int | None = None) -> Any: ...


class _ReceiptPrinter(Protocol):
    def __call__(self, command: str, result: Any, *, json_output: bool) -> None: ...


def _read_legacy_context(
    path: Path, read_json: _JSONReader, parser: argparse.ArgumentParser
) -> SkillPackageIntakeContext:
    from pydantic import ValidationError

    from skills_sdk.core.errors import ContractError

    try:
        return _parse_legacy_context(read_json(path))
    except _UnsupportedContextRead:
        raise
    except (ContractError, OSError, RecursionError, UnicodeDecodeError, ValueError, ValidationError):
        parser.error("invalid intake context")


def _parse_legacy_context(payload: object) -> SkillPackageIntakeContext:
    from skills_sdk.core.schema_registry import SchemaRegistry
    from skills_sdk.models.intake import SkillPackageIntakeContext

    SchemaRegistry().validate("skill-package-intake-context.v1", payload)
    return SkillPackageIntakeContext.model_validate(payload)


def _unsupported_intake_read() -> PackageReceiptBlocker:
    from skills_sdk.models.packaging import PackageReceiptBlocker

    return PackageReceiptBlocker(
        code="unsupported_context_read",
        message="safe descriptor-relative intake context reads are unavailable",
        evidence_refs=("docs/compatibility.md",),
    )


def _intake_admitted(receipt: SkillPackageIntakeReceipt) -> bool:
    decision = receipt.decision
    return receipt.status == "normalized" and decision is not None and decision.decision.value == "admit"


def _run_local_check(arguments: argparse.Namespace, parser: argparse.ArgumentParser, read_json: _JSONReader) -> int:
    from skills_sdk.intake import intake_skill_package

    try:
        context = _read_legacy_context(arguments.context, read_json, parser)
    except _UnsupportedContextRead:
        return _emit_local_check([], "context", arguments.json_output, _unsupported_intake_read())
    intake = intake_skill_package(arguments.package_root, context)
    stages: _Stages = [("intake", intake)]
    blocked = _run_quality_stages(arguments, context.source_revision, stages, intake)
    return _emit_local_check(stages, blocked, arguments.json_output)


def _run_quality_stages(
    arguments: argparse.Namespace, revision: str, stages: _Stages, intake: SkillPackageIntakeReceipt
) -> BlockedStage | None:
    if not _intake_admitted(intake):
        return "intake"
    for name, check in _quality_stages(arguments, revision):
        receipt = check()
        stages.append((name, receipt))
        if receipt.candidate != intake.candidate:
            return "candidate_changed"
        if receipt.status != "pass":
            return name
    return None


def _quality_stages(arguments: argparse.Namespace, revision: str) -> _QualityChecks:
    from skills_sdk.evaluation import assess_scorer_calibration, assess_scorer_quality
    from skills_sdk.validation import validate_skill_package

    root = arguments.package_root
    return (
        ("validate", partial(validate_skill_package, root, source_revision=revision)),
        ("scenario-quality", _scenario_quality_check(root, revision, arguments.scenario_set)),
        ("scorer-quality", partial(assess_scorer_quality, root, source_revision=revision)),
        ("scorer-calibration", partial(assess_scorer_calibration, root, source_revision=revision)),
    )


def _scenario_quality_check(root: Path, revision: str, scenario_set: str) -> Callable[[], StageReceipt]:
    from skills_sdk.evaluation import assess_scenario_quality

    check = partial(
        assess_scenario_quality, root, source_revision=revision, scenario_set_id=scenario_set, contract_version="v2"
    )
    return cast("Callable[[], StageReceipt]", check)


def _emit_local_check(
    stages: _Stages,
    blocked_stage: BlockedStage | None,
    json_output: bool,
    blocker: PackageReceiptBlocker | None = None,
) -> int:
    result = _local_check_result(stages, blocked_stage, blocker)
    if json_output:
        print(json.dumps(result.model_dump(mode="json"), sort_keys=True))
    else:
        _show_local_stages(result, stages, blocked_stage, blocker)
    return 2 if blocked_stage else 0


def _local_check_result(
    stages: _Stages,
    blocked_stage: BlockedStage | None,
    blocker: PackageReceiptBlocker | None,
) -> LocalCheckResult:
    from skills_sdk.models.local_check import LocalCheckResult, LocalCheckStage

    return LocalCheckResult(
        status="blocked" if blocked_stage else "local_checks_passed",
        candidate=stages[0][1].candidate if stages else None,
        blocked_stage=blocked_stage,
        stages=tuple(LocalCheckStage(name=name, receipt=receipt) for name, receipt in stages),
        blocker=blocker,
    )


def _read_assessment(path: Path, read_json: _JSONReader) -> Any:
    from skills_sdk.models.content_review import CONTENT_REVIEW_ASSESSMENT_MAX_BYTES

    return read_json(path, max_bytes=CONTENT_REVIEW_ASSESSMENT_MAX_BYTES)


def _run_quality_check(arguments: argparse.Namespace, read_json: _JSONReader) -> int:
    try:
        request = read_json(arguments.request)
        assessment = _read_assessment(arguments.assessment, read_json) if arguments.assessment is not None else None
    except (OSError, ValueError, RecursionError):
        result = _quality_input_blocker()
    else:
        result = _check_quality(arguments, request, assessment)
    if arguments.json_output:
        print(json.dumps(result.model_dump(mode="json"), sort_keys=True))
    else:
        _show_quality_result(result)
    return 0 if result.status == "local_checks_passed" else 2


def _quality_input_blocker() -> LocalCheckResultV2:
    from skills_sdk.models.packaging import PackageReceiptBlocker
    from skills_sdk.models.quality_workflow import LocalCheckResultV2

    return LocalCheckResultV2(
        status="blocked",
        request=None,
        blocked_stage="request",
        blocker=PackageReceiptBlocker(
            code="invalid_quality_input", message="Quality inputs require bounded no-follow JSON files."
        ),
    )


def _check_quality(arguments: argparse.Namespace, request: Any, assessment: Any) -> LocalCheckResultV2:
    import asyncio

    from skills_sdk.evaluation import check_local_quality

    return asyncio.run(
        check_local_quality(
            arguments.package_root, request, baseline_root=arguments.baseline_root, assessment=assessment
        )
    )


def _run_content_review(arguments: argparse.Namespace, read_json: _JSONReader, emit: _ReceiptPrinter) -> int:
    try:
        assessment = _read_assessment(arguments.assessment, read_json)
    except (_UnsupportedContextRead, _ContextReadLimitExceeded) as error:
        return _content_read_blocker(error, arguments.json_output)
    except (OSError, ValueError, RecursionError):
        assessment = None
    return _show_content_review(arguments, assessment, emit)


def _show_content_review(arguments: argparse.Namespace, assessment: object, emit: _ReceiptPrinter) -> int:
    from skills_sdk.validation import assess_content_review

    result = assess_content_review(
        arguments.package_root, source_revision=arguments.source_revision, assessment=assessment
    )
    emit("review-content", result, json_output=arguments.json_output)
    return 0 if result.status == "pass" else 2


def _content_read_blocker(error: Exception, json_output: bool) -> int:
    from skills_sdk.models.packaging import PackageReceiptBlocker

    code, message = _content_read_diagnostic(error)
    blocker = PackageReceiptBlocker(code=code, message=message, evidence_refs=("docs/compatibility.md",))
    if json_output:
        print(json.dumps(blocker.model_dump(mode="json"), sort_keys=True))
    else:
        print_human("review-content: blocked")
        print_human(f"  {blocker.code}: {blocker.message}")
    return 2


def _content_read_diagnostic(error: Exception) -> tuple[str, str]:
    if isinstance(error, _UnsupportedContextRead):
        return "unsupported_context_read", "safe descriptor-relative assessment reads are unavailable"
    return "content_review_input_limit", "assessment JSON exceeds the eight MiB read budget"
