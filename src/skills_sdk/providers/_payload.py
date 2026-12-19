"""Bounded validation and serialization of provider payloads and metadata."""

from __future__ import annotations

import json
import math
from datetime import datetime
from decimal import Decimal
from typing import cast

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.provider_call import ProviderCostObservation
from skills_sdk.models.provider_execution import ProviderExecutionRequest, ProviderUsageMetadata
from skills_sdk.providers.types import JsonValue, ProviderCallLimits

_MAX_PROVIDER_METADATA_BYTES = 65_536
_MAX_PROVIDER_METADATA_ITEMS = 256
_MAX_PROVIDER_METADATA_ITEM_BYTES = 4_096


def _canonical_bytes(value: JsonValue) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _metadata_text(value: object, invalid_code: str) -> str:
    if type(value) is not str:
        raise ContractError(invalid_code, "provider metadata contains an invalid string")
    text = str.__str__(value)
    if len(text) > _MAX_PROVIDER_METADATA_ITEM_BYTES:
        raise ContractError("provider_metadata_too_large", "provider metadata exceeds the byte limit")
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError:
        raise ContractError(invalid_code, "provider metadata strings must be valid UTF-8") from None
    if len(encoded) > _MAX_PROVIDER_METADATA_ITEM_BYTES:
        raise ContractError("provider_metadata_too_large", "provider metadata exceeds the byte limit")
    return text


def _validate_evidence_refs(value: object, invalid_code: str) -> tuple[str, ...]:
    if type(value) is not tuple:
        raise ContractError(invalid_code, "provider evidence refs have an invalid container")
    if len(value) > _MAX_PROVIDER_METADATA_ITEMS:
        raise ContractError("provider_metadata_too_large", "provider metadata exceeds the item limit")
    canonical_size = 2
    for index, item in enumerate(value):
        text = _metadata_text(item, invalid_code)
        canonical_size += len(_canonical_bytes(text)) + int(index != 0)
        if canonical_size > _MAX_PROVIDER_METADATA_BYTES:
            raise ContractError("provider_metadata_too_large", "provider metadata exceeds the byte limit")
    return cast(tuple[str, ...], value)


def _require_metadata_budget(value: JsonValue, invalid_code: str) -> None:
    try:
        size = len(_canonical_bytes(value))
    except (TypeError, ValueError):
        raise ContractError(invalid_code, "provider metadata failed serialization") from None
    if size > _MAX_PROVIDER_METADATA_BYTES:
        raise ContractError("provider_metadata_too_large", "provider metadata exceeds the byte limit")


def _validate_usage(value: object) -> ProviderUsageMetadata | None:
    if value is None:
        return None
    if type(value) is not ProviderUsageMetadata:
        raise ContractError("invalid_provider_event", "provider usage evidence failed validation")
    _metadata_text(getattr(value, "unit_kind", None), "invalid_provider_event")
    _validate_usage_counts(value)
    try:
        payload = value.model_dump(mode="json", warnings="none")
        return ProviderUsageMetadata.model_validate(payload)
    except (PydanticSerializationError, TypeError, ValueError):
        raise ContractError("invalid_provider_event", "provider usage evidence failed validation") from None


def _validate_usage_counts(value: ProviderUsageMetadata) -> None:
    counts = (
        getattr(value, "input_units", None),
        getattr(value, "output_units", None),
        getattr(value, "total_units", None),
    )
    if any(type(count) is not int for count in counts):
        raise ContractError("invalid_provider_event", "provider usage evidence failed validation")
    if any(cast(int, count).bit_length() > _MAX_PROVIDER_METADATA_BYTES * 4 for count in counts):
        raise ContractError("provider_metadata_too_large", "provider metadata exceeds the byte limit")


def _validate_cost(value: object) -> ProviderCostObservation | None:
    if value is None:
        return None
    if type(value) is not ProviderCostObservation:
        raise ContractError("invalid_provider_event", "provider cost evidence failed validation")
    _validate_cost_amount(getattr(value, "amount", None))
    _validate_cost_text(value)
    try:
        payload = value.model_dump(mode="json", warnings="none")
        return ProviderCostObservation.model_validate(payload)
    except (PydanticSerializationError, TypeError, ValueError):
        raise ContractError("invalid_provider_event", "provider cost evidence failed validation") from None


def _validate_cost_amount(amount: object) -> None:
    if type(amount) is str:
        _metadata_text(amount, "invalid_provider_event")
    elif type(amount) is not Decimal:
        raise ContractError("invalid_provider_event", "provider cost evidence failed validation")
    elif amount.__sizeof__() > _MAX_PROVIDER_METADATA_BYTES:
        raise ContractError("provider_metadata_too_large", "provider metadata exceeds the byte limit")
    else:
        _metadata_text(str(amount), "invalid_provider_event")


def _validate_cost_text(value: ProviderCostObservation) -> None:
    _metadata_text(getattr(value, "currency", None), "invalid_provider_event")
    _metadata_text(getattr(value, "claimed_by", None), "invalid_provider_event")
    if type(getattr(value, "observed_at", None)) not in {datetime, str}:
        raise ContractError("invalid_provider_event", "provider cost evidence failed validation")
    if type(getattr(value, "observed_at", None)) is str:
        _metadata_text(getattr(value, "observed_at", None), "invalid_provider_event")


def _validate_request_and_input(
    request: ProviderExecutionRequest, input_payload: JsonValue, limits: ProviderCallLimits
) -> tuple[ProviderExecutionRequest, JsonValue]:
    request = _revalidated_request(request)
    normalized = _normalize_json(input_payload, 0, limits.nesting_depth, set())
    _validate_input_budget(normalized, limits)
    if canonical_json_sha256(normalized) != request.input_sha256:
        raise ContractError("provider_input_digest_mismatch", "provider input digest does not match the request")
    return request, normalized


def _revalidated_request(request: ProviderExecutionRequest) -> ProviderExecutionRequest:
    try:
        request = ProviderExecutionRequest.model_validate(request)
    except ValidationError:
        raise ContractError("invalid_provider_request", "provider request failed revalidation") from None
    if request.status != "prepared":
        raise ContractError("unsupported_provider_request", "provider call requires a prepared request")
    return request


def _validate_input_budget(value: JsonValue, limits: ProviderCallLimits) -> None:
    if len(_canonical_bytes(value)) > limits.input_bytes:
        raise ContractError("provider_input_too_large", "provider input exceeds the byte limit")
    if (
        isinstance(value, dict)
        and "metadata" in value
        and len(_canonical_bytes(value["metadata"])) > limits.metadata_bytes
    ):
        raise ContractError("provider_metadata_too_large", "provider metadata exceeds the byte limit")


def _normalize_json(value: object, depth: int, maximum_depth: int, active: set[int]) -> JsonValue:
    if depth > maximum_depth:
        raise ContractError("provider_input_depth_exceeded", "provider input exceeds the nesting-depth limit")
    return _normalize_input_value(value, depth, maximum_depth, active)


def _normalize_input_value(value: object, depth: int, maximum_depth: int, active: set[int]) -> JsonValue:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, str):
        _validate_utf8(value, "provider input strings must be valid UTF-8")
        return value
    if isinstance(value, float):
        return _normalize_input_float(value)
    return _normalize_input_container(value, depth + 1, maximum_depth, active)


def _normalize_input_float(value: float) -> float:
    if not math.isfinite(value):
        raise ContractError("invalid_provider_input", "provider input contains a non-finite number")
    return value


def _validate_utf8(value: str, message: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ContractError("invalid_provider_input", message) from None


def _normalize_input_container(value: object, depth: int, maximum_depth: int, active: set[int]) -> JsonValue:
    if not isinstance(value, list | dict):
        raise ContractError("invalid_provider_input", "provider input must contain only JSON-compatible values")
    return _normalize_input_children(value, depth, maximum_depth, active)


def _normalize_input_children(
    value: list[object] | dict[object, object], depth: int, maximum_depth: int, active: set[int]
) -> JsonValue:
    identity = id(value)
    if identity in active:
        raise ContractError("invalid_provider_input", "provider input contains a cyclic container")
    active.add(identity)
    try:
        if isinstance(value, list):
            return [_normalize_json(item, depth, maximum_depth, active) for item in list.__iter__(value)]
        return _normalize_input_object(value, depth, maximum_depth, active)
    finally:
        active.remove(identity)


def _normalize_input_object(
    value: dict[object, object], depth: int, maximum_depth: int, active: set[int]
) -> dict[str, JsonValue]:
    _validate_object_keys(value)
    typed = cast(dict[str, object], value)
    return {key: _normalize_json(item, depth, maximum_depth, active) for key, item in dict.items(typed)}


def _validate_object_keys(value: dict[object, object]) -> None:
    if not all(isinstance(key, str) for key in dict.__iter__(value)):
        raise ContractError("invalid_provider_input", "provider input object keys must be strings")
    for key in dict.__iter__(value):
        _validate_utf8(cast(str, key), "provider input keys must be valid UTF-8")
