"""Compose managed plugin checks without granting staging or execution authority."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from pathlib import Path

from skills_sdk.host import managed_checklist
from skills_sdk.host._plugin_snapshot import PluginInventory, SourceChanged, inventory, plugin_snapshot
from skills_sdk.models.managed_plugin_report import ManagedPluginReport
from skills_sdk.models.plugin import PluginPackageValidation, PluginSkillBinding
from skills_sdk.models.plugin_quality_bindings import _plugin_quality_capture_policy
from skills_sdk.models.validation import SkillPackageFinding
from skills_sdk.validation.developer_metadata import (
    DeveloperMetadataFormat,
    DeveloperProfile,
    ReadMetadata,
    check_developer_metadata,
)
from skills_sdk.validation.plugin_package import validate_plugin_package

POLICY = _plugin_quality_capture_policy()
PENDING = {
    "5": "approved icon and presentation check",
    "6": "whole-plugin quality check",
    "7": "pinned disclosure verifier for each skill",
    "8": "source mapping, archive closure and README review",
    "9": "licence review for the intended route",
    "11": "review triggers and stated sizes",
}


@dataclass(frozen=True)
class Expectations:
    """Operator profile. When given, skill categories must cover the whole plugin."""

    developer: DeveloperProfile
    read: ReadMetadata | None = None
    skill_categories: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.developer.category is None:
            raise ValueError("expected plugin category required")
        if len(dict(self.skill_categories)) != len(self.skill_categories):
            raise ValueError("duplicate skill category")
        for path, category in self.skill_categories:
            PluginSkillBinding.direct_skill(path)
            if not category:
                raise ValueError("expected skill category required")


def _metadata_reader(root: Path, data: dict[str, bytes], reader: ReadMetadata | None) -> ReadMetadata:
    """Use only captured bytes. An optional operator reader must agree with that snapshot."""

    def read(path: Path) -> bytes:
        payload = data.get(path.relative_to(root).as_posix())
        if payload is None:
            raise FileNotFoundError
        if len(payload) > 1_048_576 or (reader is not None and reader(path) != payload):
            raise ValueError("unavailable or inconsistent metadata")
        return payload

    return read


def _profile_findings(
    root: Path, profile: DeveloperProfile, mode: DeveloperMetadataFormat, read: ReadMetadata
) -> list[dict[str, str]]:
    result = check_developer_metadata(root, mode, profile, read=read)
    return [asdict(item) for item in result.findings]


def _reference_word_count(path: Path) -> int:
    """Count word starts across chunks using the whitespace rules of str.split()."""
    count = 0
    in_word = False
    with path.open(encoding="utf-8") as stream:
        while chunk := stream.read(64 * 1024):
            for character in chunk:
                word_character = not character.isspace()
                count += word_character and not in_word
                in_word = word_character
    return count


def _reference_sizes(root: Path) -> dict[str, int | None]:
    sizes: dict[str, int | None] = {}
    for path in sorted(root.glob("skills/*/references/**/*")):
        if not path.is_file():
            continue
        try:
            sizes[path.relative_to(root).as_posix()] = _reference_word_count(path)
        except UnicodeDecodeError:
            sizes[path.relative_to(root).as_posix()] = None
    return sizes


def _report_finding(finding: SkillPackageFinding) -> dict[str, object]:
    """Keep the validation code and location without exporting arbitrary manifest keys."""
    payload = finding.model_dump(mode="json")
    if finding.code == "plugin_unknown_fields_ignored":
        payload["message"] = "unknown root manifest fields were ignored"
    return payload


def _structure(proof: PluginPackageValidation) -> dict[str, object]:
    return {
        "status": proof.status,
        "findings": [_report_finding(item) for item in proof.findings],
        "children": {
            child.path: [_report_finding(item) for item in child.validation.findings] for child in proof.skills
        },
    }


def _checklist(root: Path) -> dict[int, list[dict[str, object]]]:
    return {row: [asdict(item) for item in items] for row, items in managed_checklist.check_rows(root).items()}


def _mechanical(
    root: Path, proof: PluginPackageValidation, profile: DeveloperProfile, read: ReadMetadata
) -> dict[int, object]:
    findings = _checklist(root)
    rows: dict[int, object] = {1: _structure(proof)}
    if 1 in findings:
        rows[1] = {"validation": _structure(proof), "errors": findings.pop(1)}
        findings.pop(2, None)
    rows.update(findings)
    if proof.manifest is not None:
        rows[3] = _profile_findings(root, profile, DeveloperMetadataFormat.OPENAI_PLUGIN, read)
    return rows


def _skill_paths(root: Path) -> set[str]:
    """Check readable skills independently even when the root manifest is missing."""
    return {path.parent.relative_to(root).as_posix() for path in root.glob("skills/*/SKILL.md") if path.is_file()}


def _skills(root: Path, profile: Expectations, read: ReadMetadata) -> dict[str, list[dict[str, str]]]:
    categories = dict(profile.skill_categories)
    findings: dict[str, list[dict[str, str]]] = {}
    for path in sorted(_skill_paths(root) | categories.keys()):
        if categories and path not in categories:
            findings[path] = [{"file": "SKILL.md", "field": "metadata.category", "code": "expected_category_required"}]
            continue
        expected = replace(profile.developer, category=categories[path]) if categories else profile.developer
        findings[path] = _profile_findings(root / path, expected, DeveloperMetadataFormat.SKILL, read)
    return findings


def _passed(rows: dict[int, object], proof: PluginPackageValidation) -> bool:
    required = managed_checklist.CHECKLIST_ROWS | {3}
    if proof.status != "pass" or proof.candidate is None or rows.keys() != required | {1}:
        return False
    return not any(rows[number] for number in required)


def _profile_complete(skills: dict[str, list[dict[str, str]]], proof: PluginPackageValidation) -> bool:
    return bool(skills) and set(skills) == {child.path for child in proof.skills} and not any(skills.values())


def _row_payload(rows: dict[int, object], skills: dict[str, list[dict[str, str]]]) -> dict[str, object]:
    result = {str(number): value for number, value in rows.items()}
    if skills:
        result["4"] = skills
    return result


def _report(root: Path, revision: str, profile: Expectations, read: ReadMetadata) -> dict[str, object]:
    proof = validate_plugin_package(root, source_revision=revision, policy=POLICY)
    rows = _mechanical(root, proof, profile.developer, read)
    skills = _skills(root, profile, read)
    passed = _passed(rows, proof) and _profile_complete(skills, proof)
    return {
        "candidate": proof.candidate.model_dump(mode="json") if proof.candidate else None,
        "mode_manifest_sha256": proof.mode_manifest_sha256,
        "mechanical": _row_payload(rows, skills),
        "reference_words": _reference_sizes(root),
        "status": "pass" if passed else "blocked",
    }


def _delivery(source: PluginInventory, delivered: Path) -> dict[str, object]:
    """Compare the supplied copy, including modes. This cannot establish host activation."""
    copy = inventory(delivered, checkout=True)
    if copy.directory_id == source.directory_id:
        return {"matches": False, "error": "delivered_copy_is_source"}
    return _compare_entries(source, copy)


def _compare_entries(source: PluginInventory, copy: PluginInventory) -> dict[str, object]:
    expected = source.entries()
    observed = copy.entries()
    changed = sorted(path for path in expected.keys() & observed.keys() if expected[path] != observed[path])
    same_root_mode = source.root_mode == copy.root_mode
    return {
        "missing": sorted(expected.keys() - observed.keys()),
        "unexpected": sorted(observed.keys() - expected.keys()),
        "changed": changed,
        "matches": same_root_mode and expected == observed,
        **({} if same_root_mode else {"root_mode_changed": True}),
    }


def _compare(result: dict[str, object], source: PluginInventory, delivered: Path) -> None:
    try:
        comparison = _delivery(source, delivered)
    except (OSError, ValueError):
        comparison = {"matches": False, "error": "delivered_copy_unreadable"}
    result["delivery"] = comparison
    if not comparison["matches"]:
        result["status"] = "blocked"


def _validated(result: dict[str, object]) -> ManagedPluginReport:
    """Complete the same versioned contract for every consumer, including capture failures."""
    envelope = {**result, "format_version": 1, "staging_ready": False, "outstanding": PENDING}
    return ManagedPluginReport.model_validate(envelope)


def unavailable_report() -> ManagedPluginReport:
    """An unavailable inspection grants no mechanical coverage."""
    return _validated({"status": "blocked", "error": "invalid_profile_or_unsafe_capture", "mechanical": {}})


def inspect(root: Path, revision: str, profile: Expectations, delivered: Path | None = None) -> ManagedPluginReport:
    """Inspect a fresh plugin snapshot without admitting it or executing candidate content."""
    return _inspect_with_inventory(root, revision, profile, delivered, checkout=True)[0]


def _inspect_with_inventory(
    root: Path, revision: str, profile: Expectations, delivered: Path | None = None, *, checkout: bool
) -> tuple[ManagedPluginReport, PluginInventory | None]:
    """Bind the inspection to its local inventory without extending the public report."""
    try:
        with plugin_snapshot(root, checkout=checkout) as copy:
            read = _metadata_reader(copy.root, copy.data, profile.read)
            result = _report(copy.root, revision, profile, read)
            if delivered is not None:
                _compare(result, copy.source, delivered)
        return _validated(result), copy.source
    except SourceChanged:
        return _validated({"status": "blocked", "error": "source_changed", "mechanical": {}}), None
    except (OSError, ValueError, RecursionError):
        return unavailable_report(), None
