"""Check the managed plugin checklist rows that have no SDK command.

Rows 2, 8, 9, 10 and 11 of the SOP-03 managed plugin checklist have no SDK verification
command; row 10 is repaired with `skills-sdk prepare-invocation`, not by this script.
This read-only check finds the mechanical part of each: a duplicate OpenAI listing
manifest (row 2), maintenance files in the delivered payload (row 8), a missing
licence (row 9), skills whose Claude or Codex invocation setting disagrees with
the skill's `metadata.invocation` field (row 10), and reference files that SKILL.md does not introduce with a condition,
an approximate size and a reading mode (row 11). Unreadable inputs become located
findings rather than tracebacks. Exit 0 means no finding; exit 2 lists findings.
The licence decision itself stays a human review.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from skills_sdk.host.managed_checklist import Finding, check
from skills_sdk.host.managed_checklist import reference_notes as reference_notes


def _report(findings: list[Finding], as_json: bool) -> None:
    if as_json:
        print(json.dumps([asdict(finding) for finding in findings], indent=2))
        return
    for finding in findings:
        print(f"row {finding.row}: {finding.code}: {finding.path}")


def _verdict(findings: list[Finding], description: str) -> str:
    """Name the rows checked, so a run from an older checkout that skips some rows is not read as a pass."""
    rows = description.removeprefix("Check managed plugin checklist rows ").rstrip(".")
    if any(finding.code == "manifest_unreadable" for finding in findings):
        rows = rows.removeprefix("2, ")
    status = "blocked" if findings else "pass"
    return f"check-managed-plugin: {status} (checked rows {rows}; this script does not validate any other row)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check managed plugin checklist rows 2, 8, 9, 10 and 11.")
    parser.add_argument("plugin_root", type=Path)
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    arguments = parser.parse_args(argv)
    findings = check(arguments.plugin_root)
    _report(findings, arguments.json)
    print(_verdict(findings, parser.description or ""), file=sys.stderr)
    return 2 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
