"""Expose the local-check envelope schema generator entrypoint."""

from scripts.intake_schema import append_local_check_constraints

__all__ = ["append_local_check_constraints"]
