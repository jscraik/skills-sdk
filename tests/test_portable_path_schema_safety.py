"""Standalone schema and runtime parity for terminal-active portable paths."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from skills_sdk.core.errors import ContractError
from skills_sdk.core.paths import (
    PORTABLE_PATH_CONTROL_PATTERN,
    require_distinct_portable_restore_paths,
    require_portable_relative_path,
    require_portable_restore_path,
)
from skills_sdk.core.schema_registry import SCHEMA_NAMES, SchemaRegistry

FROZEN_PATH_SCHEMAS = frozenset({"scenario-observation.v1", "scenario-case-result.v1", "evaluation-receipt.v1"})


def _path_patterns(node: Any) -> list[str]:
    if isinstance(node, dict):
        own = _matching_portable_pattern(node.get("pattern"))
        return own + _child_path_patterns(node.values())
    if isinstance(node, list):
        return _child_path_patterns(node)
    return []


def _matching_portable_pattern(pattern: object) -> list[str]:
    if isinstance(pattern, str) and "(?![^/]*:)" in pattern:
        return [pattern]
    return []


def _child_path_patterns(children: Iterable[object]) -> list[str]:
    return [pattern for child in children for pattern in _path_patterns(child)]


def test_schema_control_pattern_matches_pinned_unicode_categories() -> None:
    pattern = re.compile(PORTABLE_PATH_CONTROL_PATTERN)
    actual = {codepoint for codepoint in range(0x110000) if pattern.fullmatch(chr(codepoint))}
    expected = {codepoint for codepoint in range(0x110000) if unicodedata.category(chr(codepoint)) in {"Cc", "Cf"}}

    assert actual == expected


@pytest.mark.parametrize("schema_name", sorted(SCHEMA_NAMES - FROZEN_PATH_SCHEMAS))
def test_standalone_portable_path_patterns_reject_controls(schema_name: str) -> None:
    schema = SchemaRegistry().load(schema_name)
    for pattern in _path_patterns(schema):
        validator = Draft202012Validator({"type": "string", "pattern": pattern})
        for character in ("\x00", "\x07", "\x1b", "\x85", "\u00ad", "\u202e", "\U00013430", "\U000e007f"):
            assert not validator.is_valid(f"evidence/{character}receipt.json"), (schema_name, repr(character))
        for value in ("références/指南-🙂.md", "evidence/𐀀.json"):
            assert validator.is_valid(value), schema_name
            assert require_portable_relative_path(value).as_posix() == value


def _legacy_payloads(path: str) -> dict[str, dict[str, Any]]:
    candidate = {"package_id": "synthetic-skill", "source_revision": "1" * 40, "content_sha256": "a" * 64}
    common = {
        "candidate": candidate,
        "scenario_set_id": "synthetic",
        "case_id": "case",
        "runner_id": "test",
        "runner_version_or_digest": "v1",
        "evidence_refs": [path],
    }
    observation = _observation(common)
    result = _case_result(common)
    receipt = _evaluation_receipt(candidate, result)
    return {"scenario-observation.v1": observation, "scenario-case-result.v1": result, "evaluation-receipt.v1": receipt}


def _observation(common: dict[str, Any]) -> dict[str, Any]:
    return {
        **common,
        "schema_version": "scenario-observation/v1",
        "status": "completed",
        "output_sha256": "b" * 64,
    }


def _case_result(common: dict[str, Any]) -> dict[str, Any]:
    return {
        **common,
        "schema_version": "scenario-case-result/v1",
        "status": "pass",
        "observation_sha256": "b" * 64,
    }


def _evaluation_receipt(candidate: dict[str, str], result: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "evaluation-receipt/v1",
        "receipt_id": "synthetic-1",
        "candidate": candidate,
        "lane": "evaluation",
        "scenario_set_id": "synthetic",
        "status": "pass",
        "score": 1.0,
        "case_results": [result],
        "scorer": _scorer(candidate),
    }


def _scorer(candidate: dict[str, str]) -> dict[str, Any]:
    return {
        "schema_version": "scorer-profile/v1",
        "candidate": candidate,
        "scorer_id": "synthetic",
        "scorer_type": "deterministic",
        "version_or_digest": "v1",
        "pass_threshold": 1.0,
        "deterministic_checks_first": True,
        "calibration_required": False,
    }


@pytest.mark.parametrize("schema_name", sorted(FROZEN_PATH_SCHEMAS))
@pytest.mark.parametrize("character", ["\x07", "\u202e", "\U000e007f"])
def test_frozen_schema_acceptance_does_not_waive_runtime_safety(schema_name: str, character: str) -> None:
    registry = SchemaRegistry()
    schema = registry.load(schema_name)
    payload = _legacy_payloads(f"evidence/{character}receipt.json")[schema_name]

    assert _path_patterns(schema)
    assert Draft202012Validator(schema).is_valid(payload)
    with pytest.raises(ContractError):
        registry.validate(schema_name, payload)
    registry.validate(schema_name, _legacy_payloads("références/指南-🙂.md")[schema_name])


@pytest.mark.parametrize(
    "value",
    [
        "/" + "tmp/receipt.json",
        "../receipt.json",
        "C:/receipt.json",
        "a\\b.json",
        "receipt.json\n",
        "receipt.json\r",
        "receipt\tname.json",
        "receipt\x07name.json",
        "receipt\x1b[31mname.json",
        "receipt\x9b31mname.json",
        "receipt\u202ename.json",
        "receipt\u2066name.json",
        "   ",
    ],
)
def test_non_portable_paths_are_rejected(value: str) -> None:
    with pytest.raises(ContractError, match="invalid_portable_path"):
        require_portable_relative_path(value)


def test_printable_unicode_paths_remain_portable() -> None:
    value = "références/指南-🙂.md"

    assert require_portable_relative_path(value).as_posix() == value


@pytest.mark.parametrize(
    "value",
    [
        "NUL",
        "assets/COM1.log",
        "references/guide.md.",
        "references/guide.md ",
        "assets/a?.txt",
        "assets/a:b",
    ],
)
def test_restore_paths_reject_host_rewritten_components(value: str) -> None:
    with pytest.raises(ContractError, match="invalid_portable_restore_path"):
        require_portable_restore_path(value)


@pytest.mark.parametrize(
    "paths",
    [
        ("SKILL.md", "skill.md"),
        ("café.txt", "cafe\u0301.txt"),
        ("Straße", "STRASSE"),
        ("assets/a.txt", "Assets/b.txt"),
        ("assets", "assets/file.txt"),
    ],
)
def test_restore_paths_reject_file_and_parent_aliases(paths: tuple[str, ...]) -> None:
    with pytest.raises(ContractError, match="portable_restore_path_collision"):
        require_distinct_portable_restore_paths(paths, include_parents=True)


def test_restore_paths_preserve_distinct_unicode_and_shared_parents() -> None:
    paths = ("references/résumé.md", "references/指南-🙂.md")

    require_distinct_portable_restore_paths(paths, include_parents=True)
    assert tuple(require_portable_restore_path(value).as_posix() for value in paths) == paths
