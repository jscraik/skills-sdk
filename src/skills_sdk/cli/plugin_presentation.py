"""Expose the read-only plugin presentation CLI handlers."""

from skills_sdk.cli.plugin import _add_presentation_parser as add_parser
from skills_sdk.cli.plugin import _run_presentation as run

__all__ = ["add_parser", "run"]
