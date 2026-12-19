"""Portable Skills SDK contracts."""

from importlib import import_module as _import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from skills_sdk.core.errors import ContractError
    from skills_sdk.core.receipts import Blocker, CandidateIdentity, Receipt, parse_receipt
    from skills_sdk.core.schema_registry import SchemaRegistry

_MODULES = {
    "ContractError": "skills_sdk.core.errors",
    "Blocker": "skills_sdk.core.receipts",
    "CandidateIdentity": "skills_sdk.core.receipts",
    "Receipt": "skills_sdk.core.receipts",
    "parse_receipt": "skills_sdk.core.receipts",
    "SchemaRegistry": "skills_sdk.core.schema_registry",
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


__all__ = ["Blocker", "CandidateIdentity", "ContractError", "Receipt", "SchemaRegistry", "parse_receipt"]
