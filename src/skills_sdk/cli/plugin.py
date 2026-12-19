"""Prompt-free read-only portable plugin command."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from skills_sdk.cli.display import print_human

if TYPE_CHECKING:
    from skills_sdk.models.intake import SkillPackageIntakeContext
    from skills_sdk.models.plugin import PluginPackageValidation, PluginValidationPolicy
    from skills_sdk.models.plugin_normalization import PluginNormalizationMetadata, PluginNormalizationReceipt
    from skills_sdk.models.plugin_presentation import PluginPresentationCheck
    from skills_sdk.models.plugin_quality import PluginQualityResult
    from skills_sdk.models.validation import SkillPackageFinding

PLUGIN_COMMANDS = frozenset(
    {"validate-plugin", "normalize-plugin", "check-plugin-presentation", "check-plugin-quality"}
)


def add_plugin_parsers(commands: Any) -> None:
    """Keep plugin-only route registration outside standalone dispatch."""
    add_plugin_parser(commands)
    add_plugin_normalization_parser(commands)
    _add_presentation_parser(commands)
    _add_plugin_quality_parser(commands)


def add_plugin_parser(commands: Any) -> None:
    """Register a distinct route; standalone validate/build keep their meanings."""
    parser = commands.add_parser("validate-plugin", help="capture and validate a portable root-manifest plugin")
    parser.add_argument("plugin_root", type=Path)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument(
        "--verify-evidence", type=Path, help="compare supplied validation JSON with a fresh source capture"
    )
    parser.add_argument("--require-version", action="store_true", help="apply SDK nonempty-version metadata policy")
    parser.add_argument(
        "--require-description", action="store_true", help="apply SDK nonempty-description metadata policy"
    )
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--robot", action="store_true", help="reserve the prompt-free automation contract")


def add_plugin_normalization_parser(commands: Any) -> None:
    """Register explicit create-only normalization from a standalone skill."""
    parser = commands.add_parser(
        "normalize-plugin", help="copy an admitted standalone skill into a separate complete-plugin candidate"
    )
    parser.add_argument("skill_root", type=Path)
    parser.add_argument("destination_root", type=Path)
    parser.add_argument("--context", required=True, type=Path, help="caller-supplied provenance, rights and owner JSON")
    parser.add_argument("--plugin-name", required=True)
    parser.add_argument("--plugin-version", required=True)
    parser.add_argument("--plugin-description", required=True)
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--robot", action="store_true", help="reserve the prompt-free automation contract")


type _PairHook = Callable[[list[tuple[str, object]]], dict[str, object]]
type _ReadInput = Callable[[Path], bytes]


def _validation_result(
    arguments: argparse.Namespace, read_input: _ReadInput, pairs: _PairHook
) -> PluginPackageValidation:
    """Recheck supplied evidence against source without echoing private settings."""
    from skills_sdk.models.plugin import PluginValidationPolicy
    from skills_sdk.validation.plugin_package import validate_plugin_package

    policy = PluginValidationPolicy(
        require_version=arguments.require_version, require_description=arguments.require_description
    )
    if arguments.verify_evidence is None:
        return validate_plugin_package(arguments.plugin_root, source_revision=arguments.source_revision, policy=policy)
    return _verify_supplied_evidence(arguments, read_input, pairs, policy)


def _verify_supplied_evidence(
    arguments: argparse.Namespace,
    read_input: _ReadInput,
    pairs: _PairHook,
    policy: PluginValidationPolicy,
) -> PluginPackageValidation:
    from skills_sdk.validation.plugin_evidence import verify_plugin_package_validation

    try:
        evidence = json.loads(read_input(arguments.verify_evidence).decode("utf-8"), object_pairs_hook=pairs)
    except (OSError, ValueError, RecursionError):
        return _invalid_evidence(policy)
    return verify_plugin_package_validation(
        arguments.plugin_root, evidence, source_revision=arguments.source_revision, policy=policy
    )


def _input_finding(code: str, message: str) -> SkillPackageFinding:
    from skills_sdk.models.validation import SkillPackageFinding, ValidationSeverity

    return SkillPackageFinding(code=code, severity=ValidationSeverity.BLOCKER, message=message)


def _invalid_evidence(policy: PluginValidationPolicy) -> PluginPackageValidation:
    from skills_sdk.models.plugin import PluginPackageValidation

    finding = _input_finding("plugin_evidence_invalid", "supplied plugin evidence requires bounded no-follow JSON")
    return PluginPackageValidation(status="blocked", policy=policy, findings=(finding,))


def run_plugin_command(arguments: argparse.Namespace, read_input: Callable[..., bytes], pairs: _PairHook) -> int:
    """Dispatch plugin routes with their own input contracts."""
    if arguments.command == "check-plugin-presentation":
        return _run_presentation(arguments, read_input)
    if arguments.command == "check-plugin-quality":
        return _run_plugin_quality(arguments, read_input, pairs)
    if arguments.command == "normalize-plugin":
        return _run_plugin_normalization(arguments, read_input, pairs)
    return run_plugin_validation(arguments, partial(read_input, max_bytes=16 * 1024 * 1024), pairs)


def _run_plugin_normalization(arguments: argparse.Namespace, read_input: _ReadInput, pairs: _PairHook) -> int:
    """Execute explicit candidate creation from a bounded public intake context."""
    try:
        context, metadata = _normalization_inputs(arguments, read_input, pairs)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        print_human("normalize-plugin: blocked (invalid intake context or plugin metadata)", file=sys.stderr)
        return 2
    receipt = _normalize_package(arguments, context, metadata)
    if arguments.json_output:
        print(json.dumps(receipt.model_dump(mode="json"), sort_keys=True))
    else:
        _show_normalized_package(receipt)
    return 0 if receipt.status == "prepared" else 2


def _normalization_inputs(
    arguments: argparse.Namespace, read_input: _ReadInput, pairs: _PairHook
) -> tuple[SkillPackageIntakeContext, PluginNormalizationMetadata]:
    from skills_sdk.models.intake import SkillPackageIntakeContext

    payload = read_input(arguments.context)
    if len(payload) > 1_048_576:
        raise ValueError("context exceeds the command read budget")
    context = SkillPackageIntakeContext.model_validate(json.loads(payload.decode("utf-8"), object_pairs_hook=pairs))
    return context, _normalization_metadata(arguments)


def _normalization_metadata(arguments: argparse.Namespace) -> PluginNormalizationMetadata:
    from skills_sdk.models.plugin_normalization import PluginNormalizationMetadata

    return PluginNormalizationMetadata(
        name=arguments.plugin_name,
        version=arguments.plugin_version,
        description=arguments.plugin_description,
    )


def _normalize_package(
    arguments: argparse.Namespace, context: SkillPackageIntakeContext, metadata: PluginNormalizationMetadata
) -> PluginNormalizationReceipt:
    from skills_sdk.intake import normalize_standalone_skill_package

    return normalize_standalone_skill_package(arguments.skill_root, arguments.destination_root, context, metadata)


def _show_normalized_package(receipt: PluginNormalizationReceipt) -> None:
    print_human(f"normalize-plugin: {receipt.status} (candidate preparation only; not release clearance)")
    if receipt.normalized_package is not None:
        print_human(f"  plugin: {receipt.normalized_package.identity.package_id}")
    if receipt.blocker is not None:
        print_human(f"  {receipt.blocker.code}: {receipt.blocker.message}")


def run_plugin_validation(arguments: argparse.Namespace, read_input: _ReadInput, pairs: _PairHook) -> int:
    """Emit a plugin structural validation result."""
    result = _validation_result(arguments, read_input, pairs)
    if arguments.json_output:
        print(json.dumps(result.model_dump(mode="json"), sort_keys=True))
    else:
        _show_plugin_validation(result)
    return 0 if result.status == "pass" else 2


def _show_plugin_validation(result: PluginPackageValidation) -> None:
    print_human(f"validate-plugin: {result.status} (structural capture only; not release clearance)")
    for item in result.findings:
        print_human(f"  {item.code}: {item.message}")
    for child in result.skills:
        print_human(f"  {child.path}: {child.validation.status}")
        for finding in child.validation.findings:
            print_human(f"    {finding.code}: {finding.message}")


def _add_presentation_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Expose the fixed read-only icon profile without changing portable intake."""
    parser = commands.add_parser("check-plugin-presentation", help="check captured assets and supplied bound approvals")
    parser.add_argument("plugin_root", type=Path)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--robot", action="store_true", help="prompt-free; never grants external authority")


def _run_presentation(arguments: argparse.Namespace, read_input: _ReadInput) -> int:
    try:
        result = _assess_presentation(arguments, read_input)
    except (OSError, ValueError, TypeError, RecursionError):
        result = _invalid_presentation()
    if arguments.json_output:
        print(json.dumps(result.model_dump(mode="json"), sort_keys=True))
    else:
        _show_presentation(result)
    return 0 if result.status == "pass" else 2


def _assess_presentation(arguments: argparse.Namespace, read_input: _ReadInput) -> PluginPresentationCheck:
    from skills_sdk.validation.plugin_manifest import _object
    from skills_sdk.validation.plugin_presentation import check_plugin_presentation

    payload = _object(read_input(arguments.request))
    return check_plugin_presentation(arguments.plugin_root, source_revision=arguments.source_revision, request=payload)


def _invalid_presentation() -> PluginPresentationCheck:
    from skills_sdk.models.plugin_presentation import PluginPresentationCheck

    finding = _input_finding(
        "plugin_presentation_input_invalid",
        "request must be a bounded regular no-follow JSON object without duplicate members",
    )
    return PluginPresentationCheck(status="blocked", findings=(finding,))


def _show_presentation(result: PluginPresentationCheck) -> None:
    print(f"check-plugin-presentation: {result.status} (supplied approvals; not release or host-display clearance)")
    for item in result.findings:
        print(f"  {item.code}: {item.message}")


def _add_plugin_quality_parser(commands: Any) -> None:
    """Register an additive route without changing standalone quality behavior."""
    parser = commands.add_parser("check-plugin-quality", help="compose local child quality and plugin presentation")
    parser.add_argument("plugin_root", type=Path)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--assessments", type=Path)
    parser.add_argument("--presentation-request", type=Path)
    parser.add_argument("--baseline-root", type=Path)
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--robot", action="store_true")


def _run_plugin_quality(arguments: argparse.Namespace, read_input: Callable[..., bytes], pairs: _PairHook) -> int:
    import asyncio

    from skills_sdk.evaluation.plugin_quality import check_plugin_quality

    try:
        inputs = _plugin_quality_inputs(arguments, read_input, pairs)
        inputs["baseline_root"] = getattr(arguments, "baseline_root", None)
    except (OSError, ValueError, RecursionError):
        result = _invalid_plugin_quality()
    else:
        result = asyncio.run(check_plugin_quality(arguments.plugin_root, **inputs))
    _show_plugin_quality(result, arguments.json_output)
    return 0 if result.status == "local_checks_passed" else 2


def _plugin_quality_inputs(
    arguments: argparse.Namespace, read_input: Callable[..., bytes], pairs: _PairHook
) -> dict[str, Any]:
    from skills_sdk.models.plugin_quality import PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES

    paths: tuple[tuple[str, Path, dict[str, int]], ...] = (
        ("request", arguments.request, {}),
        ("assessments", arguments.assessments, {"max_bytes": PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES}),
        ("presentation_request", arguments.presentation_request, {}),
    )
    return {name: _load_json(read_input, path, pairs, limit) if path else None for name, path, limit in paths}


def _invalid_plugin_quality() -> PluginQualityResult:
    from skills_sdk.models.plugin_quality import PluginQualityResult

    return PluginQualityResult.model_validate(
        {
            "status": "blocked",
            "blocker": {"code": "plugin_quality_input_invalid", "message": "Inputs require bounded no-follow JSON."},
        }
    )


def _show_plugin_quality(result: PluginQualityResult, json_output: bool) -> None:
    if json_output:
        print(result.model_dump_json())
    else:
        print(f"check-plugin-quality: {result.status}")
        if result.blocker:
            print(f"  {result.blocker.code}: {result.blocker.message}")


_MAX_JSON_DEPTH = 64
_MAX_JSON_NODES = 4_194_304


@dataclass
class _JSONScan:
    depth: int = 0
    nodes: int = 0
    quoted: bool = False
    escaped: bool = False
    scalar: bool = False

    def _read(self, character: str) -> None:
        if self.quoted:
            self._read_string(character)
        elif character in " \t\r\n:,":
            self.scalar = False
        elif character in "]}":
            self._close_container()
        elif self._starts_node(character):
            self._count_node()

    def _count_node(self) -> None:
        self.nodes += 1
        if self.nodes > _MAX_JSON_NODES:
            raise ValueError("JSON node count exceeds the structural limit")

    def _read_string(self, character: str) -> None:
        if self.escaped:
            self.escaped = False
        elif character == "\\":
            self.escaped = True
        elif character == '"':
            self.quoted = False

    def _close_container(self) -> None:
        self.depth -= 1
        self.scalar = False
        if self.depth < 0:
            raise ValueError("unbalanced JSON container")

    def _starts_node(self, character: str) -> bool:
        if character in "[{":
            self._open_container()
        elif character == '"':
            self.quoted = True
            self.scalar = False
        elif self.scalar:
            return False
        else:
            self.scalar = True
        return True

    def _open_container(self) -> None:
        self.depth += 1
        self.scalar = False
        if self.depth > _MAX_JSON_DEPTH:
            raise ValueError("JSON nesting exceeds the structural limit")


def _scan_json_structure(text: str) -> None:
    """Bound resources in a single scan before checking JSON grammar."""
    scan = _JSONScan()
    for character in text:
        scan._read(character)
    if scan.quoted or scan.depth:
        raise ValueError("unterminated JSON string or container")


def _load_json(
    read_input: Callable[..., bytes], path: Path, pairs: Callable[..., object], limit: dict[str, int]
) -> Any:
    """Read no-follow bytes, scan structure, then materialize with duplicate-member rejection."""
    text = read_input(path, **limit).decode("utf-8")
    first_token = next((character for character in text if character not in " \t\r\n"), None)
    if first_token != "{":
        raise ValueError("JSON input must be an object")
    _scan_json_structure(text)
    return json.loads(text, object_pairs_hook=pairs)
