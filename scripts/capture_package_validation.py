"""Run the Skills SDK validator and persist a redacted maintainer diagnostic."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile


def _cleanup(temporary: Path) -> None:
    try:
        temporary.unlink()
    except OSError:
        print("skills-sdk validation diagnostic temporary file could not be removed", file=sys.stderr)


def _persist_failure(destination: Path, status: int) -> None:
    event = {
        "operation": "validate",
        "outcome": "blocked" if status == 2 else "failed",
        "exit_status": status,
    }
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent, delete=False) as pending:
        temporary = Path(pending.name)
        try:
            pending.write(json.dumps(event) + "\n")
            pending.close()
            os.link(temporary, destination)
        finally:
            _cleanup(temporary)


def _capture_failure(root: Path, log: Path, status: int) -> None:
    try:
        destination = log.parent.resolve() / log.name
        if destination.is_relative_to(root.resolve()):
            raise ValueError("diagnostics must stay outside the package")
        _persist_failure(destination, status)
    except (OSError, RuntimeError, ValueError):
        print("skills-sdk validation diagnostic could not be saved", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--diagnostic-file", required=True, type=Path)
    args = parser.parse_args(argv)
    return _validate_package(args.package, args.source_revision, args.diagnostic_file)


def _validate_package(root: Path, revision: str, log: Path) -> int:
    command = [sys.executable, "-m", "skills_sdk.cli.main"]
    arguments = ["validate", str(root.absolute()), "--source-revision", revision, "--json", "--robot"]
    try:
        status = subprocess.run([*command, *arguments], check=False).returncode
    except OSError:
        print("skills-sdk validation could not start", file=sys.stderr)
        status = 1
    if status:
        _capture_failure(root, log, status)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
