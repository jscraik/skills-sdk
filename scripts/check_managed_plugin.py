"""Check the managed plugin checklist rows that have no SDK command.

Rows 2, 8 and 9 of the SOP-03 managed plugin checklist were manual. This read-only
check finds the mechanical part of each: a duplicate OpenAI listing manifest,
maintenance files in the delivered payload, a missing licence, and skills whose
Claude and OpenAI invocation settings disagree. Exit 0 means no finding; exit 2
lists findings. The licence decision itself stays a human review.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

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
LICENCE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "LICENCE.md")


@dataclass(frozen=True, slots=True)
class Finding:
    """One located checklist finding."""

    row: int
    code: str
    path: str


def _manifest(root: Path) -> dict[str, object]:
    loaded = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("root plugin.json must be a JSON object")
    return loaded


def duplicate_listing(root: Path, manifest: dict[str, object]) -> list[Finding]:
    """Row 2: the inline OpenAI extension replaces .codex-plugin/plugin.json, so a second copy is dead weight."""
    extensions = manifest.get("extensions")
    inline = isinstance(extensions, dict) and "com.openai" in extensions
    fallback = root / ".codex-plugin" / "plugin.json"
    if inline and fallback.is_file():
        return [Finding(2, "duplicate_listing_manifest", ".codex-plugin/plugin.json")]
    return []


def _skill_dirs(root: Path) -> list[Path]:
    return sorted(path for path in (root / "skills").glob("*") if (path / "SKILL.md").is_file())


def _maintenance_entries(folder: Path) -> list[Path]:
    return sorted(entry for entry in folder.iterdir() if entry.name in MAINTENANCE_NAMES)


def maintenance_files(root: Path) -> list[Finding]:
    """Row 8: source-maintenance files ship to users only when the distribution contract says so."""
    found: list[Path] = []
    for folder in [root, *_skill_dirs(root)]:
        found.extend(_maintenance_entries(folder))
    return [Finding(8, "maintenance_file_in_payload", entry.relative_to(root).as_posix()) for entry in found]


def missing_licence(root: Path, manifest: dict[str, object]) -> list[Finding]:
    """Row 9: a distribution needs a licence before anyone can decide whether it permits the route."""
    if isinstance(manifest.get("license"), str) or any((root / name).is_file() for name in LICENCE_FILES):
        return []
    return [Finding(9, "licence_missing", "plugin.json")]


def _user_invoked(skill: Path) -> bool:
    frontmatter, _, _ = read_frontmatter((skill / "SKILL.md").read_text(encoding="utf-8"))
    return frontmatter.get("disable-model-invocation") is True


def _implicit_allowed(skill: Path) -> bool | None:
    settings = skill / "agents" / "openai.yaml"
    if not settings.is_file():
        return None
    loaded = yaml.safe_load(settings.read_text(encoding="utf-8")) or {}
    policy = loaded.get("policy") if isinstance(loaded, dict) else None
    return policy.get("allow_implicit_invocation", True) if isinstance(policy, dict) else True


def _settings_disagree(skill: Path) -> bool:
    implicit = _implicit_allowed(skill)
    return implicit is not None and implicit == _user_invoked(skill)


def invocation_mismatch(root: Path) -> list[Finding]:
    """A skill is user-invoked in both hosts or in neither; a mismatch changes who can reach it."""
    mismatched = filter(_settings_disagree, _skill_dirs(root))
    return [Finding(10, "invocation_settings_disagree", skill.relative_to(root).as_posix()) for skill in mismatched]


def check(root: Path) -> list[Finding]:
    """Return every finding for the plugin root, in checklist row order."""
    manifest = _manifest(root)
    findings = [
        *duplicate_listing(root, manifest),
        *invocation_mismatch(root),
        *maintenance_files(root),
        *missing_licence(root, manifest),
    ]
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
