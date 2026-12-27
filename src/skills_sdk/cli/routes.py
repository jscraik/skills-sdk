"""Machine-readable CLI route capability registry.

Agents previously had to infer implemented vs discovery-only status from
prose in docs/cli.md. Silent exit 0 on inventory/package/project/tessl made
unimplemented routes look successful. This module is the single source of
truth for route capability; tests assert every argparse route is classified.
"""

from __future__ import annotations

import argparse
import re
import sys
from enum import StrEnum
from pathlib import Path
from typing import Final

COMMAND_HELP: Final[dict[str, str]] = {
    "inventory": "discovery-only: reserved source-inventory boundary (exits 3)",
    "intake": "run read-only package intake and normalization",
    "check-local": "run read-only intake and candidate-bound local checks",
    "validate": "run package contract validation",
    "build": "build an immutable package candidate",
    "eval": "run candidate-bound evaluation lanes",
    "package": "discovery-only: reserved package-preparation boundary (exits 3)",
    "project": "discovery-only: reserved runtime-projection boundary (exits 3)",
    "verify": "verify candidate-bound evidence",
}

_TESSL_DISCOVERY_HELP: Final[dict[str, str]] = {
    "prepare": "prepare a candidate-bound Tessl payload",
    "verify": "verify a prepared Tessl payload",
}


class RouteCapability(StrEnum):
    """What invoking a parsed route does."""

    IMPLEMENTED = "implemented"
    """Runs a real local service and reports its result."""

    WRITE_GATED = "write_gated"
    """May mutate the host only with an explicit apply flag."""

    DISCOVERY_ONLY = "discovery_only"
    """Parses and exits without performing the named lifecycle work."""


# Keys are "command" or "command:subcommand". Keep this table exhaustive:
# tests/test_cli_route_capabilities.py fails when argparse grows a route
# that is missing here, or when a discovery-only route gains a silent handler.
ROUTE_CAPABILITIES: Final[dict[str, RouteCapability]] = {
    "advise-fm": RouteCapability.IMPLEMENTED,
    "inventory": RouteCapability.DISCOVERY_ONLY,
    "package": RouteCapability.DISCOVERY_ONLY,
    "project": RouteCapability.DISCOVERY_ONLY,
    **{f"tessl:{name}": RouteCapability.DISCOVERY_ONLY for name in _TESSL_DISCOVERY_HELP},
    "intake": RouteCapability.IMPLEMENTED,
    "validate": RouteCapability.IMPLEMENTED,
    "build": RouteCapability.IMPLEMENTED,
    "check-local": RouteCapability.IMPLEMENTED,
    "check-quality": RouteCapability.IMPLEMENTED,
    "review-content": RouteCapability.IMPLEMENTED,
    "compare-copy": RouteCapability.IMPLEMENTED,
    "validate-plugin": RouteCapability.IMPLEMENTED,
    "check-managed-plugin": RouteCapability.IMPLEMENTED,
    "check-developer-metadata": RouteCapability.IMPLEMENTED,
    "normalize-plugin": RouteCapability.IMPLEMENTED,
    "check-plugin-presentation": RouteCapability.IMPLEMENTED,
    "check-plugin-quality": RouteCapability.IMPLEMENTED,
    "verify:recurring-findings": RouteCapability.IMPLEMENTED,
    "verify:pr-sweep-dirty-closeout": RouteCapability.IMPLEMENTED,
    "eval:scenario-quality": RouteCapability.IMPLEMENTED,
    "eval:scenario-coverage": RouteCapability.IMPLEMENTED,
    "eval:scorer-quality": RouteCapability.IMPLEMENTED,
    "eval:scorer-calibration": RouteCapability.IMPLEMENTED,
    "eval:selected-case": RouteCapability.IMPLEMENTED,
    "eval:observed-calibration": RouteCapability.IMPLEMENTED,
    "eval:matched-assessment": RouteCapability.IMPLEMENTED,
    "eval:matched-calibration": RouteCapability.IMPLEMENTED,
    "eval:matched-cloud": RouteCapability.IMPLEMENTED,
    "eval:matched-cloud-regression": RouteCapability.IMPLEMENTED,
    "eval:matched-handoff": RouteCapability.IMPLEMENTED,
    "eval:matched-local": RouteCapability.IMPLEMENTED,
    "eval:matched-regression": RouteCapability.IMPLEMENTED,
    "maintain-entrypoint": RouteCapability.WRITE_GATED,
    "prepare-invocation": RouteCapability.WRITE_GATED,
}

DISCOVERY_ONLY_EXIT: Final[int] = 3


def route_key(command: str | None, *, subcommand: str | None = None) -> str | None:
    """Return the registry key for a top-level command and optional subcommand."""
    if command is None:
        return None
    if subcommand:
        return f"{command}:{subcommand}"
    return command


def capability_for(command: str | None, *, subcommand: str | None = None) -> RouteCapability | None:
    """Look up capability for a parsed route, preferring the subcommand key."""
    if command is None:
        return None
    if subcommand is not None:
        keyed = ROUTE_CAPABILITIES.get(f"{command}:{subcommand}")
        if keyed is not None:
            return keyed
    return ROUTE_CAPABILITIES.get(command)


def _subcommand_for(arguments: argparse.Namespace) -> str | None:
    """Return the nested route name when a parent command requires one."""
    for attr in ("eval_command", "verify_command", "tessl_command"):
        value = getattr(arguments, attr, None)
        if isinstance(value, str) and value:
            return value
    return None


def reject_discovery_only(arguments: argparse.Namespace) -> int | None:
    """Fail loudly when a discovery-only route is invoked as if it were real work."""
    subcommand = _subcommand_for(arguments)
    capability = capability_for(arguments.command, subcommand=subcommand)
    if capability is not RouteCapability.DISCOVERY_ONLY:
        return None
    _print_discovery_status(arguments.command, subcommand)
    return DISCOVERY_ONLY_EXIT


def _print_discovery_status(command: str, subcommand: str | None) -> None:
    route = command if subcommand is None else f"{command} {subcommand}"
    print(
        f"discovery-only: `{route}` is a reserved CLI boundary and does not perform "
        "lifecycle work. See docs/cli.md and skills_sdk.cli.routes.ROUTE_CAPABILITIES.",
        file=sys.stderr,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser in discovery order."""
    parser = _base_cli_parser()
    commands = parser.add_subparsers(dest="command", title="commands", required=True)
    _add_service_commands(commands)
    _add_package_commands(commands)
    _add_evaluation_commands(commands)
    _add_verify_commands(commands)
    _add_tessl_commands(commands)
    return parser


def _base_cli_parser() -> argparse.ArgumentParser:
    from skills_sdk import __version__

    parser = argparse.ArgumentParser(
        prog="skills-sdk",
        description="Portable lifecycle contracts and tooling for Agent Skills packages.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _add_service_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    from skills_sdk.cli.fm_advisory import add_parser as add_fm_advisory_parser
    from skills_sdk.cli.plugin import add_plugin_parsers

    add_fm_advisory_parser(commands)
    _add_content_review_parser(commands)
    _add_quality_parser(commands)
    add_plugin_parsers(commands)
    for name in COMMAND_HELP:
        if capability_for(name) is RouteCapability.DISCOVERY_ONLY:
            _command_with_description(commands, name)
    _add_compare_copy(commands)
    _add_entrypoint_maintenance(commands)
    _add_invocation_preparation(commands)


def _add_compare_copy(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    compare = commands.add_parser("compare-copy", help="compare validated source and runtime file bytes without writes")
    compare.add_argument("source_root", type=Path)
    compare.add_argument("runtime_root", type=Path)
    compare.add_argument("--source-revision", required=True)
    _add_json(compare)


def _add_entrypoint_maintenance(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    command = commands.add_parser(
        "maintain-entrypoint", help="check or repair an existing skill entrypoint or sibling document"
    )
    command.add_argument("source", type=Path)
    command.add_argument("target", type=Path)
    command.add_argument("--backup-root", type=Path, required=True)
    command.add_argument("--expected-source", required=True)
    command.add_argument("--expected-current", required=True)
    command.add_argument(
        "--supporting-document", action="store_true", help="maintain an existing sibling Markdown document"
    )
    command.add_argument("--apply", action="store_true", help="apply the separately authorized repair")
    _add_json(command)


def _add_invocation_preparation(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    command = commands.add_parser(
        "prepare-invocation",
        help="write the Claude and Codex invocation settings a skill's metadata.invocation implies",
    )
    command.add_argument("skill_root", type=Path)
    command.add_argument("--apply", action="store_true", help="write the settings; without it, only report them")


def _command_with_description(
    commands: argparse._SubParsersAction[argparse.ArgumentParser], name: str
) -> argparse.ArgumentParser:
    return commands.add_parser(name, help=COMMAND_HELP[name], description=COMMAND_HELP[name])


def _add_package_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for name in ("validate", "build"):
        command = _command_with_description(commands, name)
        command.add_argument("package_root", type=Path)
        command.add_argument("--source-revision")
        _add_validation_policy(command)
        _add_output_options(command)
    _add_intake(commands)
    _add_local_check(commands)
    _add_developer_metadata(commands)
    _add_managed_plugin(commands)


def _revision(value: str) -> str:
    if not re.fullmatch("[a-f0-9]{40}", value):
        raise argparse.ArgumentTypeError("expected a full lowercase source revision")
    return value


def _add_profile(parser: argparse.ArgumentParser, *, require_category: bool) -> None:
    for field in ("author", "email", "url"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--category", required=require_category, help="expected category for skills and OpenAI plugins")


def _add_managed_plugin(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser("check-managed-plugin", help="report mechanical managed checks as JSON")
    parser.add_argument("root", type=Path)
    parser.add_argument("--delivered-root", type=Path, help="compare a supplied extracted or installed file tree")
    parser.add_argument("--source-revision", required=True, type=_revision)
    _add_profile(parser, require_category=True)
    parser.add_argument(
        "--skill-category",
        nargs=2,
        action="append",
        default=[],
        metavar=("SKILL_PATH", "CATEGORY"),
        help="supply once per skill when categories differ, using paths such as skills/example",
    )
    _add_output_options(parser)


def _add_developer_metadata(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    check = commands.add_parser("check-developer-metadata", help="check package metadata against an explicit profile")
    check.add_argument("package_root", type=Path)
    check.add_argument("--format", required=True, choices=("skill", "agent-plugin", "openai-plugin"))
    _add_profile(check, require_category=False)


def _add_intake(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    intake = _command_with_description(commands, "intake")
    intake.add_argument("package_root", type=Path)
    intake.add_argument(
        "--context", type=Path, required=True, help="path to a skill-package-intake-context/v1 JSON file"
    )
    _add_validation_policy(intake)
    _add_output_options(intake)


def _add_local_check(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    local_check = commands.add_parser("check-local", help=COMMAND_HELP["check-local"])
    local_check.add_argument("package_root", type=Path)
    local_check.add_argument("--context", type=Path, required=True)
    local_check.add_argument("--scenario-set", required=True)
    _add_output_options(local_check)


def _add_validation_policy(command: argparse.ArgumentParser) -> None:
    command.add_argument("--max-entrypoint-lines", type=int)
    command.add_argument("--max-reference-depth", type=int)
    command.add_argument("--require-file", action="append", default=[], help="require an applicable package-local file")
    command.add_argument(
        "--check-reference-content", action="store_true", help="check textual reference bytes and syntax"
    )


def _add_evaluation_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    evaluation = _command_with_description(commands, "eval")
    subcommands = evaluation.add_subparsers(dest="eval_command", title="eval commands", required=True)
    _add_scenario_quality(subcommands)
    _add_coverage_parser(subcommands)
    _add_scorer_parsers(subcommands)
    _add_selected_case(subcommands)


def _add_scenario_quality(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    quality = commands.add_parser("scenario-quality", help="assess package-local scenario definitions")
    quality.add_argument("package_root", type=Path)
    quality.add_argument("--source-revision")
    quality.add_argument("--scenario-set")
    quality.add_argument("--contract-version", choices=("v1", "v2"), default="v1")
    _add_output_options(quality)


def _add_scorer_parsers(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register read-only assessments and the explicitly offline execution route."""
    from skills_sdk.cli.matched import add_parsers as add_evidence_parsers

    add_evidence_parsers(commands)
    for name, help_text in (
        ("scorer-quality", "assess candidate scorer declarations without executing a judge"),
        ("scorer-calibration", "assess candidate-bound held-out scorer artifacts"),
    ):
        scorer = commands.add_parser(name, help=help_text)
        scorer.add_argument("package_root", type=Path)
        scorer.add_argument("--source-revision", required=True)
        _add_output_options(scorer)


def _add_selected_case(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    selected = commands.add_parser(
        "selected-case",
        help="evaluate one package-local case through caller-supplied provider evidence",
    )
    selected.add_argument("package_root", type=Path)
    selected.add_argument("--source-revision", required=True)
    selected.add_argument("--case", required=True, dest="case_id")
    selected.add_argument("--mode", choices=("smoke", "release"), required=True)
    selected.add_argument("--host-input", type=Path, required=True)
    _add_output_options(selected)


def _add_verify_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    verify = _command_with_description(commands, "verify")
    subcommands = verify.add_subparsers(dest="verify_command", title="verify commands", required=True)
    recurring = subcommands.add_parser("recurring-findings", help="validate a PR-sweep recurring-finding ledger")
    recurring.add_argument("ledger", type=Path)
    _add_output_options(recurring, robot_help=False)
    closeout = subcommands.add_parser("pr-sweep-dirty-closeout", help="validate primary-checkout dirty state")
    closeout.add_argument("--repo-root", type=Path, required=True)
    closeout.add_argument("--ledger", type=Path)
    closeout.add_argument("--require-clean", action="store_true")
    _add_output_options(closeout, robot_help=False)


def _add_tessl_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    summary = "prepare or verify a Tessl candidate without publishing"
    tessl = commands.add_parser("tessl", help=summary, description=summary)
    subcommands = tessl.add_subparsers(dest="tessl_command", title="tessl commands", required=True)
    for name, description in _TESSL_DISCOVERY_HELP.items():
        subcommands.add_parser(name, help=description, description=description)


def _add_coverage_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    coverage = commands.add_parser("scenario-coverage", help="audit declared claims against active cases and gaps")
    coverage.add_argument("package_root", type=Path)
    coverage.add_argument("--source-revision", required=True)
    coverage.add_argument("--scenario-set", required=True)
    coverage.add_argument("--coverage-plan", type=Path, required=True)
    _add_output_options(coverage, robot_help=False)


def _add_content_review_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    review = commands.add_parser("review-content", help="bind supplied content review to the current package")
    review.add_argument("package_root", type=Path)
    review.add_argument("--source-revision", required=True)
    review.add_argument("--assessment", type=Path, required=True)
    _add_output_options(review, robot_help=False)


def _add_quality_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the v2 quality command and its request, baseline, and assessment inputs."""
    quality = commands.add_parser("check-quality", help="run explicit v2 intent, policy and content quality checks")
    quality.add_argument("package_root", type=Path)
    quality.add_argument("--request", type=Path, required=True)
    quality.add_argument("--baseline-root", type=Path)
    quality.add_argument("--assessment", type=Path)
    _add_output_options(quality, robot_help=False)


def _add_json(command: argparse.ArgumentParser) -> None:
    command.add_argument("--json", action="store_true", dest="json_output")


def _add_output_options(command: argparse.ArgumentParser, *, robot_help: bool = True) -> None:
    _add_json(command)
    if robot_help:
        command.add_argument("--robot", action="store_true", help="reserve the prompt-free automation contract")
    else:
        command.add_argument("--robot", action="store_true")


__all__ = [
    "COMMAND_HELP",
    "DISCOVERY_ONLY_EXIT",
    "ROUTE_CAPABILITIES",
    "RouteCapability",
    "build_parser",
    "capability_for",
    "reject_discovery_only",
    "route_key",
]
