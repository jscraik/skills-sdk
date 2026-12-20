from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models.validation import SkillPackageFinding, SkillPackageValidation, ValidationSeverity
from skills_sdk.packaging import build_skill_package
from skills_sdk.validation import SkillValidationPolicy, validate_skill_package
from skills_sdk.validation import skill_package as skill_package_module

REVISION = "1" * 40


def _write_skill(root: Path, *, name: str | None = None, extra_frontmatter: str = "", body: str = "Do work.\n") -> Path:
    root.mkdir(parents=True)
    package_name = name or root.name
    (root / "SKILL.md").write_text(_skill_source(package_name, extra_frontmatter, body), encoding="utf-8")
    return root


_SKILL_TEMPLATE = """---
name: {name}
description: Deterministic validation fixture.
metadata:
  version: 1.2.3
{extra}
---

# Fixture

{body}
"""


def _skill_source(package_name: str, extra: str, body: str) -> str:
    return _SKILL_TEMPLATE.format(name=package_name, extra=extra.rstrip(), body=body.rstrip())


def _clock() -> datetime:
    return datetime(2026, 8, 26, 12, 0, tzinfo=UTC)


def test_validation_builds_portable_identity_and_deterministic_manifest(tmp_path: Path) -> None:
    root = _skill_with_reference(tmp_path)
    validation = validate_skill_package(root, source_revision=REVISION)
    first = build_skill_package(root, source_revision=REVISION, clock=_clock)
    second = build_skill_package(root, source_revision=REVISION, clock=_clock)

    _assert_fixture_identity(validation)
    assert first.status == "built"
    assert first.package_digest == second.package_digest
    assert first.candidate == second.candidate
    assert first.manifest == second.manifest
    SchemaRegistry().validate("skill-package-validation.v1", validation.model_dump(mode="json"))
    SchemaRegistry().validate("package-receipt.v2", first.model_dump(mode="json"))


def test_same_candidate_can_share_receipt_id_across_policy_outcomes(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    policy = SkillValidationPolicy(required_files=("absent.md",))
    built = build_skill_package(root, source_revision=REVISION, clock=_clock)
    blocked = build_skill_package(root, source_revision=REVISION, policy=policy, clock=_clock)

    assert built.status == "built"
    assert built.manifest is not None and built.package_digest is not None
    assert built.candidate is not None and blocked.candidate == built.candidate
    assert blocked.receipt_id == built.receipt_id
    assert blocked.status == "blocked"
    assert blocked.blocker is not None and blocked.blocker.code == "required_file_missing"
    assert blocked.manifest is None and blocked.package_digest is None


def _skill_with_reference(path: Path) -> Path:
    root = _write_skill(path / "fixture-skill")
    (root / "README.md").write_text("# Fixture\n", encoding="utf-8")
    references = root / "references"
    references.mkdir()
    (references / "guide.md").write_text("# Guide\n", encoding="utf-8")
    return root


def _assert_fixture_identity(validation: SkillPackageValidation) -> None:
    assert validation.status == "pass"
    assert validation.identity is not None
    assert validation.identity.name == "fixture-skill"
    assert validation.identity.version == "1.2.3"
    assert [item.path for item in validation.files] == ["README.md", "SKILL.md", "references/guide.md"]


@pytest.mark.parametrize(
    ("frontmatter", "expected_code"),
    [
        ("name: wrong-name\ndescription: Valid.", "name_mismatch"),
        ("name: fixture-skill", "missing_description"),
        ("name: fixture-skill\ndescription: Valid.\nunknown: value", "unknown_frontmatter"),
    ],
)
def test_frontmatter_failures_are_typed(tmp_path: Path, frontmatter: str, expected_code: str) -> None:
    root = tmp_path / "fixture-skill"
    root.mkdir()
    (root / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n\n# Fixture\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert expected_code in {item.code for item in result.findings}


def _write_limit_skill(tmp_path: Path, *, name: str, description: str) -> Path:
    root = tmp_path / name
    root.mkdir()
    (root / "SKILL.md").write_text(
        f'---\nname: {name}\ndescription: "{description}"\n---\n\n# Fixture\n', encoding="utf-8"
    )
    return root


def test_portable_name_and_description_limits_accept_the_boundary(tmp_path: Path) -> None:
    root = _write_limit_skill(tmp_path, name="a" * 64, description="x" * 1024)

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "pass"
    assert result.findings == ()


def test_name_over_the_portable_limit_is_blocked_and_repair_passes(tmp_path: Path) -> None:
    too_long = _write_limit_skill(tmp_path, name="a" * 65, description="Valid.")
    repaired = _write_limit_skill(tmp_path, name="a" * 64, description="Valid.")

    blocked = validate_skill_package(too_long, source_revision=REVISION)
    passed = validate_skill_package(repaired, source_revision=REVISION)

    assert blocked.status == "blocked"
    finding = next(item for item in blocked.findings if item.code == "name_too_long")
    assert "65 characters" in finding.message and "limit is 64" in finding.message
    assert "a" * 65 not in finding.message
    assert passed.status == "pass"


def test_description_over_the_portable_limit_is_blocked_and_repair_passes(tmp_path: Path) -> None:
    too_long = _write_limit_skill(tmp_path, name="fixture-skill", description="x" * 1025)

    blocked = validate_skill_package(too_long, source_revision=REVISION)
    (too_long / "SKILL.md").write_text(
        f'---\nname: fixture-skill\ndescription: "{"x" * 1024}"\n---\n\n# Fixture\n', encoding="utf-8"
    )
    passed = validate_skill_package(too_long, source_revision=REVISION)

    assert blocked.status == "blocked"
    finding = next(item for item in blocked.findings if item.code == "description_too_long")
    assert "1025 characters" in finding.message and "limit is 1024" in finding.message
    assert passed.status == "pass"


def test_limits_count_characters_not_bytes(tmp_path: Path) -> None:
    multibyte = _write_limit_skill(tmp_path, name="fixture-skill", description="é" * 1024)

    assert validate_skill_package(multibyte, source_revision=REVISION).status == "pass"


def test_description_limit_counts_the_parsed_value_including_trailing_whitespace(tmp_path: Path) -> None:
    root = tmp_path / "fixture-skill"
    root.mkdir()
    block = "x" * 1024
    (root / "SKILL.md").write_text(
        f"---\nname: fixture-skill\ndescription: |\n  {block}\nlicense: MIT\n---\n\n# Fixture\n", encoding="utf-8"
    )

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    assert "description_too_long" in {item.code for item in result.findings}


def test_limit_findings_do_not_mask_other_findings(tmp_path: Path) -> None:
    root = _write_limit_skill(tmp_path, name="fixture-skill", description="x" * 1025)
    (root / "SKILL.md").write_text(
        f'---\nname: wrong-name\ndescription: "{"x" * 1025}"\n---\n\n# Fixture\n', encoding="utf-8"
    )

    result = validate_skill_package(root, source_revision=REVISION)

    assert {item.code for item in result.findings} >= {"name_mismatch", "description_too_long"}


def test_undeclared_name_does_not_report_the_directory_length(tmp_path: Path) -> None:
    root = tmp_path / ("a" * 65)
    root.mkdir()
    (root / "SKILL.md").write_text("---\ndescription: Valid.\n---\n\n# Fixture\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    codes = {item.code for item in result.findings}
    assert "missing_name" in codes
    assert "name_too_long" not in codes


def test_unknown_frontmatter_identifiers_are_escaped_and_redacted(tmp_path: Path) -> None:
    extra = "\n".join(f"{json.dumps(identifier)}: ignored" for identifier in _IDENTIFIERS)
    root = _write_skill(tmp_path / "fixture-skill", extra_frontmatter=extra)

    result = validate_skill_package(root, source_revision=REVISION)
    receipt = build_skill_package(root, source_revision=REVISION, clock=_clock)

    finding = next(item for item in result.findings if item.code == "unknown_frontmatter")
    _assert_rendered_identifiers(finding.message)
    assert receipt.blocker is not None and receipt.blocker.message == finding.message


_IDENTIFIERS = (
    "plain-key",
    "line\nkey",
    "\x1b]52;c;payload\x07",
    "left\u202eright",
    "api_key=private-value",
)


def _assert_rendered_identifiers(message: str) -> None:
    forbidden = ("\n", "\x1b", "\x07", "\u202e", "private-value")
    rendered = (r"line\x0akey", r"\x1b]52;c;payload\x07", r"left\u202eright", "<redacted identifier>", "plain-key")
    assert all(token not in message for token in forbidden)
    assert all(json.dumps(token) in message for token in rendered)


def test_unknown_frontmatter_diagnostic_is_bounded(tmp_path: Path) -> None:
    extra = "\n".join(f"unknown-{index:04d}: ignored" for index in range(1000))

    result = validate_skill_package(
        _write_skill(tmp_path / "fixture-skill", extra_frontmatter=extra), source_revision=REVISION
    )

    finding = next(item for item in result.findings if item.code == "unknown_frontmatter")
    assert len(finding.message) <= len("unsupported frontmatter keys: ") + 4096
    assert "identifiers omitted>" in finding.message


def test_unclosed_frontmatter_is_blocked(tmp_path: Path) -> None:
    root = tmp_path / "fixture-skill"
    root.mkdir()
    (root / "SKILL.md").write_text("---\nname: fixture-skill\n", encoding="utf-8")
    result = validate_skill_package(root, source_revision=REVISION)
    assert result.status == "blocked"
    assert {item.code for item in result.findings} == {"invalid_frontmatter"}
    assert result.findings[0].message == "SKILL.md requires closed frontmatter"


@pytest.mark.parametrize("declared_name", [None, ""])
def test_missing_or_empty_name_is_blocked(tmp_path: Path, declared_name: str | None) -> None:
    root = tmp_path / "fixture-skill"
    root.mkdir()
    name_line = "" if declared_name is None else "name:"
    (root / "SKILL.md").write_text(
        f"---\n{name_line}\ndescription: Valid.\n---\n\n# Fixture\n",
        encoding="utf-8",
    )
    result = validate_skill_package(root, source_revision=REVISION)
    assert result.status == "blocked"
    assert "missing_name" in {item.code for item in result.findings}


def test_top_level_and_nested_versions_are_both_supported(tmp_path: Path) -> None:
    top_level = tmp_path / "top-level"
    nested = tmp_path / "nested"
    for root, version_block in ((top_level, "version: 2.0.0"), (nested, "metadata:\n  version: 3.0.0")):
        root.mkdir()
        (root / "SKILL.md").write_text(
            f"---\nname: {root.name}\ndescription: Valid.\n{version_block}\n---\n\n# Fixture\n",
            encoding="utf-8",
        )
    top_result = validate_skill_package(top_level, source_revision=REVISION)
    nested_result = validate_skill_package(nested, source_revision=REVISION)
    assert top_result.identity is not None and top_result.identity.version == "2.0.0"
    assert nested_result.identity is not None and nested_result.identity.version == "3.0.0"


def test_invalid_package_directory_returns_typed_blocker(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "Bad Name", name="bad-name")
    result = validate_skill_package(root, source_revision=REVISION)
    assert result.status == "blocked"
    assert "invalid_package_root" in {item.code for item in result.findings}
    assert result.candidate is not None
    assert result.candidate.package_id.startswith("invalid-package-")


def test_distinct_invalid_roots_cannot_alias_candidate_identity(tmp_path: Path) -> None:
    first_root = _write_skill(tmp_path / "Bad Name", name="valid-name")
    second_root = _write_skill(tmp_path / "Another Bad Name", name="valid-name")

    first = validate_skill_package(first_root, source_revision=REVISION)
    second = validate_skill_package(second_root, source_revision=REVISION)

    assert first.candidate is not None
    assert second.candidate is not None
    assert first.candidate.package_id != second.candidate.package_id


def test_surrogate_root_name_has_deterministic_fallback_identity() -> None:
    candidate = skill_package_module._candidate(Path("/" + "tmp/bad-\udcff"), REVISION, [])

    assert candidate.package_id.startswith("invalid-package-")


def test_injected_authoring_budgets_block_without_becoming_core_defaults(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill", body="line one\nline two\nline three")
    _write_nested_reference(root)
    portable = validate_skill_package(root, source_revision=REVISION)
    policy = SkillValidationPolicy(max_entrypoint_lines=5, max_reference_depth=1)
    governed = validate_skill_package(root, source_revision=REVISION, policy=policy)

    assert portable.status == "pass"
    assert governed.status == "blocked"
    assert {item.code for item in governed.findings} == {
        "entrypoint_line_budget_exceeded",
        "reference_depth_exceeded",
    }


def _write_nested_reference(root: Path) -> None:
    nested = root / "references" / "nested"
    nested.mkdir(parents=True)
    (nested / "guide.md").write_text("# Nested\n", encoding="utf-8")


def test_build_returns_typed_blocked_receipt_without_mutation(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill", name="different-skill")
    before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    receipt = build_skill_package(root, source_revision=REVISION, clock=_clock)

    after = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
    assert receipt.status == "blocked"
    assert receipt.blocker is not None
    assert receipt.blocker.code == "name_mismatch"
    assert receipt.package_digest is None
    assert receipt.mutation_performed is False
    assert after == before


def test_missing_source_is_blocked_without_touching_filesystem(tmp_path: Path) -> None:
    root = tmp_path / "missing-skill"
    result = validate_skill_package(root, source_revision=REVISION)
    assert result.status == "blocked"
    assert result.findings[0].code == "invalid_package_root"
    assert not root.exists()


@pytest.mark.parametrize("reference", ["/" + "tmp/x", "../x", "a//b", "a/./b"])
def test_finding_evidence_refs_require_portable_paths(reference: str) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SkillPackageFinding(
            code="invalid_path",
            severity=ValidationSeverity.BLOCKER,
            message="invalid",
            evidence_refs=(reference,),
        )


@pytest.mark.parametrize(
    "frontmatter",
    [
        "name: fixture-skill\nname: duplicate\ndescription: Valid.",
        "- name\n- description",
        "name: 'unterminated\ndescription: Valid.",
    ],
)
def test_malformed_yaml_is_a_typed_blocker(tmp_path: Path, frontmatter: str) -> None:
    root = tmp_path / "fixture-skill"
    root.mkdir()
    (root / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n\n# Fixture\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    assert result.status == "blocked"
    finding = next(item for item in result.findings if item.code == "invalid_frontmatter")
    assert finding.message == "SKILL.md frontmatter must be valid YAML"


def test_candidate_digest_binds_all_safe_package_files(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    _write_auxiliary_resources(root)
    first = validate_skill_package(root, source_revision=REVISION)
    (root / "extra.txt").write_text("second\n", encoding="utf-8")
    second = validate_skill_package(root, source_revision=REVISION)

    assert first.status == "pass"
    assert {item.path for item in first.files} == {"SKILL.md", "LICENSE", "agents/openai.yaml", "extra.txt"}
    assert first.candidate is not None
    assert second.candidate is not None
    assert first.candidate.content_sha256 != second.candidate.content_sha256


def _write_auxiliary_resources(root: Path) -> None:
    (root / "LICENSE").write_text("Apache-2.0\n", encoding="utf-8")
    agents = root / "agents"
    agents.mkdir()
    (agents / "openai.yaml").write_text("interface: minimal\n", encoding="utf-8")
    (root / "extra.txt").write_text("first\n", encoding="utf-8")


def test_unrecognised_package_files_use_a_v1_compatible_role(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    (root / "LICENSE").write_text("Apache-2.0\n", encoding="utf-8")

    result = validate_skill_package(root, source_revision=REVISION)

    license_file = next(item for item in result.files if item.path == "LICENSE")
    assert license_file.role == "asset"


@pytest.mark.parametrize(
    "updates",
    [
        {"identity": None},
        {"status": "blocked"},
        {"candidate": None},
    ],
)
def test_generated_schema_enforces_raw_status_invariants(tmp_path: Path, updates: dict[str, object]) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    valid = validate_skill_package(root, source_revision=REVISION).model_dump(mode="json")
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-validation.v1", {**valid, **updates})


def test_validation_schema_checks_identity_binding(tmp_path: Path) -> None:
    root = _write_skill(tmp_path / "fixture-skill")
    payload = validate_skill_package(root, source_revision=REVISION).model_dump(mode="json")
    payload["identity"].update(package_id="different-skill", name="different-skill")
    with pytest.raises(ContractError):
        SchemaRegistry().validate("skill-package-validation.v1", payload)


def test_generated_schema_documents_semantic_validation_entrypoint() -> None:
    schema = SchemaRegistry().load("skill-package-validation.v1")
    assert schema["x-skills-sdk-semantic-validator"]["entrypoint"].endswith("SchemaRegistry.validate")


@pytest.mark.parametrize(
    "frontmatter",
    [
        "license: [MIT]",
        "compatibility: {tool: x}",
        "allowed-tools: [Read]",
        "metadata: {owner: 5}",
        "metadata: {tags: [a]}",
        "metadata: [owner]",
    ],
)
def test_validation_blocks_invalid_portable_frontmatter_types(tmp_path: Path, frontmatter: str) -> None:
    root = tmp_path / "fixture-skill"
    root.mkdir()
    (root / "SKILL.md").write_text(
        f"---\nname: fixture-skill\ndescription: Valid fixture.\n{frontmatter}\n---\n\n# Fixture\n",
        encoding="utf-8",
    )

    validation = validate_skill_package(root, source_revision=REVISION)

    assert validation.status == "blocked"
    assert [finding.code for finding in validation.findings] == ["invalid_frontmatter_value"]


def test_validation_accepts_valid_portable_frontmatter_types(tmp_path: Path) -> None:
    root = _write_skill(
        tmp_path / "fixture-skill",
        extra_frontmatter='  owner: "5"\nlicense: MIT\ncompatibility: Needs git\nallowed-tools: Read Bash',
    )

    validation = validate_skill_package(root, source_revision=REVISION)

    assert validation.status == "pass"
    assert validation.findings == ()
