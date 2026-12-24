"""Compose managed plugin checks without granting staging or execution authority."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from skills_sdk.host import managed_checklist
from skills_sdk.models.plugin import PluginCapturedFile, PluginPackageValidation, PluginValidationPolicy
from skills_sdk.validation.developer_metadata import DeveloperMetadataFormat, DeveloperProfile, check_developer_metadata
from skills_sdk.validation.plugin_capture import _capture_plugin_descriptor, capture_plugin_source
from skills_sdk.validation.plugin_package import validate_plugin_package
from skills_sdk.validation.skill_package import _open_directory_tree

POLICY = PluginValidationPolicy(require_version=True, require_description=True)
PENDING = {
    5: "approved icon and presentation check",
    6: "whole-plugin quality check",
    7: "pinned disclosure verifier for each skill",
    8: "source mapping, archive closure and README review",
    9: "licence review for the intended route",
    11: "review triggers and stated sizes",
}


@dataclass(frozen=True)
class Expectations:
    """Independently supplied profile and bounded metadata reader."""

    developer: DeveloperProfile
    read: Callable[[Path], bytes]


def _profile_findings(root: Path, profile: Expectations, mode: DeveloperMetadataFormat) -> list[dict[str, str]]:
    result = check_developer_metadata(root, mode, profile.developer, read=profile.read)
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


def _mechanical(root: Path, proof: PluginPackageValidation, profile: Expectations) -> dict[int, object]:
    findings = _checklist(root)
    rows: dict[int, object] = {1: _structure(proof)}
    if 1 in findings:
        rows[1] = {"validation": _structure(proof), "errors": findings.pop(1)}
        findings.pop(2, None)
    rows.update(findings)
    if proof.manifest is not None:
        rows[3] = _profile_findings(root, profile, DeveloperMetadataFormat.OPENAI_PLUGIN)
    return rows


def _skills(root: Path, profile: Expectations) -> dict[str, list[dict[str, str]]]:
    return {
        path.parent.relative_to(root).as_posix(): _profile_findings(path.parent, profile, DeveloperMetadataFormat.SKILL)
        for path in sorted(root.glob("skills/*/SKILL.md"))
        if path.is_file()
    }


def _passed(rows: dict[int, object], proof: PluginPackageValidation) -> bool:
    if proof.status != "pass" or proof.candidate is None or set(rows) != {1, 2, 3, 8, 9, 10, 11}:
        return False
    return not any(rows[number] for number in (2, 3, 8, 9, 10, 11))


def _profile_complete(skills: dict[str, list[dict[str, str]]], proof: PluginPackageValidation) -> bool:
    return bool(skills) and set(skills) == {child.path for child in proof.skills} and not any(skills.values())


def _report(root: Path, revision: str, profile: Expectations) -> dict[str, object]:
    proof = validate_plugin_package(root, source_revision=revision, policy=POLICY)
    rows = _mechanical(root, proof, profile)
    skills = _skills(root, profile)
    passed = _passed(rows, proof) and _profile_complete(skills, proof)
    if skills:
        rows[4] = skills
    return {
        "candidate": proof.candidate.model_dump(mode="json") if proof.candidate else None,
        "mode_manifest_sha256": proof.mode_manifest_sha256,
        "mechanical": rows,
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
type _CheckoutInventory = tuple[_Inventory, dict[str, int]]


def _capture_checkout(root: Path) -> _CheckoutInventory:
    """Capture managed payload without opening repository metadata at its root."""
    if ".." in root.parts:
        raise ValueError("unsafe plugin path")
    descriptor = _open_directory_tree(root)
    directory_modes: dict[str, int] = {}
    try:
        payload = _capture_plugin_descriptor(descriptor, exclude_root_git=True, directory_modes=directory_modes)
        return payload, directory_modes
    finally:
        os.close(descriptor)


def _entries(source: _CheckoutInventory) -> dict[str, PluginCapturedFile | int]:
    inventory, directory_modes = source
    entries: dict[str, PluginCapturedFile | int] = dict(directory_modes)
    entries.update((item.path, item) for item in inventory[0])
    return entries


def _delivery(source: _CheckoutInventory, delivered: Path) -> dict[str, object]:
    """Compare the supplied copy, including modes. This cannot establish host activation."""
    expected = _entries(source)
    observed = _entries(_capture_checkout(delivered))
    changed = sorted(path for path in expected.keys() & observed.keys() if expected[path] != observed[path])
    return {
        "missing": sorted(expected.keys() - observed.keys()),
        "unexpected": sorted(observed.keys() - expected.keys()),
        "changed": changed,
        "matches": expected == observed,
    }


def inspect(root: Path, revision: str, profile: Expectations, delivered: Path | None = None) -> dict[str, object]:
    """Run all readers on one private snapshot and reject source drift before returning."""
    source = _capture_checkout(root)
    with TemporaryDirectory() as directory:
        snapshot = Path(directory).resolve(strict=True)
        _restore(snapshot, *source[0])
        if capture_plugin_source(snapshot) != source[0]:
            raise ValueError("snapshot differs")
        result = _report(snapshot, revision, profile)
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
