"""Portable provider identity and JSON input normalization."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints, field_validator
from pydantic_core import PydanticSerializationError

from skills_sdk.models.inventory import _ContractModel

ProviderSlug = Annotated[str, StringConstraints(max_length=64, pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")]
IdentityText = Annotated[str, StringConstraints(max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:+-]*$")]

_CREDENTIAL_PREFIXES = ("akia", "bearer", "ghp_", "github_pat_", "sk-", "xoxb-", "xoxp-")
_CREDENTIAL_COMPONENT_PATTERN = re.compile(
    rf"(?:^|[._:+-])(?:{'|'.join(re.escape(prefix) for prefix in _CREDENTIAL_PREFIXES)})",
    re.IGNORECASE,
)


class ProviderIdentity(_ContractModel):
    """Secret-free identity for the external producer of an observation."""

    schema_version: Literal["provider-identity/v1"] = "provider-identity/v1"
    provider_id: ProviderSlug
    provider_kind: Literal["llm", "agent", "external"]
    model_id: IdentityText
    version_or_digest: IdentityText
    adapter_id: ProviderSlug
    adapter_version_or_digest: IdentityText

    @field_validator(
        "provider_id", "model_id", "version_or_digest", "adapter_id", "adapter_version_or_digest", mode="before"
    )
    @classmethod
    def identity_text_is_redaction_safe(cls, value: object) -> object:
        if isinstance(value, str):
            if value != value.strip():
                raise ValueError("provider identity text must not contain surrounding whitespace")
            if _CREDENTIAL_COMPONENT_PATTERN.search(value):
                raise ValueError("provider identity text must not contain credential-shaped values")
        return value


ModelIdentityText = Annotated[
    str,
    StringConstraints(
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:+-]*(?:/[A-Za-z0-9][A-Za-z0-9._:+-]*)*$",
    ),
]

_V2_CREDENTIAL_PREFIXES = ("aiza", "akia", "bearer", "ghp_", "github_pat_", "hf_", "sk-", "xoxb-", "xoxp-")
_V2_CREDENTIAL_COMPONENT_PATTERN = re.compile(
    rf"(?:^|[._:+/-])(?:{'|'.join(re.escape(prefix) for prefix in _V2_CREDENTIAL_PREFIXES)})",
    re.IGNORECASE,
)
_URI_SCHEME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


class ProviderIdentityV2(_ContractModel):
    """Hardened provider identity for provider-bearing v2 contracts."""

    schema_version: Literal["provider-identity/v2"] = "provider-identity/v2"
    provider_id: ProviderSlug
    provider_kind: Literal["llm", "agent", "external"]
    model_id: ModelIdentityText
    version_or_digest: IdentityText
    adapter_id: ProviderSlug
    adapter_version_or_digest: IdentityText

    @field_validator("model_id", mode="before")
    @classmethod
    def model_id_is_not_a_uri(cls, value: object) -> object:
        if isinstance(value, str) and _URI_SCHEME_PATTERN.match(value):
            raise ValueError("provider model_id must not be a URI")
        return value

    @field_validator(
        "provider_id", "model_id", "version_or_digest", "adapter_id", "adapter_version_or_digest", mode="before"
    )
    @classmethod
    def identity_text_is_redaction_safe(cls, value: object) -> object:
        if isinstance(value, str):
            if value != value.strip():
                raise ValueError("provider identity text must not contain surrounding whitespace")
            if _V2_CREDENTIAL_COMPONENT_PATTERN.search(value):
                raise ValueError("provider identity text must not contain credential-shaped values")
        return value


_MAX_PROVIDER_EXECUTION_INPUT_NESTING_DEPTH = 100
_SERIALIZATION_FAILED = object()


def _model_json_or_failure(value: BaseModel) -> object:
    try:
        return value.model_dump(mode="json", warnings="none")
    except PydanticSerializationError:
        return _SERIALIZATION_FAILED


def _normalize_json_input(value: object, active: set[int] | None = None, depth: int = 0) -> object:
    if depth > _MAX_PROVIDER_EXECUTION_INPUT_NESTING_DEPTH:
        raise ValueError("provider execution input exceeds the maximum JSON nesting depth")
    if isinstance(value, BaseModel):
        return _normalize_nested_model(value, active, depth)
    if value is None or isinstance(value, (str, bool, int, float)):
        return _normalized_scalar(value)
    return _normalize_json_collection(value, active, depth)


def _normalize_nested_model(value: BaseModel, active: set[int] | None, depth: int) -> object:
    serialized = _model_json_or_failure(value)
    if serialized is _SERIALIZATION_FAILED:
        raise ValueError("provider execution nested model contains invalid field values") from None
    return _normalize_json_input(serialized, active, depth + 1)


def _normalized_scalar(value: object) -> object:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("provider execution input must not contain non-finite numbers")
    return value


def _normalize_json_collection(value: object, active: set[int] | None, depth: int) -> object:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise ValueError("provider execution input must contain only JSON-compatible values")
    if isinstance(value, Mapping | Sequence):
        return _normalize_container(value, active if active is not None else set(), depth + 1)
    if isinstance(value, Iterable):
        raise ValueError("provider execution input must use JSON-compatible containers")
    raise ValueError("provider execution input must contain only JSON-compatible values")


def _normalize_container(value: Mapping[object, object] | Sequence[object], active: set[int], depth: int) -> object:
    container_id = id(value)
    if container_id in active:
        raise ValueError("provider execution input must not contain cyclic containers")
    active.add(container_id)
    try:
        if isinstance(value, Mapping):
            return _normalize_mapping(value, active, depth)
        return tuple(_normalize_json_input(item, active, depth) for item in value)
    finally:
        active.remove(container_id)


def _normalize_mapping(value: Mapping[object, object], active: set[int], depth: int) -> dict[object, object]:
    if not all(isinstance(key, str) for key in value):
        raise ValueError("provider execution input object keys must be strings")
    return {key: _normalize_json_input(item, active, depth) for key, item in value.items()}
