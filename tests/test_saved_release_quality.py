"""Saved-source representation through maintained intake and whole-plugin quality."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_plugin_quality import _plugin

from skills_sdk.cli.main import main
from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.intake import intake_skill_package
from skills_sdk.models.intake import (
    SkillPackageIntakeContext,
    SkillPackageIntakeContextV2,
    SkillPackageIntakeReceiptV2,
)
from skills_sdk.models.package import NormalizedPackageV2, SavedReleaseProvenance
from skills_sdk.models.plugin_quality import PluginQualityRequest, PluginQualityRequestV2, PluginQualityResultV2

_SNAPSHOT_DEFECTS = {
    "release": ("release_id", "release-two"),
    "archive": ("archive_sha256", "b" * 64),
    "mode": ("root_mode_manifest_sha256", "b" * 64),
    "credentials": ("locator", "https://user:fake@example.invalid/plugin"),
    "padding": ("release_id", " release-one "),
}


def _saved_snapshot(request: dict[str, Any]) -> dict[str, Any]:
    snapshot = {
        "schema_version": "saved-release-snapshot/v1",
        "locator": "https://example.invalid/plugins/example",
        "source_id": "example",
        "release_id": "release-one",
        "version": "1.0.0",
        "archive_sha256": "a" * 64,
        "root_candidate": request["candidate"],
        "root_mode_manifest_sha256": request["mode_manifest_sha256"],
    }
    _refresh_binding(snapshot)
    return snapshot


def _refresh_binding(snapshot: dict[str, Any]) -> None:
    binding = {key: value for key, value in snapshot.items() if key != "binding_sha256"}
    snapshot["binding_sha256"] = canonical_json_sha256(binding)


def _bind_saved_child(child: dict[str, Any], snapshot: dict[str, Any]) -> None:
    request = child["request"]
    old = request["intake"]
    source = {"snapshot": deepcopy(snapshot), "path": child["path"], "candidate": request["candidate"]}
    request.update(schema_version="local-check-request/v3", intent="external-check")
    request["intake"] = {
        "schema_version": "skill-package-intake-context/v2",
        "source": source,
        "owner": old["owner"],
        "checks": old["checks"],
    }


def _assert_saved_quality_result(result: PluginQualityResultV2) -> None:
    assert result.schema_version == "plugin-quality/v2"
    intake = result.children[0].stages[0].receipt
    assert intake.schema_version == "skill-package-intake/v2"
    assert intake.source.provenance.snapshot.release_id == "release-one"
    assert "repository" not in intake.source.provenance.model_dump()
    assert "source_repository" not in intake.context.model_dump()
    assert result.release_ready is result.execution_authorized is result.evaluation_executed is False
    assert PluginQualityResultV2.model_validate(result.model_dump(mode="json")) == result


def _assert_schema_valid(name: str, payload: dict[str, object]) -> None:
    registry = SchemaRegistry()
    registry.validate(name, payload)
    assert Draft202012Validator(registry.load(name)).is_valid(payload)


def _change_saved_source(source: dict[str, Any], defect: str) -> None:
    if defect == "root":
        source["snapshot"]["root_candidate"]["content_sha256"] = "b" * 64
    elif defect == "child":
        source["candidate"] = {**source["candidate"], "content_sha256": "b" * 64}
    elif defect == "path":
        source["path"] = "skills/other"
    else:
        field, value = _SNAPSHOT_DEFECTS[defect]
        source["snapshot"][field] = value


def _assert_stale_saved_intake(result: SkillPackageIntakeReceiptV2) -> None:
    assert result.status == "blocked" and result.blocker.code == "saved_source_candidate_mismatch"
    assert result.execution_performed is result.network_used is result.mutation_performed is False
    assert result.schema_version == "skill-package-intake/v2"
    (finding,) = result.validation.findings
    assert finding.message == result.blocker.message
    assert finding.message == "Saved-release provenance does not bind the freshly captured child."
    assert "saved_source_candidate_mismatch" in result.decision.blocker_codes
    SchemaRegistry().validate("skill-package-intake.v2", result.model_dump(mode="json"))


def _admitted_decision(candidate: object) -> dict[str, Any]:
    return {
        "candidate": candidate,
        "decision": "admit",
        "checks": dict.fromkeys(("identity", "provenance", "rights", "owner_unchanged"), True),
        "blocker_codes": [],
    }


def _change_admission_decision(decision: dict[str, Any], defect: str) -> None:
    if defect == "false_check":
        decision["checks"]["rights"] = False
    elif defect == "admit_blocker":
        decision["blocker_codes"] = ["rights_unconfirmed"]
    else:
        decision["decision"] = "block"


def _nested_validator(schema_name: str, definition: str) -> Draft202012Validator:
    schema = SchemaRegistry().load(schema_name)
    return Draft202012Validator({"$defs": schema["$defs"], "$ref": f"#/$defs/{definition}"})


def _normalized_validator(schema_name: str) -> Draft202012Validator:
    if schema_name == "normalized-package.v2":
        return Draft202012Validator(SchemaRegistry().load(schema_name))
    return _nested_validator(schema_name, "NormalizedPackageV2")


def _change_normalized_type(normalized: dict[str, Any], defect: str) -> None:
    if defect == "mismatch":
        normalized["package_type"] = "plugin" if normalized["package_type"] == "skill" else "skill"
    else:
        del normalized["identity"]["package_type"]


def saved_request(root: Path) -> tuple[Path, dict[str, object], dict[str, object], dict[str, object]]:
    """Bind synthetic release provenance without any live provider or repository fiction."""
    plugin, request, assessments, presentation = _plugin(root)
    snapshot = _saved_snapshot(request)
    request.update(schema_version="plugin-quality-request/v2", source_snapshot=snapshot)
    for child in request["children"]:
        _bind_saved_child(child, snapshot)
    return plugin, request, assessments, presentation


def test_saved_release_runs_existing_quality_without_repository_field(tmp_path: Path) -> None:
    """The new family reaches all existing checks while old readers reject it."""
    root, request, assessments, presentation = saved_request(tmp_path)
    PluginQualityRequestV2.model_validate(request)
    result = asyncio.run(
        check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )

    assert result.status == "local_checks_passed", result.model_dump_json()
    _assert_saved_quality_result(result)
    _assert_schema_valid("plugin-quality.v2", result.model_dump(mode="json"))
    with pytest.raises(ValidationError):
        PluginQualityRequest.model_validate(request)


def test_saved_release_does_not_promote_unconfirmed_rights(tmp_path: Path) -> None:
    """A representable source cannot turn supplied unchecked rights into admission."""
    root, request, assessments, presentation = saved_request(tmp_path)
    request["children"][0]["request"]["intake"]["checks"]["rights"] = False
    result = asyncio.run(
        check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )
    assert result.status == "blocked"
    assert result.blocker.code == "plugin_quality_child_blocked"
    child = result.children[0]
    assert child.blocked_stage == "intake" and len(child.stages) == 1
    assert "rights_unconfirmed" in child.stages[0].receipt.decision.blocker_codes


@pytest.mark.parametrize("defect", ["release", "archive", "root", "mode", "child", "path", "credentials", "padding"])
def test_saved_release_rejects_changed_or_mixed_source_before_child_checks(tmp_path: Path, defect: str) -> None:
    """Frozen-source mismatches never become a child quality result."""
    root, request, _, _ = saved_request(tmp_path)
    source = request["children"][0]["request"]["intake"]["source"]
    _change_saved_source(source, defect)
    result = asyncio.run(check_plugin_quality(root, request))

    assert result.status == "blocked" and result.initial_capture is None and not result.children
    assert result.blocker.code == "plugin_quality_request_invalid"


def test_saved_release_stale_source_blocks_at_actual_intake(tmp_path: Path) -> None:
    """Standalone intake recaptures the child rather than accepting only the descriptor."""
    root, request, _, _ = saved_request(tmp_path)
    child = request["children"][0]
    context = SkillPackageIntakeContextV2.model_validate(child["request"]["intake"])
    target = root / child["path"] / "SKILL.md"
    original = target.read_text()
    target.write_text(original + "\nChanged source.\n")
    _assert_stale_saved_intake(intake_skill_package(target.parent, context))

    target.write_text(original)
    restored = intake_skill_package(target.parent, context)
    assert restored.status == "normalized" and restored.blocker is None
    assert restored.candidate == context.source.candidate


def test_saved_provenance_rejects_sibling_path_at_every_semantic_boundary(tmp_path: Path) -> None:
    """A sibling path cannot identify a different freshly captured saved-release child."""
    root, request, _, _ = saved_request(tmp_path)
    child = request["children"][0]
    context = SkillPackageIntakeContextV2.model_validate(child["request"]["intake"])
    assert context.source.path == f"skills/{context.source.candidate.package_id}"
    mismatched = {**context.source.model_dump(mode="json"), "path": "skills/other"}
    with pytest.raises(ValidationError, match="path and revision"):
        SavedReleaseProvenance.model_validate(mismatched)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("saved-release-provenance.v1", mismatched)
    forged_source = context.source.model_copy(update={"path": "skills/other"})
    forged_context = context.model_copy(update={"source": forged_source})
    with pytest.raises(ValidationError, match="path and revision"):
        intake_skill_package(root / child["path"], forged_context)


def test_old_intake_keeps_url_rejection(tmp_path: Path) -> None:
    """No new source interpretation leaks into the frozen v1 boundary."""
    _, request, _, _ = _plugin(tmp_path)
    context = request["children"][0]["request"]["intake"]
    context["source_repository"] = "https://example.invalid/plugins/example"
    with pytest.raises(ValidationError, match="owner/repository"):
        SkillPackageIntakeContext.model_validate(context)


@pytest.mark.parametrize("drift", ["bytes", "mode"])
def test_saved_release_changed_root_never_reaches_child(tmp_path: Path, drift: str) -> None:
    """Fresh whole-plugin capture rejects stale expected source before child work."""
    root, request, _, _ = saved_request(tmp_path)
    image = root / "assets/icon.png"
    if drift == "bytes":
        image.write_bytes(image.read_bytes() + b"changed")
    else:
        image.chmod(0o700)
    result = asyncio.run(check_plugin_quality(root, request))
    assert result.blocker.code == "plugin_quality_root_mismatch" and not result.children
    SchemaRegistry().validate("plugin-quality.v2", result.model_dump(mode="json"))


def test_saved_release_cli_accepts_representation_but_stops_unconfirmed_rights(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exercise version dispatch and typed output at the maintained CLI."""
    import json

    root, request, _, _ = saved_request(tmp_path)
    request["children"][0]["request"]["intake"]["checks"]["rights"] = False
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request))
    assert main(["check-plugin-quality", str(root), "--request", str(path), "--json", "--robot"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == "plugin-quality/v2"
    assert result["blocker"]["code"] == "plugin_quality_child_blocked"
    assert result["children"][0]["blocked_stage"] == "intake"


def test_saved_source_schema_requires_semantic_fingerprint_check(tmp_path: Path) -> None:
    """Shape validation alone cannot authenticate or bind supplied provenance."""
    _, request, _, _ = saved_request(tmp_path)
    snapshot = deepcopy(request["source_snapshot"])
    snapshot["release_id"] = "other-release"
    registry = SchemaRegistry()
    assert Draft202012Validator(registry.load("saved-release-snapshot.v1")).is_valid(snapshot)
    with pytest.raises(ContractError):
        registry.validate("saved-release-snapshot.v1", snapshot)


def test_recomputed_descriptor_is_not_authenticated_release_proof(tmp_path: Path) -> None:
    """A consistent supplied descriptor cannot turn false provenance checks into true."""
    root, request, _, _ = saved_request(tmp_path)
    descriptor = request["source_snapshot"]
    descriptor["release_id"] = "other-consistent-release"
    _refresh_binding(descriptor)
    context = request["children"][0]["request"]["intake"]
    context["source"]["snapshot"] = deepcopy(descriptor)
    context["checks"]["provenance"] = False
    result = asyncio.run(check_plugin_quality(root, request))
    assert result.blocker.code == "plugin_quality_child_blocked"
    assert "provenance_unconfirmed" in result.children[0].stages[0].receipt.decision.blocker_codes


@pytest.mark.parametrize("defect", ["boolean", "cycle"])
def test_saved_context_revalidates_forged_instances(tmp_path: Path, defect: str) -> None:
    """Typed source contexts cannot bypass raw boolean or cycle restrictions."""
    root, request, _, _ = saved_request(tmp_path)
    child = request["children"][0]
    context = SkillPackageIntakeContextV2.model_validate(child["request"]["intake"])
    if defect == "boolean":
        forged = context.model_copy(update={"checks": context.checks.model_copy(update={"rights": "true"})})
    else:
        cycle: dict[str, object] = {}
        cycle["again"] = cycle
        forged = context.model_copy(update={"source": cycle})
    with pytest.raises(ValidationError):
        intake_skill_package(root / child["path"], forged)


def test_saved_request_revalidates_forged_snapshot(tmp_path: Path) -> None:
    """Copied typed envelopes cannot retain a changed descriptor under its old digest."""
    root, request, _, _ = saved_request(tmp_path)
    typed = PluginQualityRequestV2.model_validate(request)
    forged = typed.model_copy(
        update={"source_snapshot": typed.source_snapshot.model_copy(update={"release_id": "other"})}
    )
    result = asyncio.run(check_plugin_quality(root, forged))
    assert result.blocker.code == "plugin_quality_request_invalid" and result.initial_capture is None


def test_saved_receipt_revalidates_forged_child_capture(tmp_path: Path) -> None:
    """A typed receipt cannot substitute another captured candidate after construction."""
    root, request, _, _ = saved_request(tmp_path)
    child = request["children"][0]
    context = SkillPackageIntakeContextV2.model_validate(child["request"]["intake"])
    receipt = intake_skill_package(root / child["path"], context)
    forged = receipt.model_copy(update={"candidate": receipt.candidate.model_copy(update={"content_sha256": "b" * 64})})
    with pytest.raises(ValidationError):
        SkillPackageIntakeReceiptV2.model_validate(forged)


def test_consistent_wrong_version_stops_at_fresh_root(tmp_path: Path) -> None:
    """Even a recomputed descriptor must agree with the actual manifest version."""
    root, request, _, _ = saved_request(tmp_path)
    snapshot = request["source_snapshot"]
    snapshot["version"] = "2.0.0"
    _refresh_binding(snapshot)
    request["children"][0]["request"]["intake"]["source"]["snapshot"] = deepcopy(snapshot)
    result = asyncio.run(check_plugin_quality(root, request))
    assert result.blocker.code == "plugin_quality_root_mismatch"
    assert result.initial_capture is not None and not result.children


@pytest.mark.parametrize("schema_name", ["skill-package-intake.v2", "local-check.v3", "plugin-quality.v2"])
@pytest.mark.parametrize("defect", ["false_check", "admit_blocker", "missing_blocker"])
def test_saved_result_schemas_reject_inconsistent_decisions(tmp_path: Path, schema_name: str, defect: str) -> None:
    """Raw schema consumers retain expressible admission rules in nested results."""
    _, request, _, _ = saved_request(tmp_path)
    decision = _admitted_decision(request["children"][0]["request"]["candidate"])
    validator = _nested_validator(schema_name, "IntakeDecision")
    assert validator.is_valid(decision)
    rejected = deepcopy(decision)
    _change_admission_decision(rejected, defect)

    assert not validator.is_valid(rejected)
    rejected.update(decision="block", blocker_codes=["rights_unconfirmed"])
    assert validator.is_valid(rejected)


@pytest.mark.parametrize(
    "schema_name", ["normalized-package.v2", "skill-package-intake.v2", "local-check.v3", "plugin-quality.v2"]
)
@pytest.mark.parametrize("defect", ["mismatch", "missing_discriminator"])
def test_saved_result_schemas_reject_normalized_type_mismatch(tmp_path: Path, schema_name: str, defect: str) -> None:
    """Package type agreement is structural even when other bindings need models."""
    root, request, _, _ = saved_request(tmp_path)
    child = request["children"][0]
    receipt = intake_skill_package(root / child["path"], child["request"]["intake"])
    normalized = receipt.normalized_package.model_dump(mode="json")
    validator = _normalized_validator(schema_name)
    assert validator.is_valid(normalized)
    _change_normalized_type(normalized, defect)

    with pytest.raises(ValidationError):
        NormalizedPackageV2.model_validate(normalized)
    assert not validator.is_valid(normalized)
