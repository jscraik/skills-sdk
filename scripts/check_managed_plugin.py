"""Run the checkout subset of the SOP-03 managed plugin checklist.

Prefer the installed check-managed-plugin command for a complete mechanical
report. This compatibility route prints flat findings and names the checks it
ran on stderr. Rights and the accuracy of the reference notes need review.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from skills_sdk.host.managed_checklist import CHECKLIST_ROWS, Finding, check_rows, ordered_findings
from skills_sdk.host.managed_checklist import check as check
from skills_sdk.host.managed_checklist import reference_notes as reference_notes


def _report(findings: list[Finding], as_json: bool) -> None:
    if as_json:
        print(json.dumps([asdict(finding) for finding in findings], indent=2))
        return
    for finding in findings:
        print(f"row {finding.row}: {finding.code}: {finding.path}")


def _verdict(rows: dict[int, list[Finding]], passed: bool) -> str:
    """Report observed coverage even when a skipped check would have had no findings."""
    names = [str(row) for row in sorted(CHECKLIST_ROWS.intersection(rows))]
    coverage = ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names) or "none"
    status = "pass" if passed else "blocked"
    return f"check-managed-plugin: {status} (checked rows {coverage}; this script does not validate any other row)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check managed plugin checklist rows 2, 8, 9, 10 and 11.")
    parser.add_argument("plugin_root", type=Path)
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    arguments = parser.parse_args(argv)
    rows = check_rows(arguments.plugin_root)
    findings = ordered_findings(rows)
    passed = rows.keys() == CHECKLIST_ROWS and not findings
    _report(findings, arguments.json)
    print(_verdict(rows, passed), file=sys.stderr)
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
