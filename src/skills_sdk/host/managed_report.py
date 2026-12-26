"""Compose managed plugin checks without granting staging or execution authority."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from skills_sdk.host import managed_checklist
from skills_sdk.models.managed_plugin_report import ManagedPluginReport
from skills_sdk.models.plugin import (
    PluginCapturedFile,
    PluginPackageValidation,
    PluginSkillBinding,
    PluginValidationPolicy,
)
from skills_sdk.validation.developer_metadata import (
    DeveloperMetadataFormat,
    DeveloperProfile,
    ReadMetadata,
    check_developer_metadata,
)
from skills_sdk.validation.plugin_capture import _capture_plugin_descriptor, capture_plugin_source
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.skill_package import _open_directory_tree

POLICY = PluginValidationPolicy(require_version=True, require_description=True)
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


def _structure(proof: PluginPackageValidation) -> dict[str, object]:
    return {
        "status": proof.status,
        "findings": [item.model_dump(mode="json") for item in proof.findings],
        "children": {
            child.path: [item.model_dump(mode="json") for item in child.validation.findings] for child in proof.skills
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


def _restore(root: Path, files: tuple[PluginCapturedFile, ...], data: dict[str, bytes], dirs: tuple[str, ...]) -> None:
    for directory in dirs:
        (root / directory).mkdir(parents=True, exist_ok=True)
    for item in files:
        target = root / item.path
        with target.open("xb") as output:
            output.write(data[item.path])
        target.chmod(item.permission_mode)


type _Inventory = tuple[tuple[PluginCapturedFile, ...], dict[str, bytes], tuple[str, ...]]


@dataclass(frozen=True)
class _CheckoutInventory:
    payload: _Inventory
    directory_modes: dict[str, int]
    directory_id: tuple[int, int]


def _capture_checkout(root: Path) -> _CheckoutInventory:
    """Capture managed payload without opening repository metadata at its root."""
    if ".." in root.parts:
        raise ValueError("unsafe plugin path")
    descriptor = _open_directory_tree(root)
    directory_modes: dict[str, int] = {}
    try:
        payload = _capture_plugin_descriptor(descriptor, exclude_root_git=True, directory_modes=directory_modes)
        info = os.fstat(descriptor)
        return _CheckoutInventory(payload, directory_modes, (info.st_dev, info.st_ino))
    finally:
        os.close(descriptor)


def _entries(source: _CheckoutInventory) -> dict[str, PluginCapturedFile | int]:
    entries: dict[str, PluginCapturedFile | int] = dict(source.directory_modes)
    entries.update((item.path, item) for item in source.payload[0])
    return entries


def _delivery(source: _CheckoutInventory, delivered: Path) -> dict[str, object]:
    """Compare the supplied copy, including modes. This cannot establish host activation."""
    copy = _capture_checkout(delivered)
    if copy.directory_id == source.directory_id:
        return {"matches": False, "error": "delivered_copy_is_source"}
    expected = _entries(source)
    observed = _entries(copy)
    changed = sorted(path for path in expected.keys() & observed.keys() if expected[path] != observed[path])
    return {
        "missing": sorted(expected.keys() - observed.keys()),
        "unexpected": sorted(observed.keys() - expected.keys()),
        "changed": changed,
        "matches": expected == observed,
    }


def _snapshot_report(root: Path, revision: str, profile: Expectations, delivered: Path | None) -> dict[str, object]:
    """Run all readers on one private snapshot and reject source drift before returning."""
    source = _capture_checkout(root)
    with TemporaryDirectory() as directory:
        snapshot = Path(directory).resolve(strict=True)
        _restore(snapshot, *source.payload)
        result = _report(snapshot, revision, profile, _metadata_reader(snapshot, source.payload[1], profile.read))
        if capture_plugin_source(snapshot) != source.payload:
            return {"status": "blocked", "error": "source_changed", "mechanical": {}}
    if delivered is not None:
        _compare(result, source, delivered)
    if _capture_checkout(root) != source:
        return {"status": "blocked", "error": "source_changed", "mechanical": {}}
    return result


def _compare(result: dict[str, object], source: _CheckoutInventory, delivered: Path) -> None:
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
    try:
        return _validated(_snapshot_report(root, revision, profile, delivered))
    except (OSError, ValueError, RecursionError):
        return unavailable_report()
