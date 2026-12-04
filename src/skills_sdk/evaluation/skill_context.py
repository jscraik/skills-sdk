"""Private, candidate-bound provider inputs captured without following symlinks."""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import TypeGuard, cast

from skills_sdk.core.digests import candidate_content_sha256, canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import require_portable_relative_path
from skills_sdk.evaluation.selected_case import SelectedCaseDefinition, _revalidate_definition
from skills_sdk.models.packaging import PackageManifestFile
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.providers import DEFAULT_PROVIDER_CALL_LIMITS, JsonValue
from skills_sdk.validation.skill_package import SkillValidationPolicy, _scan_files

_EXCLUDED_REFERENCE_TERMS = ("eval", "scorer", "rubric", "calibration", "heldout", "held-out", "hidden")


def prepare_selected_case_context(
    definition: SelectedCaseDefinition, reference_paths: tuple[str, ...] = ()
) -> JsonValue:
    """Bind actual instructions and explicitly selected Markdown references.

    Raw source stays in private provider input, never a portable receipt. Known
    evaluation, scorer, rubric and calibration documents are excluded. Selection
    is explicit; this function does not claim all references are necessary.
    """
    validated = _revalidate_definition(definition)
    _validate_reference_selection(reference_paths)
    payload = _context_payload(validated, reference_paths)
    _require_input_budget(payload)
    return payload


def _validate_reference_selection(reference_paths: tuple[str, ...]) -> None:
    if not _bounded_reference_selection(reference_paths):
        raise ValueError("skill context requires unique bounded reference selection")
    for path in reference_paths:
        _require_visible_markdown(path)


def _bounded_reference_selection(paths: tuple[str, ...]) -> bool:
    return type(paths) is tuple and len(paths) <= 64 and len(set(paths)) == len(paths)


def _require_visible_markdown(path: str) -> None:
    require_portable_relative_path(path)
    parsed = PurePosixPath(path)
    if parsed.parts[0] != "references" or parsed.suffix.casefold() not in {".md", ".markdown"}:
        raise ValueError("skill context excludes hidden evaluation inputs")
    if _mentions_evaluation(parsed):
        raise ValueError("skill context excludes hidden evaluation inputs")


def _mentions_evaluation(path: PurePosixPath) -> bool:
    return any(term in part.casefold() for part in path.parts for term in _EXCLUDED_REFERENCE_TERMS)


def _context_payload(definition: SelectedCaseDefinition, paths: tuple[str, ...]) -> JsonValue:
    files, captured = _bound_capture(definition)
    documents = _selected_documents(("SKILL.md", *sorted(paths)), files, captured)
    return {
        "prompt": definition.scenario_set.cases[0].prompt,
        "skill_context": {
            "candidate": definition.scenario_set.candidate.model_dump(mode="json"),
            "documents": documents,
        },
    }


def _bound_capture(definition: SelectedCaseDefinition) -> tuple[list[PackageManifestFile], dict[str, bytes]]:
    files, findings, captured = _scan_files(definition._package_root, SkillValidationPolicy())
    identity = definition.scenario_set.candidate
    if findings or candidate_content_sha256(files) != identity.content_sha256:
        raise ContractError(
            code="skill_context_source_changed", message="Skill context requires unchanged captured source."
        )
    return files, captured


def _selected_documents(
    paths: tuple[str, ...], files: list[PackageManifestFile], captured: dict[str, bytes]
) -> list[JsonValue]:
    by_path = {item.path: item for item in files}
    try:
        return [_document(path, by_path, captured) for path in paths]
    except (KeyError, UnicodeError):
        raise ValueError("skill context requires readable selected UTF-8 documents") from None


def _document(path: str, files: dict[str, PackageManifestFile], captured: dict[str, bytes]) -> dict[str, JsonValue]:
    return {"path": path, "sha256": files[path].sha256, "text": captured[path].decode("utf-8")}


def _require_input_budget(payload: JsonValue) -> None:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > DEFAULT_PROVIDER_CALL_LIMITS.input_bytes:
        raise ValueError("skill context exceeds the provider input budget")


def _context_matches_definition(definition: SelectedCaseDefinition, payload: JsonValue) -> bool:
    documents = _context_documents(payload)
    if documents is None or not all(map(_valid_document, documents)):
        return False
    paths = _document_paths(documents)
    if paths[0] != "SKILL.md":
        return False
    try:
        return payload == prepare_selected_case_context(definition, paths[1:])
    except (TypeError, ValueError, ContractError, OSError):
        return False


def _context_documents(payload: JsonValue) -> list[JsonValue] | None:
    if not isinstance(payload, dict) or set(payload) != {"prompt", "skill_context"}:
        return None
    return _private_documents(payload.get("skill_context"))


def _private_documents(context: JsonValue) -> list[JsonValue] | None:
    if not isinstance(context, dict) or set(context) != {"candidate", "documents"}:
        return None
    documents = context.get("documents")
    return documents if _bounded_document_list(documents) else None


def _bounded_document_list(documents: JsonValue) -> TypeGuard[list[JsonValue]]:
    return isinstance(documents, list) and 1 <= len(documents) <= 65


def _valid_document(item: JsonValue) -> bool:
    return isinstance(item, dict) and isinstance(item.get("path"), str)


def _document_paths(documents: list[JsonValue]) -> tuple[str, ...]:
    validated = cast(list[dict[str, JsonValue]], documents)
    return tuple(cast(str, item["path"]) for item in validated)


def _request_matches_context_or_prompt(
    definition: SelectedCaseDefinition, request: ProviderExecutionRequest, input_payload: JsonValue
) -> bool:
    case = definition.scenario_set.cases[0]
    input_matches = input_payload == {"prompt": case.prompt} or _context_matches_definition(definition, input_payload)
    return (
        _request_targets_case(definition, request)
        and input_matches
        and request.input_sha256 == canonical_json_sha256(input_payload)
    )


def _request_targets_case(definition: SelectedCaseDefinition, request: ProviderExecutionRequest) -> bool:
    scenarios = definition.scenario_set
    return (
        request.candidate == scenarios.candidate
        and request.scenario_set_id == scenarios.scenario_set_id
        and request.case_id == scenarios.cases[0].case_id
    )
