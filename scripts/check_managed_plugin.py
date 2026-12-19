"""Check the managed plugin checklist rows that have no SDK command.

Rows 2, 8 and 9 of the SOP-03 managed plugin checklist were manual. This read-only
check finds the mechanical part of each: a duplicate OpenAI listing manifest,
maintenance files in the delivered payload, a missing licence, and skills whose
Claude or Codex invocation setting disagrees with the skill's
`metadata.invocation` field. Unreadable inputs become located findings rather than
tracebacks. Exit 0 means no finding; exit 2 lists findings.
The licence decision itself stays a human review.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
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


def invocation_mismatch(root: Path) -> list[Finding]:
    """Row 10: each host setting must match the skill's single `metadata.invocation` field.

    A mismatch changes who can reach the skill in that host. Malformed input is a located finding.
    """
    found: list[Finding] = []
    for skill in _skill_dirs(root):
        location = skill.relative_to(root).as_posix()
        found.extend(Finding(10, item.code, f"{location}/{item.path}") for item in invocation_findings(skill))
    return found


def check(root: Path) -> list[Finding]:
    """Return every finding for the plugin root, in checklist row order."""
    manifest = _manifest(root)
    findings = [
        *duplicate_listing(root, manifest or {}),
        *invocation_mismatch(root),
        *maintenance_files(root),
        *missing_licence(root, manifest or {}),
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
    parser = argparse.ArgumentParser(description="Check managed plugin checklist rows 2, 8, 9 and 10.")
    parser.add_argument("plugin_root", type=Path)
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    arguments = parser.parse_args(argv)
    findings = check(arguments.plugin_root)
    _report(findings, arguments.json)
    print(f"check-managed-plugin: {'blocked' if findings else 'pass'}", file=sys.stderr)
    return 2 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
