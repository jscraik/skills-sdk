"""Check the managed plugin checklist rows that have no SDK command.

Rows 2, 8, 9, 10 and 11 of the SOP-03 managed plugin checklist have no SDK command.
This read-only check finds the mechanical part of each: a duplicate OpenAI listing
manifest (row 2), maintenance files in the delivered payload (row 8), a missing
licence (row 9), skills whose Claude and OpenAI invocation settings disagree
(row 10), and reference files that SKILL.md does not introduce with a condition,
an approximate size and a reading mode (row 11). Unreadable inputs become located
findings rather than tracebacks. Exit 0 means no finding; exit 2 lists findings.
The licence decision itself stays a human review.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from skills_sdk.validation.plugin_manifest import inline_openai_settings
from skills_sdk.validation.skill_ir import read_frontmatter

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
    r"\b(?:when|if|before|after|until|whenever|for|during|while|on request|as needed|only for)\b"
    r"|\bonce\s+(?!in\s+full\b|and\b|through\b|only\b|\w+ly\s*(?:[.;,)]|$)|\w+ly\s+and\b)\w",
    re.IGNORECASE,
)
# 'read once' is a reading mode, so what follows it ('once carefully') is not a condition.
SEARCH_FOR = re.compile(r"\bsearch\s+(?:it\s+|the\s+file\s+)?for\b", re.IGNORECASE)
READ_ONCE = re.compile(r"\bread\s+(?:it\s+|this\s+|them\s+)?once(?:\s+and\s+for\s+all)?\b", re.IGNORECASE)
SIZE = re.compile(
    r"(?:\b(?:about|around|roughly|approx\.?|approximately)\s*|~\s*)\d[\d,.]*\s*k?\s*"
    r"(?:words?|tokens?|lines?|pages?|kb)\b",
    re.IGNORECASE,
)
READ_MODE = re.compile(
    r"\b(read (?:it |this |the |them )?(?:once|in full|fully|all|whole|entire|complete"
    r"|only (?:the )?(?:relevant|matching|section)"
    r"|(?:only (?:the )?)?(?:first|top)\s+(?:\d+\s+)?(?:sections?|headings?|lines?|pages?|parts?)"
    r"|section|relevant)"
    r"|search (?:it |the file )?(?:by|for)|skim|scan|grep|do not read)\b",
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


def _skill_dirs(root: Path) -> list[Path]:
    return sorted(path for path in (root / "skills").glob("*") if (path / "SKILL.md").is_file())


def _descend(directories: list[str]) -> list[str]:
    """Skip folders already reported, so each match is reported once.

    `.git` is skipped, not reported: a candidate is checked as a source checkout bound to a revision,
    where `.git` is expected. What actually ships is covered by the row 8 archive closure checks.
    """
    return [name for name in directories if name not in MAINTENANCE_NAMES and name != ".git"]


def _maintenance_entries(root: Path) -> list[Path]:
    """Walk the payload at any depth without following links; report each match once, not its contents."""
    found: list[Path] = []
    for folder, directories, files in os.walk(root):
        found.extend(Path(folder) / name for name in (*directories, *files) if name in MAINTENANCE_NAMES)
        directories[:] = _descend(directories)
    return sorted(found)


def maintenance_files(root: Path) -> list[Finding]:
    """Row 8: source-maintenance files ship to users only when the distribution contract says so."""
    found = _maintenance_entries(root)
    return [Finding(8, "maintenance_file_in_payload", entry.relative_to(root).as_posix()) for entry in found]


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


class SkillFrontmatterError(ValueError):
    """SKILL.md has no closed, parseable frontmatter block."""


def _user_invoked(skill: Path) -> bool:
    try:
        frontmatter, _, closed = read_frontmatter((skill / "SKILL.md").read_text(encoding="utf-8"))
    except READ_ERRORS as error:
        raise SkillFrontmatterError("SKILL.md frontmatter cannot be read") from error
    if not closed:
        raise SkillFrontmatterError("SKILL.md frontmatter is not closed")
    return frontmatter.get("disable-model-invocation") is True


def _policy(settings: Path) -> object:
    """Return the policy mapping, or None when the document or its policy is not a mapping.

    Only a document with no content (empty or comment-only) or a mapping with no policy key means
    the default. A root such as `false`, `[]`, `0`, `""`, `null` or `~` is malformed, not empty.
    """
    text = settings.read_text(encoding="utf-8")
    if yaml.compose(text, Loader=yaml.SafeLoader) is None:
        return {}
    loaded = yaml.safe_load(text)
    return loaded.get("policy", {}) if isinstance(loaded, dict) else None


def _implicit_allowed(skill: Path) -> bool:
    """Codex allows implicit invocation unless agents/openai.yaml turns it off; malformed settings raise."""
    settings = skill / "agents" / "openai.yaml"
    if not settings.is_file():
        return True
    policy = _policy(settings)
    allowed = policy.get("allow_implicit_invocation", True) if isinstance(policy, dict) else None
    if not isinstance(allowed, bool):
        raise ValueError("agents/openai.yaml policy.allow_implicit_invocation must be a boolean")
    return allowed


def _invocation_finding(root: Path, skill: Path) -> Finding | None:
    location = skill.relative_to(root).as_posix()
    try:
        disagree = _implicit_allowed(skill) == _user_invoked(skill)
    except SkillFrontmatterError:
        return Finding(10, "skill_frontmatter_invalid", f"{location}/SKILL.md")
    except READ_ERRORS:
        return Finding(10, "invocation_settings_invalid", f"{location}/agents/openai.yaml")
    return Finding(10, "invocation_settings_disagree", location) if disagree else None


def invocation_mismatch(root: Path) -> list[Finding]:
    """A skill is user-invoked in both hosts or in neither; a mismatch changes who can reach it."""
    findings = (_invocation_finding(root, skill) for skill in _skill_dirs(root))
    return [finding for finding in findings if finding is not None]


def _regular_files(paths: list[Path]) -> list[Path]:
    return [path for path in paths if not path.is_symlink()]


def _walk_references(references: Path, on_error: Callable[[OSError], None]) -> list[Path]:
    """Regular files under references/, reporting each directory it cannot list through on_error."""
    if not references.is_dir():
        return []
    paths = [Path(folder) / name for folder, _, names in os.walk(references, onerror=on_error) for name in names]
    return sorted(_regular_files(paths))


def _reference_files(root: Path, skill: Path) -> tuple[list[Path], list[Finding]]:
    """Every reference file, and a finding for each directory that cannot be listed."""
    references = skill / "references"
    errors: list[Finding] = []

    def unreadable(error: OSError) -> None:
        location = Path(error.filename) if error.filename else references
        errors.append(Finding(11, "reference_dir_unreadable", location.relative_to(root).as_posix()))

    return _walk_references(references, unreadable), errors


def _missing_notes(line: str) -> list[str]:
    condition_text = SEARCH_FOR.sub(" ", READ_ONCE.sub(" ", line))
    checks = (
        ("reference_condition_missing", CONDITION, condition_text),
        ("reference_size_missing", SIZE, line),
        ("reference_read_mode_missing", READ_MODE, line),
    )
    return [code for code, pattern, text in checks if not pattern.search(text)]


def _path_pattern(relative: str) -> re.Pattern[str]:
    """Match this exact path, not a longer path that contains it."""
    return re.compile(rf"(?<![\w-]){re.escape(relative)}(?![\w/-]|\.\w)")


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
    return [finding for skill in _skill_dirs(root) for finding in _skill_reference_findings(root, skill)]


def check(root: Path) -> list[Finding]:
    """Return every finding for the plugin root, in checklist row order."""
    manifest = _manifest(root)
    findings = [
        *duplicate_listing(root, manifest or {}),
        *invocation_mismatch(root),
        *maintenance_files(root),
        *missing_licence(root, manifest or {}),
        *reference_notes(root),
    ]
    if manifest is None:
        findings.append(Finding(1, "manifest_unreadable", "plugin.json"))
    return sorted(findings, key=lambda finding: (finding.row, finding.path))


def _report(findings: list[Finding], as_json: bool) -> None:
    if as_json:
        print(json.dumps([asdict(finding) for finding in findings], indent=2))
        return
    for finding in findings:
        print(f"row {finding.row}: {finding.code}: {finding.path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check managed plugin checklist rows 2, 8, 9, 10 and 11.")
    parser.add_argument("plugin_root", type=Path)
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    arguments = parser.parse_args(argv)
    findings = check(arguments.plugin_root)
    _report(findings, arguments.json)
    print(f"check-managed-plugin: {'blocked' if findings else 'pass'}", file=sys.stderr)
    return 2 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
