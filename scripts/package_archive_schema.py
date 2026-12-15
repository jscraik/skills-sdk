"""Expose the package archive receipt schema generator entrypoint."""

from scripts.intake_schema import append_package_archive_constraints

__all__ = ["append_package_archive_constraints"]
