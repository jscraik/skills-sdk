"""Expose the registry public-text schema generator entrypoint."""

from scripts.package_safety_schema import append_registry_identity_constraints

__all__ = ["append_registry_identity_constraints"]
