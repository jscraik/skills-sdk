"""Compatibility entrypoint for the installed check-managed-plugin command."""

from __future__ import annotations

import sys

from skills_sdk.cli.main import main as sdk_main


def main(argv: list[str] | None = None) -> int:
    return sdk_main(["check-managed-plugin", *(sys.argv[1:] if argv is None else argv)])


if __name__ == "__main__":
    raise SystemExit(main())
