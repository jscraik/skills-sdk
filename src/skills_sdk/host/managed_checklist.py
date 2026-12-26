"""Read-only mechanical checks for managed plugins, including host invocation policy."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from skills_sdk.host.invocation import invocation_findings
from skills_sdk.validation.plugin_manifest import inline_openai_settings

MAINTENANCE_NAMES = frozenset(
    {
        ".circleci",
        ".codestyle-policy.json",
        ".github",
        ".gitignore",
        "AGENTS.md",
        "CLAUDE.md",
        "CODESTYLE.md",
        "CONTRIBUTING.md",
        "run_tests.py",
        "test",
        "tests",
    }
)
LICENCE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "LICENCE.md", "LICENCE.txt")
READ_ERRORS = (OSError, ValueError, yaml.YAMLError)
# Row 11: one line of SKILL.md names a reference and says when to read it, how big it is and how to read it.
# The patterns are a presence heuristic: they accept common phrasings, not every possible one.
CONDITION = re.compile(
    r"\b(?:when|whenever|if|unless|before|after|until|while|during|on request|as needed)\b",
    re.IGNORECASE,
)
SIZE = re.compile(
    r"(?:\b(?:about|around|roughly|approx\.?|approximately)\s*|~\s*)\d[\d,.]*\s*k?\s*"
    r"(?:words?|tokens?|lines?|pages?|kb)\b",
    re.IGNORECASE,
)
READ_MODE = re.compile(
    r"\b(?:read (?:it |this |the |them )?(?:once|in full|fully|all|whole|entire|complete)"
    r"|read (?:the |this )?full (?:file|reference|document)"
    r"|read (?:the |this )?(?:file|reference|document) (?:once|in full|fully)"
    r"|search (?:it |the file )?by|skim|scan|grep|do not read)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Finding:
    """One located checklist finding."""

    row: int
    code: str
    path: str


def _manifest(root: Path) -> dict[str, object] | None:
    """Return the root manifest, or None when it is missing, unreadable or not a JSON object."""
    try:
        loaded = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    except READ_ERRORS:
        return None
    return loaded if isinstance(loaded, dict) else None


def duplicate_listing(root: Path, manifest: dict[str, object]) -> list[Finding]:
    """Row 2: an inline OpenAI extension replaces .codex-plugin/plugin.json, so a second copy is dead weight.

    The SDK selects inline settings only when com.openai is an object; otherwise the fallback is active.
    """
    inline = inline_openai_settings(manifest.get("extensions")) is not None
    fallback = root / ".codex-plugin" / "plugin.json"
    if inline and fallback.is_file():
        return [Finding(2, "duplicate_listing_manifest", ".codex-plugin/plugin.json")]
    return []


def _linked_input(path: Path) -> Path | None:
    inputs = (path, path / "SKILL.md", path / "agents", path / "agents/openai.yaml")
    return next((item for item in inputs if item.is_symlink()), None)


def _skill_dirs(root: Path, row: int, findings: list[Finding]) -> list[Path]:
    skills = root / "skills"
    if skills.is_symlink():
        findings.append(Finding(row, "skill_path_unsafe", "skills"))
        return []
    safe = []
    for path in sorted(skills.glob("*")):
        link = _linked_input(path)
        if link is not None:
            findings.append(Finding(row, "skill_path_unsafe", link.relative_to(root).as_posix()))
        elif (path / "SKILL.md").is_file():
            safe.append(path)
    return safe


def _descend(directories: list[str]) -> list[str]:
    """Skip folders already reported, so each match is reported once.

    `.git` is skipped, not reported: a candidate is checked as a source checkout bound to a revision,
    where `.git` is expected. What actually ships is covered by the row 8 archive closure checks.
    """
    return [name for name in directories if name not in MAINTENANCE_NAMES and name != ".git"]


def _maintenance_entries(root: Path, on_error: Callable[[OSError], None]) -> list[Path]:
    """Walk the payload at any depth without following links; report each match once, not its contents."""
    found: list[Path] = []
    for folder, directories, files in os.walk(root, onerror=on_error):
        found.extend(Path(folder) / name for name in (*directories, *files) if name in MAINTENANCE_NAMES)
        directories[:] = _descend(directories)
    return sorted(found)


def maintenance_files(root: Path) -> list[Finding]:
    """Row 8: source-maintenance files ship to users only when the distribution contract says so."""
    errors: list[Finding] = []

    def unreadable(error: OSError) -> None:
        location = Path(error.filename) if error.filename else root
        errors.append(Finding(8, "maintenance_payload_unreadable", location.relative_to(root).as_posix()))

    found = _maintenance_entries(root, unreadable)
    entries = [Finding(8, "maintenance_file_in_payload", entry.relative_to(root).as_posix()) for entry in found]
    return entries + sorted(errors, key=lambda finding: finding.path)


def _has_text(path: Path) -> bool:
    """A licence file counts only when it has readable, non-blank content."""
    try:
        return path.is_file() and bool(path.read_text(encoding="utf-8").strip())
    except READ_ERRORS:
        return False


def missing_licence(root: Path, manifest: dict[str, object]) -> list[Finding]:
    """Row 9: a distribution needs a licence before anyone can decide whether it permits the route."""
    declared = manifest.get("license")
    if (isinstance(declared, str) and declared.strip()) or any(_has_text(root / name) for name in LICENCE_FILES):
        return []
    return [Finding(9, "licence_missing", "plugin.json")]


def invocation_mismatch(root: Path) -> list[Finding]:
    """Row 10: each host setting must match the skill's single `metadata.invocation` field.

    A mismatch changes who can reach the skill in that host. Malformed input is a located finding.
    """
    found: list[Finding] = []
    for skill in _skill_dirs(root, 10, found):
        location = skill.relative_to(root).as_posix()
        found.extend(Finding(10, item.code, f"{location}/{item.path}") for item in invocation_findings(skill))
    return found


def _linked_dirs(folder: str, dirs: list[str]) -> list[Path]:
    return [Path(folder) / name for name in dirs if (Path(folder) / name).is_symlink()]


def _walk_references(references: Path, on_error: Callable[[OSError], None]) -> list[Path]:
    """Regular files under references/, reporting each directory it cannot list through on_error."""
    if references.is_symlink():
        return [references]
    if not references.is_dir():
        return []
    paths: list[Path] = []
    for folder, dirs, names in os.walk(references, onerror=on_error):
        paths.extend(Path(folder) / name for name in names)
        paths.extend(_linked_dirs(folder, dirs))
    return sorted(paths)


def _reference_files(root: Path, skill: Path) -> tuple[list[Path], list[Finding]]:
    """Every reference file, and a finding for each directory that cannot be listed."""
    references = skill / "references"
    errors: list[Finding] = []

    def unreadable(error: OSError) -> None:
        location = Path(error.filename) if error.filename else references
        errors.append(Finding(11, "reference_dir_unreadable", location.relative_to(root).as_posix()))

    paths = _walk_references(references, unreadable)
    return _checked_references(root, paths, errors), errors


def _checked_references(root: Path, paths: list[Path], errors: list[Finding]) -> list[Path]:
    files = []
    for path in paths:
        if path.is_symlink():
            errors.append(Finding(11, "reference_path_unsafe", path.relative_to(root).as_posix()))
        elif path.is_file():
            files.append(path)
    return files


def _missing_notes(line: str) -> list[str]:
    checks = (
        ("reference_condition_missing", CONDITION),
        ("reference_size_missing", SIZE),
        ("reference_read_mode_missing", READ_MODE),
    )
    return [code for code, pattern in checks if not pattern.search(line)]


def _path_pattern(relative: str) -> re.Pattern[str]:
    """Match this exact path, not a longer path that contains it."""
    return re.compile(rf"(?<![\w./-])(?:\./)?{re.escape(relative)}(?![\w/-]|\.\w)")


def _mentions(relative: str, line: str) -> bool:
    return _path_pattern(relative).search(line) is not None


def _note_text(relative: str, line: str) -> str:
    """The line with the reference path replaced by FILE, so a word in the file name cannot pass for a note."""
    return _path_pattern(relative).sub("FILE", line)


def _fewest_missing(lines: list[str]) -> list[str]:
    """The missing parts of the most complete line, since one line must carry the whole note."""
    return min(map(_missing_notes, lines), key=len)


def _reference_findings(root: Path, skill: Path, lines: list[str], reference: Path) -> list[Finding]:
    """Findings for one reference. One mentioning line must carry the condition, size and reading mode."""
    relative = reference.relative_to(skill).as_posix()
    mentions = [_note_text(relative, line) for line in lines if _mentions(relative, line)]
    location = reference.relative_to(root).as_posix()
    codes = _fewest_missing(mentions) if mentions else ["reference_unlinked"]
    return [Finding(11, code, location) for code in codes]


def _skill_reference_findings(root: Path, skill: Path) -> list[Finding]:
    references, findings = _reference_files(root, skill)
    if not references:
        return findings
    try:
        lines = (skill / "SKILL.md").read_text(encoding="utf-8").splitlines()
    except READ_ERRORS:
        return [*findings, Finding(11, "skill_unreadable", (skill / "SKILL.md").relative_to(root).as_posix())]
    for reference in references:
        findings.extend(_reference_findings(root, skill, lines, reference))
    return findings


def reference_notes(root: Path) -> list[Finding]:
    """Every reference file is linked from SKILL.md with a condition, an approximate size and a reading mode."""
    found: list[Finding] = []
    for skill in _skill_dirs(root, 11, found):
        found.extend(_skill_reference_findings(root, skill))
    return found


CHECKLIST_ROWS = frozenset({2, 8, 9, 10, 11})


def check_rows(root: Path) -> dict[int, list[Finding]]:
    """Associate coverage with the check that ran, including clean results."""
    manifest = _manifest(root)
    rows = {
        8: maintenance_files(root),
        9: missing_licence(root, manifest or {}),
        10: invocation_mismatch(root),
        11: reference_notes(root),
    }
    if manifest is None:
        rows[1] = [Finding(1, "manifest_unreadable", "plugin.json")]
    else:
        rows[2] = duplicate_listing(root, manifest)
    return rows


def ordered_findings(rows: dict[int, list[Finding]]) -> list[Finding]:
    """Keep the checkout command's original flat, row-ordered findings."""
    findings = [item for group in rows.values() for item in group]
    return sorted(findings, key=lambda finding: (finding.row, finding.path))


def check(root: Path) -> list[Finding]:
    """Return every finding for the plugin root, in checklist row order."""
    return ordered_findings(check_rows(root))
