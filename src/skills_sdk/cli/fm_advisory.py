"""Compatibility imports for the separate optional advisory command."""

from skills_sdk.cli._evaluation_commands import add_fm_advisory_parser as add_parser
from skills_sdk.cli._evaluation_commands import run_fm_advisory as run

__all__ = ["add_parser", "run"]
