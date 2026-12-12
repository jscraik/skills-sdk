"""Truthful local recovery provenance through maintained quality callers."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
from typing import Any, assert_type

import pytest
from pydantic import ValidationError
from test_saved_release_quality import _assert_schema_valid, _refresh_binding, saved_request

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.intake import intake_skill_package
from skills_sdk.models.intake import (
    SkillPackageIntakeContextV2,
    SkillPackageIntakeContextV3,
    SkillPackageIntakeReceiptV3,
)
from skills_sdk.models.package import ArchiveSourceProvenance, ArchiveSourceSnapshot, SavedReleaseSnapshot
from skills_sdk.models.plugin_quality import PluginQualityRequestV2, PluginQualityRequestV3, PluginQualityResultV3
from tests.installed_observed_calibration_smoke import (
    _fixture_instance,
    _fixture_list,
    _fixture_mapping,
    _fixture_present,
)

_ARCHIVE_FIELDS = {
    "mode": ("root_mode_manifest_sha256", "b" * 64),
    "acquisition": ("acquisition", "authenticated-registry"),
    "invented-release": ("upstream_release", "invented"),
    "padded-version": ("version", " 1.0.0 "),
}
_REMOVED_ARCHIVE_FIELDS = {"missing-digest": "archive_sha256", "missing-binding": "binding_sha256"}


def _archive_snapshot(saved: dict[str, Any]) -> dict[str, Any]:
    excluded = {"locator", "source_id", "release_id", "schema_version", "binding_sha256"}
    snapshot = {key: value for key, value in saved.items() if key not in excluded}
    snapshot.update(
        schema_version="archive-source-snapshot/v1", acquisition="user-supplied-recovery", upstream_release=None
    )
    _refresh_binding(snapshot)
    return snapshot


def _bind_archive_child(request: dict[str, Any], snapshot: dict[str, Any]) -> None:
    request["schema_version"] = "local-check-request/v4"
    intake = request["intake"]
    intake["schema_version"] = "skill-package-intake-context/v3"
    intake["source"]["schema_version"] = "archive-source-provenance/v1"
    intake["source"]["snapshot"] = deepcopy(snapshot)


def _assert_archive_quality_result(result: PluginQualityResultV3) -> SkillPackageIntakeReceiptV3:
    assert result.schema_version == "plugin-quality/v3"
    assert result.children[0].schema_version == "local-check/v4"
    intake = result.children[0].stages[0].receipt
    assert intake.schema_version == "skill-package-intake/v3"
    assert intake.source is not None and intake.source.source_kind == "archive"
    provenance = _fixture_instance(intake.source.provenance, ArchiveSourceProvenance)
    snapshot = _fixture_instance(assert_type(provenance.snapshot, ArchiveSourceSnapshot), ArchiveSourceSnapshot)
    assert snapshot.upstream_release is None
    assert intake.normalized_package is not None
    assert intake.normalized_package.schema_version == "normalized-package/v3"
    assert result.release_ready is result.execution_authorized is result.evaluation_executed is False
    assert result.mutation_performed is False
    assert PluginQualityResultV3.model_validate(result.model_dump(mode="json")) == result
    return intake


def _change_archive_child(source: dict[str, Any], defect: str) -> None:
    if defect == "archive":
        source["snapshot"]["archive_sha256"] = "b" * 64
        _refresh_binding(source["snapshot"])
    elif defect == "root":
        source["snapshot"]["root_candidate"]["content_sha256"] = "b" * 64
    elif defect == "child":
        source["candidate"]["content_sha256"] = "b" * 64
    else:
        source["path"] = "skills/other"


def _change_archive_snapshot(snapshot: dict[str, Any], source: dict[str, Any], defect: str) -> None:
    if defect == "version":
        snapshot["version"] = "2.0.0"
        _refresh_binding(snapshot)
        source["snapshot"] = deepcopy(snapshot)
    elif defect in _REMOVED_ARCHIVE_FIELDS:
        del snapshot[_REMOVED_ARCHIVE_FIELDS[defect]]
    else:
        field, value = _ARCHIVE_FIELDS[defect]
        snapshot[field] = value


def _assert_stale_archive_intake(result: SkillPackageIntakeReceiptV3) -> None:
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "saved_source_candidate_mismatch"
    assert result.schema_version == "skill-package-intake/v3"
    (finding,) = result.validation.findings
    assert result.blocker is not None
    assert finding.code == result.blocker.code
    assert result.blocker is not None
    assert finding.message == result.blocker.message
    assert "archive" in finding.message.lower() and "saved-release" not in finding.message.lower()
    assert result.decision is not None
    assert "saved_source_candidate_mismatch" in result.decision.blocker_codes
    assert result.source is None and result.normalized_package is None
    SchemaRegistry().validate("skill-package-intake.v3", result.model_dump(mode="json"))


def _assert_restored_archive_intake(result: SkillPackageIntakeReceiptV3, context: SkillPackageIntakeContextV3) -> None:
    assert result.status == "normalized"
    assert result.candidate == context.source.candidate
    assert result.blocker is None and result.validation.status == "pass"
    assert not any("provenance" in item.message.lower() for item in result.validation.findings)


def archive_request(root: Path) -> tuple[Path, dict, dict, dict]:
    """Use synthetic admissions only for plumbing tests, never the actual release."""
    plugin, request, assessments, presentation = saved_request(root)
    snapshot = _archive_snapshot(_fixture_mapping(request["source_snapshot"]))
    request.update(schema_version="plugin-quality-request/v3", source_snapshot=snapshot)
    for child in map(_fixture_mapping, _fixture_list(request["children"])):
        _bind_archive_child(_fixture_mapping(child["request"]), snapshot)
    return plugin, request, assessments, presentation


def test_archive_handoff_runs_existing_quality_and_preserves_unknown_origin(tmp_path: Path) -> None:
    """All synthetic quality neighbours can pass without invented remote IDs."""
    plugin, request, assessments, presentation = archive_request(tmp_path)
    selected = PluginQualityRequestV3.model_validate(request)
    result = asyncio.run(
        check_plugin_quality(plugin, selected, assessments=assessments, presentation_request=presentation)
    )

    assert result.status == "local_checks_passed", result.model_dump_json()
    intake = _assert_archive_quality_result(_fixture_instance(result, PluginQualityResultV3))
    _assert_schema_valid("plugin-quality.v3", result.model_dump(mode="json"))
    _assert_schema_valid("plugin-quality-request.v3", selected.model_dump(mode="json"))
    _assert_schema_valid("skill-package-intake.v3", intake.model_dump(mode="json"))


@pytest.mark.parametrize("check", ["provenance", "rights", "owner_unchanged", "identity"])
def test_archive_owner_assertions_do_not_promote_missing_checks(tmp_path: Path, check: str) -> None:
    """The actual caller stops at intake before any later quality callbacks."""
    plugin, request, _, _ = archive_request(tmp_path)
    request["children"][0]["request"]["intake"]["checks"][check] = False
    result = asyncio.run(check_plugin_quality(plugin, request))
    assert result.status == "blocked"
    child = result.children[0]
    assert child.blocked_stage == "intake" and len(child.stages) == 1
    intake = _fixture_instance(child.stages[0].receipt, SkillPackageIntakeReceiptV3)
    assert _fixture_present(intake.decision).checks.model_dump()[check] is False
    assert result.presentation is None and result.final_capture is None
    assert result.execution_authorized is result.release_ready is False


@pytest.mark.parametrize(
    "defect",
    [
        "archive",
        "root",
        "mode",
        "version",
        "child",
        "path",
        "acquisition",
        "invented-release",
        "missing-digest",
        "missing-binding",
        "padded-version",
    ],
)
def test_archive_substitution_or_malformed_binding_stops_before_children(tmp_path: Path, defect: str) -> None:
    """Plausible wrong bindings and unsupported origin claims fail closed."""
    plugin, request, _, _ = archive_request(tmp_path)
    snapshot = request["source_snapshot"]
    source = request["children"][0]["request"]["intake"]["source"]
    if defect in {"archive", "root", "child", "path"}:
        _change_archive_child(source, defect)
    else:
        _change_archive_snapshot(snapshot, source, defect)

    result = asyncio.run(check_plugin_quality(plugin, request))
    assert result.status == "blocked"
    assert result.children == ()
    assert _fixture_present(result.blocker).code in {"plugin_quality_request_invalid", "plugin_quality_root_mismatch"}
    assert result.execution_authorized is result.release_ready is False


def test_archive_source_recapture_rejects_drift_and_restoration_recovers(tmp_path: Path) -> None:
    """Receipt-bound source bytes cannot be changed without reopening identity."""
    plugin, request, _, _ = archive_request(tmp_path)
    child = request["children"][0]
    context = SkillPackageIntakeContextV3.model_validate(child["request"]["intake"])
    target = plugin / child["path"] / "SKILL.md"
    original = target.read_bytes()
    target.write_bytes(original + b"\nchanged\n")
    stale = intake_skill_package(target.parent, context)
    _assert_stale_archive_intake(_fixture_instance(stale, SkillPackageIntakeReceiptV3))

    target.write_bytes(original)
    restored = intake_skill_package(target.parent, context)
    _assert_restored_archive_intake(_fixture_instance(restored, SkillPackageIntakeReceiptV3), context)


def test_archive_provenance_rejects_sibling_path_at_every_semantic_boundary(tmp_path: Path) -> None:
    """A sibling path cannot identify a different freshly captured recovery child."""
    plugin, request, _, _ = archive_request(tmp_path)
    child = request["children"][0]
    context = SkillPackageIntakeContextV3.model_validate(child["request"]["intake"])
    assert context.source.path == f"skills/{context.source.candidate.package_id}"
    mismatched = {**context.source.model_dump(mode="json"), "path": "skills/other"}
    with pytest.raises(ValidationError, match="path and revision"):
        ArchiveSourceProvenance.model_validate(mismatched)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("archive-source-provenance.v1", mismatched)
    forged_source = context.source.model_copy(update={"path": "skills/other"})
    forged_context = context.model_copy(update={"source": forged_source})
    with pytest.raises(ValidationError, match="path and revision"):
        intake_skill_package(plugin / child["path"], forged_context)


def test_old_source_contracts_reject_archive_shapes(tmp_path: Path) -> None:
    """New explicit families cannot silently broaden old saved-release shapes."""
    _, request, _, _ = archive_request(tmp_path)
    for model, payload in (
        (SavedReleaseSnapshot, request["source_snapshot"]),
        (PluginQualityRequestV2, request),
        (SkillPackageIntakeContextV2, request["children"][0]["request"]["intake"]),
    ):
        with pytest.raises(ValidationError):
            model.model_validate(payload)
    snapshot = ArchiveSourceSnapshot.model_validate(request["source_snapshot"])
    assert "locator" not in snapshot.model_dump() and "release_id" not in snapshot.model_dump()
