"""Private whole-plugin context capture for matched case execution."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, cast

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_matched_reference_path, require_portable_relative_path
from skills_sdk.evaluation.selected_case import SelectedCaseDefinition, _canonical_input_payload, _revalidate_definition
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.plugin import (
    PluginCapturedFile,
    PluginPackageValidation,
    PluginSkillBinding,
    PluginValidationPolicy,
)
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import DEFAULT_PROVIDER_CALL_LIMITS, JsonValue
from skills_sdk.validation.plugin_evidence import verify_plugin_package_validation
from skills_sdk.validation.plugin_package import _validate_plugin_with_payloads


@dataclass(frozen=True, slots=True)
class PluginExecutionContext:
    """Supply retained plugin evidence and an explicit bounded document selection."""

    root: Path
    validation: PluginPackageValidation
    driver_skill_path: str
    selected_skill_paths: tuple[str, ...]
    reference_paths: tuple[str, ...] = ()
    policy: PluginValidationPolicy | None = None
    safety_evidence: object = None


def _error(code: str, message: str) -> ContractError:
    """Create a stable private context error."""
    return ContractError(code=code, message=message)


def _validated_policy(context: PluginExecutionContext) -> PluginValidationPolicy:
    """Revalidate the independently supplied policy and bind it to retained evidence."""
    try:
        policy = PluginValidationPolicy.model_validate(context.policy if context.policy is not None else {})
    except (TypeError, ValueError, ContractError, RecursionError):
        raise _error("invalid_matched_plugin_context", "plugin context policy is invalid") from None
    if policy != context.validation.policy:
        raise _error("invalid_matched_plugin_context", "plugin context policy differs from retained evidence")
    return policy


def _validated_paths(context: PluginExecutionContext) -> tuple[str, ...]:
    """Validate selected child and reference paths without inspecting source."""
    selected = context.selected_skill_paths
    if not _bounded_sorted_paths(selected, 128) or not selected:
        raise _error("invalid_matched_plugin_context", "selected plugin skills must be sorted and unique")
    _require_selected_driver(context.driver_skill_path, selected)
    references = context.reference_paths
    if not _bounded_sorted_paths(references, 64):
        raise _error("invalid_matched_plugin_context", "plugin references must be sorted and unique")
    _require_portable_paths((*selected, context.driver_skill_path, *references))
    _require_selected_references(references, selected)
    return references


def _require_selected_driver(driver: str, selected: tuple[str, ...]) -> None:
    if type(driver) is not str or driver not in selected:
        raise _error("invalid_matched_plugin_context", "selected plugin skills must include the driver")


def _bounded_sorted_paths(paths: object, maximum: int) -> bool:
    if type(paths) is not tuple or len(paths) > maximum:
        return False
    return _canonical_paths(paths)


def _canonical_paths(paths: tuple[object, ...]) -> bool:
    if not all(map(_exact_path_text, paths)):
        return False
    return paths == tuple(sorted(set(cast(tuple[str, ...], paths))))


def _exact_path_text(value: object) -> bool:
    return type(value) is str


def _require_portable_paths(paths: tuple[str, ...]) -> None:
    for path in paths:
        try:
            require_portable_relative_path(path)
        except (TypeError, ValueError, ContractError):
            raise _error("invalid_matched_plugin_context", "plugin context paths must be portable") from None


def _require_selected_references(references: tuple[str, ...], selected: tuple[str, ...]) -> None:
    for path in references:
        try:
            require_matched_reference_path(path, selected)
        except (TypeError, ValueError, ContractError) as error:
            raise _error("invalid_matched_plugin_context", str(error)) from None


def _selected_bindings(
    definition: SelectedCaseDefinition, context: PluginExecutionContext
) -> tuple[PluginSkillBinding, ...]:
    """Bind the selected driver definition to retained whole-plugin child identities."""
    selected, driver = _resolved_child_bindings(context)
    if not all(map(_child_binding_passes, selected)):
        raise _error("invalid_matched_plugin_context", "selected plugin skills require passing child evidence")
    if driver.validation.candidate != definition.scenario_set.candidate:
        raise _error("invalid_matched_plugin_context", "driver definition does not bind the selected plugin child")
    if definition._package_root != context.root.absolute() / context.driver_skill_path:
        raise _error("invalid_matched_plugin_context", "driver package root does not bind the plugin root")
    return selected


def _resolved_child_bindings(
    context: PluginExecutionContext,
) -> tuple[tuple[PluginSkillBinding, ...], PluginSkillBinding]:
    by_path = {item.path: item for item in context.validation.skills}
    try:
        return tuple(by_path[path] for path in context.selected_skill_paths), by_path[context.driver_skill_path]
    except KeyError:
        raise _error(
            "invalid_matched_plugin_context", "selected plugin skill is not present in retained evidence"
        ) from None


def _child_binding_passes(item: PluginSkillBinding) -> bool:
    return item.validation.status == "pass" and item.validation.candidate is not None


def _require_fresh(context: PluginExecutionContext, policy: PluginValidationPolicy) -> None:
    """Require retained evidence to equal a fresh whole-plugin verification."""
    fresh = verify_plugin_package_validation(
        context.root,
        context.validation,
        source_revision=context.validation.candidate.source_revision if context.validation.candidate else "",
        policy=policy,
    )
    if fresh.status != "pass" or fresh != context.validation:
        raise _error("matched_plugin_source_changed", "plugin context requires unchanged verified source")


def _documents(context: PluginExecutionContext) -> list[JsonValue]:
    """Capture selected instructions and explicit Markdown references from plugin bytes."""
    files, payloads = _capture_context_documents(context)
    selected_documents = tuple(f"{path}/SKILL.md" for path in context.selected_skill_paths)
    paths = (*selected_documents, *context.reference_paths)
    if len(paths) != len(set(paths)):
        raise _error("invalid_matched_plugin_context", "plugin context document selection must be unique")
    return _decode_context_documents(files, payloads, paths)


def _capture_context_documents(
    context: PluginExecutionContext,
) -> tuple[tuple[PluginCapturedFile, ...], dict[str, bytes]]:
    """Read documents from the initial verification, before the independent post-render check."""
    retained = context.validation
    assert retained.candidate is not None
    fresh, payloads = _validate_plugin_with_payloads(context.root, retained.candidate.source_revision, retained.policy)
    if fresh.status != "pass" or fresh != retained:
        raise _error("matched_plugin_source_changed", "plugin context requires unchanged verified source")
    return fresh.files, payloads


def _decode_context_documents(
    files: tuple[PluginCapturedFile, ...], payloads: dict[str, bytes], paths: tuple[str, ...]
) -> list[JsonValue]:
    by_path = {item.path: item for item in files}
    try:
        return [
            {"path": path, "sha256": by_path[path].sha256, "text": payloads[path].decode("utf-8")} for path in paths
        ]
    except (KeyError, UnicodeError):
        raise _error("invalid_matched_plugin_context", "plugin context requires captured UTF-8 documents") from None


def prepare_matched_plugin_context(definition: SelectedCaseDefinition, context: PluginExecutionContext) -> JsonValue:
    """Prepare bounded generator input bound to fresh whole-plugin and child evidence."""
    return _prepare_context(definition, context)[1]


def _prepare_context(
    definition: SelectedCaseDefinition, context: PluginExecutionContext
) -> tuple[SelectedCaseDefinition, JsonValue]:
    if type(context) is not PluginExecutionContext or not isinstance(context.root, Path):
        raise _error("invalid_matched_plugin_context", "plugin execution context is invalid")
    definition = _revalidate_definition(definition)
    context = replace(context, validation=_validated_plugin_evidence(context.validation))
    policy = _validated_policy(context)
    _validated_paths(context)
    selected = _selected_bindings(definition, context)
    payload = _render_context(definition, context, selected)
    _require_context_budget(payload)
    _require_fresh(context, policy)
    return definition, payload


def _validated_plugin_evidence(value: PluginPackageValidation) -> PluginPackageValidation:
    try:
        validation = PluginPackageValidation.model_validate(value)
    except (TypeError, ValueError, ContractError, RecursionError):
        raise _error("invalid_matched_plugin_context", "plugin context evidence is invalid") from None
    if not _has_bound_plugin_capture(validation):
        raise _error("invalid_matched_plugin_context", "plugin context requires passing bound evidence")
    if validation != value:
        raise _error("invalid_matched_plugin_context", "plugin context evidence failed exact revalidation")
    return validation


def _has_bound_plugin_capture(validation: PluginPackageValidation) -> bool:
    return (
        validation.status == "pass" and validation.candidate is not None and validation.mode_manifest_sha256 is not None
    )


def _render_context(
    definition: SelectedCaseDefinition, context: PluginExecutionContext, selected: tuple[PluginSkillBinding, ...]
) -> JsonValue:
    documents = _documents(context)
    return {
        "prompt": definition.scenario_set.cases[0].prompt,
        "plugin_context": _render_plugin_documents(context, selected, documents),
    }


def _render_plugin_documents(
    context: PluginExecutionContext, selected: tuple[PluginSkillBinding, ...], documents: list[JsonValue]
) -> JsonValue:
    validation = context.validation
    assert validation.candidate is not None
    return {
        "candidate": validation.candidate.model_dump(mode="json"),
        "mode_manifest_sha256": validation.mode_manifest_sha256,
        "driver_skill_path": context.driver_skill_path,
        "selected_skills": [_recorded_child_identity(item) for item in selected],
        "documents": documents,
    }


def _recorded_child_identity(item: PluginSkillBinding) -> JsonValue:
    candidate = item.validation.candidate
    assert candidate is not None
    return {"path": item.path, "candidate": candidate.model_dump(mode="json")}


def _require_context_budget(payload: JsonValue) -> None:
    encoded_size = len(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    if encoded_size > DEFAULT_PROVIDER_CALL_LIMITS.input_bytes:
        raise _error("invalid_matched_plugin_context", "plugin context exceeds the provider input budget")


def _request_matches_plugin_context(
    definition: SelectedCaseDefinition,
    request: ProviderExecutionRequest,
    payload: JsonValue,
    context: PluginExecutionContext,
) -> bool:
    """Bind the actual child request without widening standalone selected-case inputs."""
    case = definition.scenario_set.cases[0]
    return (
        request.candidate == definition.scenario_set.candidate
        and request.scenario_set_id == definition.scenario_set.scenario_set_id
        and request.case_id == case.case_id
        and request.input_sha256 == canonical_json_sha256(payload)
        and payload == prepare_matched_plugin_context(definition, context)
    )


@dataclass(frozen=True, slots=True)
class PluginDeliveryProbe:
    """Private input commitment only. No matched score, provider call or host routing proof."""

    variant: Literal["baseline", "candidate"]
    candidate: PackageCandidateIdentity
    case_id: str
    check_contract_sha256: str
    documents: tuple[tuple[str, str], ...]
    input_sha256: str

    def verify_input(self, variant: Literal["baseline", "candidate"], payload: JsonValue) -> None:
        """Check an observed SDK generator input against this independently frozen selection."""
        if type(variant) is not str or variant != self.variant:
            raise _error("invalid_plugin_delivery", "delivery variant differs from the frozen probe")
        if canonical_json_sha256(_canonical_input_payload(payload)) != self.input_sha256:
            raise _error("invalid_plugin_delivery", "delivery input differs from the frozen probe")


def prepare_plugin_delivery_probe(
    definition: SelectedCaseDefinition,
    context: PluginExecutionContext,
    *,
    variant: Literal["baseline", "candidate"],
    expected_candidate: PackageCandidateIdentity,
) -> PluginDeliveryProbe:
    """Freeze one explicitly selected reference layout outside matched scoring."""
    if type(variant) is not str or variant not in ("baseline", "candidate"):
        raise _error("invalid_plugin_delivery", "delivery requires a named variant")
    definition, payload = _prepare_context(definition, context)
    if not context.reference_paths or type(expected_candidate) is not PackageCandidateIdentity:
        raise _error("invalid_plugin_delivery", "delivery requires references and a pinned identity")
    return _freeze_delivery(definition, payload, variant, expected_candidate)


def _document_hashes(documents: JsonValue) -> tuple[tuple[str, str], ...]:
    files = cast(list[dict[str, str]], documents)
    return tuple((item["path"], item["sha256"]) for item in files)


def _freeze_delivery(
    definition: SelectedCaseDefinition,
    payload: JsonValue,
    variant: Literal["baseline", "candidate"],
    expected: PackageCandidateIdentity,
) -> PluginDeliveryProbe:
    plugin = cast(dict[str, dict[str, JsonValue]], payload)["plugin_context"]
    candidate = PackageCandidateIdentity.model_validate(plugin["candidate"])
    if candidate != expected:
        raise _error("invalid_plugin_delivery", "delivery candidate differs from the pinned variant")
    hashes = _document_hashes(plugin["documents"])
    case_id = definition.scenario_set.cases[0].case_id
    return PluginDeliveryProbe(
        variant, candidate, case_id, definition.check_contract_sha256, hashes, canonical_json_sha256(payload)
    )


__all__ = [
    "PluginDeliveryProbe",
    "PluginExecutionContext",
    "prepare_matched_plugin_context",
    "prepare_plugin_delivery_probe",
]
