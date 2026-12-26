"""Packaged JSON Schema discovery and validation."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource

from skills_sdk.core.contract_values import (
    MAX_JSON_NESTING_DEPTH as MAX_JSON_NESTING_DEPTH,
)
from skills_sdk.core.contract_values import (
    JsonValue,
    _require_json_value,
)
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_models import SCHEMA_NAMES as SCHEMA_NAMES
from skills_sdk.core.schema_models import schema_model


@contextmanager
def _binding_error(message: str) -> Generator[None]:
    try:
        yield
    except (ValidationError, ValueError) as error:
        details = tuple(str(item) for item in error.errors()) if isinstance(error, ValidationError) else (str(error),)
        raise ContractError("contract_validation_failed", message, details) from error


@dataclass(frozen=True, slots=True)
class SchemaRegistry:
    """Resolve only known, packaged schema versions."""

    def load(self, name: str) -> dict[str, Any]:
        """Load and structurally check one known packaged schema."""
        if name not in SCHEMA_NAMES:
            raise ContractError("unknown_schema", f"unsupported schema: {name}")
        resource = files("skills_sdk.schemas").joinpath(f"{name}.schema.json")
        try:
            payload = json.loads(resource.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ContractError("invalid_schema_resource", f"cannot load schema: {name}", (str(error),)) from error
        if not isinstance(payload, dict):
            raise ContractError("invalid_schema_resource", f"schema is not an object: {name}")
        Draft202012Validator.check_schema(payload)
        return payload

    def validate(self, name: str, payload: object) -> None:
        """Validate a payload against structural and semantic schema rules."""
        if name not in SCHEMA_NAMES:
            raise ContractError("unknown_schema", f"unsupported schema: {name}")
        if type(self) is SchemaRegistry:
            schema = _packaged_schema(name)

            registry = _packaged_registry()
        else:
            schemas, registry = _build_validation_resources(self)
            schema = schemas[name]
        validator = Draft202012Validator(schema, format_checker=FormatChecker(), registry=registry)
        normalized_payload = _require_json_value(payload)
        _validate_structure(name, validator, normalized_payload)
        self._validate_registered_model(name, normalized_payload)

    def validate_package_safety_evidence_against_package_receipt(
        self, payload: object, package_receipt: object
    ) -> None:
        """Validate safety evidence against one supplied package-receipt/v2 object."""

        self.validate("package-safety-evidence.v1", payload)
        if isinstance(package_receipt, Mapping):
            self.validate("package-receipt.v2", package_receipt)
        with _binding_error("package-safety-evidence.v1 rejected the upstream package receipt binding"):
            from skills_sdk.models.packaging import PackageReceiptV2
            from skills_sdk.models.safety import PackageSafetyEvidenceReceipt

            safety_receipt = PackageSafetyEvidenceReceipt.model_validate(payload)
            upstream_receipt = PackageReceiptV2.model_validate(package_receipt)
            safety_receipt.validate_against_package_receipt(upstream_receipt)

    def validate_provider_execution_request_against_safety_evidence(
        self, payload: object, safety_receipt: object
    ) -> None:
        """Validate one provider request against its supplied safety receipt."""

        self.validate("provider-execution-request.v1", payload)
        self.validate("package-safety-evidence.v1", safety_receipt)
        with _binding_error("provider-execution-request.v1 rejected the package safety evidence binding"):
            from skills_sdk.models.provider_execution import ProviderExecutionRequest
            from skills_sdk.models.safety import PackageSafetyEvidenceReceipt

            request = ProviderExecutionRequest.model_validate(payload)
            safety = PackageSafetyEvidenceReceipt.model_validate(safety_receipt)
            request.validate_against_package_safety_evidence(safety)

    def validate_provider_execution_result_against_request(
        self,
        payload: object,
        request_payload: object,
    ) -> None:
        """Validate one provider result against its supplied execution request."""

        self.validate("provider-execution-result.v1", payload)
        self.validate("provider-execution-request.v1", request_payload)
        with _binding_error("provider-execution-result.v1 rejected the provider request binding"):
            from skills_sdk.models.provider_execution import ProviderExecutionRequest, ProviderExecutionResult

            result = ProviderExecutionResult.model_validate(payload)
            request = ProviderExecutionRequest.model_validate(request_payload)
            result.validate_against_request(request)

    def validate_provider_execution_replay_against_prior_result(
        self,
        payload: object,
        replayed_payload: object,
    ) -> None:
        """Validate replay provenance against one supplied prior result."""

        self.validate("provider-execution-result.v1", payload)
        self.validate("provider-execution-result.v1", replayed_payload)
        with _binding_error("provider-execution-result.v1 rejected the replay provenance binding"):
            from skills_sdk.models.provider_execution import ProviderExecutionResult

            result = ProviderExecutionResult.model_validate(payload)
            replayed_result = ProviderExecutionResult.model_validate(replayed_payload)
            result.validate_against_replayed_result(replayed_result)

    @staticmethod
    def _validate_registered_model(name: str, payload: object) -> None:
        """Apply semantic invariants after structural schema validation."""

        model = schema_model(name)
        if model is None:
            return

        try:
            if name in {"runtime-copy-comparison.v1", "entrypoint-maintenance-result.v1", "pr-sweep-validation.v1"}:
                model.model_validate_json(json.dumps(payload))
            else:
                model.model_validate(payload)
        except ValidationError as error:
            details = tuple(item["msg"] for item in error.errors())
            raise ContractError("contract_validation_failed", f"{name} rejected the payload", details) from error


def _validate_structure(name: str, validator: Draft202012Validator, payload: JsonValue) -> None:
    errors = sorted(validator.iter_errors(payload), key=lambda error: tuple(str(part) for part in error.path))
    if errors:
        if name in {"pr-sweep-validation.v1", "managed-plugin-report.v1"}:
            details = tuple(f"schema constraint failed: {error.validator}" for error in errors)
        else:
            details = tuple(error.message for error in errors)
        raise ContractError("contract_validation_failed", f"{name} rejected the payload", details)


def _packaged_registry() -> Registry:
    # referencing wraps attrs.frozen, hiding its generated constructor from mypy.
    registry_factory: Callable[..., Registry] = Registry
    return registry_factory(retrieve=_retrieve_packaged_schema)


def _build_validation_resources(loader: SchemaRegistry) -> tuple[dict[str, dict[str, Any]], Registry]:
    """Build private, prechecked schemas and their reference resolver."""
    schemas = {name: loader.load(name) for name in SCHEMA_NAMES}
    registry = Registry().with_resources((schema["$id"], Resource.from_contents(schema)) for schema in schemas.values())
    return schemas, registry


@cache
def _packaged_schema(name: str) -> dict[str, Any]:
    """Share only private, checked schemas across validation calls."""
    return SchemaRegistry().load(name)


def _retrieve_packaged_schema(uri: str) -> Resource:
    """Resolve external references only to known package resources."""
    for name in SCHEMA_NAMES:
        if uri == f"https://schemas.skills-sdk.dev/{name}.schema.json":
            schema = _packaged_schema(name)
            if schema["$id"] == uri:
                return Resource.from_contents(schema)
    raise NoSuchResource(uri)
