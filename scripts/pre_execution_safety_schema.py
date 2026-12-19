"""Expose the pre-execution safety evidence schema generator entrypoint."""

from scripts.package_safety_schema import append_pre_execution_safety_constraints

__all__ = ["append_pre_execution_safety_constraints"]
