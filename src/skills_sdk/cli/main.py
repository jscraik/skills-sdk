from __future__ import annotations

import argparse
import json
import os
import stat
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from skills_sdk.cli._arguments import build_parser
from skills_sdk.cli._evaluation_commands import _run_local_evaluation
from skills_sdk.cli._quality_commands import (
    _ContextReadLimitExceeded,
    _intake_admitted,
    _read_legacy_context,
    _run_content_review,
    _run_local_check,
    _run_quality_check,
    _unsupported_intake_read,
    _UnsupportedContextRead,
)
from skills_sdk.cli.display import (
    _print_copy_comparison,
    _print_maintenance_result,
    print_human,
)
from skills_sdk.cli.display import (
    _print_result as _print_result,
)
from skills_sdk.cli.plugin import PLUGIN_COMMANDS, run_plugin_command
from skills_sdk.cli.routes import DISCOVERY_ONLY_EXIT, reject_discovery_only

if TYPE_CHECKING:
    from skills_sdk.models.maintenance import EntrypointMaintenanceResult
    from skills_sdk.models.pr_sweep import PrSweepValidationResult
    from skills_sdk.validation import SkillValidationPolicy
    from skills_sdk.validation.developer_metadata import DeveloperMetadataCheck

_MAX_INTAKE_CONTEXT_BYTES = 1_048_576


def _reject_duplicate_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object while rejecting duplicate member names."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate intake context member")
        result[key] = value
    return result


def _open_intake_context(path: Path) -> int:
    """Open a context file without following any path component."""
    directory_flags, file_flags = _context_open_flags()
    if ".." in path.parts:
        raise ValueError("parent traversal is not allowed in an intake context path")
    return _open_context_leaf(path.absolute(), directory_flags, file_flags)


def _context_flag(name: str) -> int:
    value = getattr(os, name, None)
    if not isinstance(value, int) or value == 0:
        raise _UnsupportedContextRead("safe descriptor-relative context reads are unavailable")
    return value


def _context_open_flags() -> tuple[int, int]:
    directory = _context_flag("O_DIRECTORY")
    nofollow = _context_flag("O_NOFOLLOW")
    nonblock = _context_flag("O_NONBLOCK")
    if not {os.open, os.stat}.issubset(os.supports_dir_fd) or os.stat not in os.supports_follow_symlinks:
        raise _UnsupportedContextRead("safe descriptor-relative context reads are unavailable")
    return os.O_RDONLY | directory | nofollow, os.O_RDONLY | nonblock | nofollow


def _open_context_leaf(absolute: Path, directory_flags: int, file_flags: int) -> int:
    parent = os.open(absolute.anchor, directory_flags)
    try:
        for component in absolute.parent.parts[1:]:
            child = os.open(component, directory_flags, dir_fd=parent)
            os.close(parent)
            parent = child
        leaf = os.stat(absolute.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(leaf.st_mode):
            raise ValueError("invalid intake context file")
        return os.open(absolute.name, file_flags, dir_fd=parent)
    finally:
        os.close(parent)


def _read_intake_context(path: Path, *, max_bytes: int = _MAX_INTAKE_CONTEXT_BYTES) -> bytes:
    """Read one bounded, regular, no-follow intake context file."""
    descriptor = _open_intake_context(path)
    try:
        return _capture_context(descriptor, max_bytes)
    finally:
        os.close(descriptor)


def _capture_context(descriptor: int, max_bytes: int) -> bytes:
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("invalid intake context file")
    _check_context_size(before.st_size, max_bytes)
    payload = _read_context_bytes(descriptor, max_bytes + 1)
    after = os.fstat(descriptor)
    _check_context_size(len(payload), max_bytes)
    if _context_snapshot(before) != _context_snapshot(after):
        raise ValueError("invalid intake context file")
    return payload


def _check_context_size(size: int, max_bytes: int) -> None:
    if size > max_bytes:
        raise _ContextReadLimitExceeded("context file exceeds the command read budget")


def _context_snapshot(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_size, info.st_mtime_ns, info.st_ino


def _read_context_bytes(descriptor: int, remaining: int) -> bytes:
    chunks: list[bytes] = []
    while remaining > 0:
        chunk = os.read(descriptor, min(65_536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_json_context(path: Path, *, max_bytes: int | None = None) -> Any:
    payload = _read_intake_context(path) if max_bytes is None else _read_intake_context(path, max_bytes=max_bytes)
    return json.loads(payload.decode("utf-8"), object_pairs_hook=_reject_duplicate_members)


def _maintain_entrypoint(arguments: argparse.Namespace) -> int:
    """Run the bounded host-maintenance command and return its exit status."""
    result = _maintenance_result(arguments)
    if arguments.json_output:
        print(json.dumps(result.model_dump(mode="json"), sort_keys=True))
    else:
        _print_maintenance_result(result)
    return 0 if result.status in {"matching", "repaired"} else 2


def _maintenance_result(arguments: argparse.Namespace) -> EntrypointMaintenanceResult:
    from skills_sdk.models.maintenance import EntrypointMaintenanceBlocker, EntrypointMaintenanceResult

    try:
        return _request_maintenance(arguments)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        return EntrypointMaintenanceResult(
            status="blocked",
            blocker=EntrypointMaintenanceBlocker(code="entrypoint_maintenance_blocked", message=str(exc)),
        )


def _request_maintenance(arguments: argparse.Namespace) -> EntrypointMaintenanceResult:
    from skills_sdk.host.entrypoint import EntrypointRequest, check_entrypoint, repair_entrypoint

    request = EntrypointRequest(
        source=arguments.source,
        target=arguments.target,
        backup_root=arguments.backup_root,
        expected_source=arguments.expected_source,
        expected_current=arguments.expected_current,
        supporting_document=arguments.supporting_document,
    )
    return repair_entrypoint(request) if arguments.apply else check_entrypoint(request)


def _prepare_invocation(arguments: argparse.Namespace) -> int:
    """Preview or write the host settings a skill's invocation field implies; exit 2 when blocked."""
    from skills_sdk.host.invocation import InvocationError, prepare_invocation

    try:
        result = prepare_invocation(arguments.skill_root, apply=arguments.apply)
    except InvocationError as error:
        return _print_invocation_blocker(error)
    verb = "wrote" if result.applied else "would write"
    print_human(f"prepare-invocation: {result.mode}")
    print_human("\n".join(f"  {verb} {name}" for name in result.changed) or "  host settings already agree")
    return 0


def _print_invocation_blocker(error: Exception) -> int:
    written = getattr(error, "written", ())
    done = f"\n  already written: {', '.join(written)}" if written else ""
    print_human(f"prepare-invocation: blocked\n  {getattr(error, 'code', '')}: {getattr(error, 'path', '')}{done}")
    return 2


def _verify(arguments: argparse.Namespace) -> int:
    """Run a selected verification and render its result."""
    verification = _run_verification(arguments)
    if arguments.json_output:
        print(json.dumps(verification.model_dump(mode="json"), sort_keys=True))
    else:
        print_human(f"verify {arguments.verify_command}: {verification.status}")
        for finding in verification.findings:
            print_human(f"  {finding.code}: {finding.message}")
    return 0 if verification.status == "pass" else 2


def _run_verification(arguments: argparse.Namespace) -> PrSweepValidationResult:
    from skills_sdk.validation import validate_pr_sweep_dirty_closeout, validate_recurring_findings

    if arguments.verify_command == "recurring-findings":
        return validate_recurring_findings(arguments.ledger)
    return validate_pr_sweep_dirty_closeout(
        arguments.repo_root, ledger_path=arguments.ledger, require_clean=arguments.require_clean
    )


def _evaluation_command(arguments: argparse.Namespace) -> int:
    """Dispatch evaluation lanes without changing their distinct evidence claims."""
    if arguments.eval_command == "observed-calibration" or arguments.eval_command.startswith("matched-"):
        from skills_sdk.cli.matched import run_evidence

        return run_evidence(arguments, _read_intake_context, _reject_duplicate_members)
    return _run_local_evaluation(arguments, _read_json_context, _print_result)


def _compare_copy(arguments: argparse.Namespace) -> int:
    from skills_sdk.validation.runtime_copy import compare_runtime_copy

    comparison = compare_runtime_copy(arguments.source_root, arguments.runtime_root, arguments.source_revision)
    if arguments.json_output:
        print(json.dumps(comparison.model_dump(mode="json"), sort_keys=True))
    else:
        _print_copy_comparison(comparison)
    return 0 if comparison.status == "pass" else 2


def _quality_check(arguments: argparse.Namespace) -> int:
    return _run_quality_check(arguments, _read_json_context)


def _content_review(arguments: argparse.Namespace) -> int:
    return _run_content_review(arguments, _read_json_context, _print_result)


def _check_developer_metadata(arguments: argparse.Namespace) -> int:
    try:
        result = _developer_metadata_result(arguments)
    except ValueError as error:
        print_human(f"check-developer-metadata: blocked ({error})")
        return 2
    _print_developer_metadata(result)
    return 0 if result.passed else 2


def _developer_metadata_result(arguments: argparse.Namespace) -> DeveloperMetadataCheck:
    from skills_sdk.validation.developer_metadata import (
        DeveloperMetadataFormat,
        DeveloperProfile,
        check_developer_metadata,
    )

    profile = DeveloperProfile(arguments.author, arguments.email, arguments.url, arguments.category)
    mode = DeveloperMetadataFormat(arguments.format)
    return check_developer_metadata(arguments.package_root, mode, profile, read=_read_intake_context)


def _print_developer_metadata(result: DeveloperMetadataCheck) -> None:
    status = "pass" if result.passed else "blocked"
    print_human(f"check-developer-metadata: {status}")
    if not result.category_supported:
        print_human("  category: not supported by the portable plugin manifest")
    for finding in result.findings:
        location = f"{finding.file} {finding.field}".rstrip()
        print_human(f"  {location}: {finding.code}")


def _managed_plugin(args: argparse.Namespace) -> int:
    from skills_sdk.host.managed_report import PENDING, Expectations, inspect
    from skills_sdk.models.managed_plugin_report import encode_managed_plugin_report
    from skills_sdk.validation.developer_metadata import DeveloperProfile

    try:
        profile = DeveloperProfile(args.author, args.email, args.url, args.category)
        expected = Expectations(profile, _read_intake_context)
        result = inspect(args.root, args.source_revision, expected, args.delivered_root)
    except (OSError, ValueError, RecursionError):
        result = {"status": "blocked", "error": "invalid_profile_or_unsafe_capture", "mechanical": {}}
    report = {**result, "format_version": 1, "staging_ready": False, "outstanding": PENDING}
    print(encode_managed_plugin_report(report))
    return 0 if result["status"] == "pass" else 2


_SERVICE_COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "check-quality": _quality_check,
    "review-content": _content_review,
    "verify": _verify,
    "maintain-entrypoint": _maintain_entrypoint,
    "prepare-invocation": _prepare_invocation,
    "compare-copy": _compare_copy,
    "check-managed-plugin": _managed_plugin,
    "check-developer-metadata": _check_developer_metadata,
    "eval": _evaluation_command,
}


def main(argv: Sequence[str] | None = None) -> int:
    """Run implemented commands and reject discovery-only routes explicitly."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.command == "advise-fm":
        from skills_sdk.cli.fm_advisory import run

        return run(arguments, _read_intake_context)
    discovery_status = reject_discovery_only(arguments)
    if discovery_status is not None:
        return discovery_status
    return _dispatch(arguments, parser)


def _dispatch(arguments: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    command = arguments.command
    if command in _SERVICE_COMMANDS:
        return _SERVICE_COMMANDS[command](arguments)
    if command == "check-local":
        return _run_local_check(arguments, parser, _read_json_context)
    if command in PLUGIN_COMMANDS:
        return run_plugin_command(arguments, _read_intake_context, _reject_duplicate_members)
    if command in {"intake", "validate", "build"}:
        return _package_command(arguments, parser)
    return DISCOVERY_ONLY_EXIT


def _package_command(arguments: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    policy = _validation_policy(arguments)
    if arguments.command == "intake":
        return _run_intake(arguments, parser, policy)
    if arguments.command == "validate":
        return _run_validation(arguments, policy)
    return _run_build(arguments, policy)


def _validation_policy(arguments: argparse.Namespace) -> SkillValidationPolicy:
    from skills_sdk.validation import SkillValidationPolicy

    return SkillValidationPolicy(
        max_entrypoint_lines=arguments.max_entrypoint_lines,
        max_reference_depth=arguments.max_reference_depth,
        required_files=tuple(arguments.require_file),
        check_reference_content=arguments.check_reference_content,
    )


def _run_intake(arguments: argparse.Namespace, parser: argparse.ArgumentParser, policy: SkillValidationPolicy) -> int:
    from skills_sdk.intake import intake_skill_package

    try:
        context = _read_legacy_context(arguments.context, _read_json_context, parser)
    except _UnsupportedContextRead:
        return _print_unsupported_context(arguments.json_output)
    result = intake_skill_package(arguments.package_root, context, policy=policy)
    _print_result(arguments.command, result, json_output=arguments.json_output)
    return 0 if _intake_admitted(result) else 2


def _print_unsupported_context(json_output: bool) -> int:
    blocker = _unsupported_intake_read()
    if json_output:
        print(json.dumps(blocker.model_dump(mode="json"), sort_keys=True))
    else:
        print_human("intake: blocked")
        print_human(f"  {blocker.code}: {blocker.message}")
    return 2


def _run_validation(arguments: argparse.Namespace, policy: SkillValidationPolicy) -> int:
    from skills_sdk.validation import validate_skill_package

    result = validate_skill_package(
        arguments.package_root, source_revision=arguments.source_revision or "", policy=policy
    )
    _print_result(arguments.command, result, json_output=arguments.json_output)
    return 0 if result.status == "pass" else 2


def _run_build(arguments: argparse.Namespace, policy: SkillValidationPolicy) -> int:
    from skills_sdk.packaging import build_skill_package

    result = build_skill_package(arguments.package_root, source_revision=arguments.source_revision or "", policy=policy)
    _print_result(arguments.command, result, json_output=arguments.json_output)
    return 0 if result.status == "built" else 2


if __name__ == "__main__":
    raise SystemExit(main())
