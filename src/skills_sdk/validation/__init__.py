"""Portable package validation services."""

from importlib import import_module as _import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from skills_sdk.validation.content_review import assess_content_review
    from skills_sdk.validation.plugin_evidence import verify_plugin_package_validation
    from skills_sdk.validation.plugin_package import validate_plugin_package
    from skills_sdk.validation.plugin_presentation import check_plugin_presentation
    from skills_sdk.validation.pr_sweep import validate_pr_sweep_dirty_closeout, validate_recurring_findings
    from skills_sdk.validation.security_screening import screen_package_security
    from skills_sdk.validation.skill_package import SkillValidationPolicy, validate_skill_package

_MODULES = {
    "assess_content_review": "skills_sdk.validation.content_review",
    "verify_plugin_package_validation": "skills_sdk.validation.plugin_evidence",
    "validate_plugin_package": "skills_sdk.validation.plugin_package",
    "check_plugin_presentation": "skills_sdk.validation.plugin_presentation",
    "validate_pr_sweep_dirty_closeout": "skills_sdk.validation.pr_sweep",
    "validate_recurring_findings": "skills_sdk.validation.pr_sweep",
    "screen_package_security": "skills_sdk.validation.security_screening",
    "SkillValidationPolicy": "skills_sdk.validation.skill_package",
    "validate_skill_package": "skills_sdk.validation.skill_package",
}


def __getattr__(name: str) -> object:
    """Resolve public exports without importing unrelated services at startup."""
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = _MODULES[name]
    value = getattr(_import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__))


__all__ = [
    "SkillValidationPolicy",
    "assess_content_review",
    "check_plugin_presentation",
    "screen_package_security",
    "validate_plugin_package",
    "validate_pr_sweep_dirty_closeout",
    "validate_recurring_findings",
    "validate_skill_package",
    "verify_plugin_package_validation",
]
