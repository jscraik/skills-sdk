"""Compatibility imports for the observed calibration CLI route."""

from skills_sdk.cli.matched import add_observed_calibration_parser as add_parser
from skills_sdk.cli.matched import run_observed_calibration as run

__all__ = ["add_parser", "run"]
