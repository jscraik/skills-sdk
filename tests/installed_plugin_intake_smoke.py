"""Prove portable plugin intake from an isolated installed wheel."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from installed_observed_calibration_smoke import _fixture_list, _fixture_mapping
from installed_plugin_normalization_smoke import verify_standalone_normalization

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import PluginPackageValidation, PluginValidationPolicy
from skills_sdk.validation import validate_plugin_package, verify_plugin_package_validation

REVISION = "1" * 40
SCHEMA = "plugin-package-validation.v1"
STRICT_POLICY = PluginValidationPolicy(require_version=True, require_description=True)
STRICT_FLAGS = ("--require-version", "--require-description")
SKILL = b"---\nname: fixture-skill\ndescription: Inspect synthetic examples.\n---\n"


def _validation_command(root: Path, evidence: Path | None, policy_flags: tuple[str, ...]) -> list[str]:
    """Build the installed CLI command for complete-source validation or evidence verification."""
    return [
        sys.executable,
        "-m",
        "skills_sdk.cli.main",
        "validate-plugin",
        str(root),
        "--source-revision",
        REVISION,
        "--json",
        "--robot",
        *(["--verify-evidence", str(evidence)] if evidence is not None else []),
        *policy_flags,
    ]


def _cli(
    root: Path, expected: str, evidence: Path | None = None, policy_flags: tuple[str, ...] = ()
) -> dict[str, object]:
    """Assert installed CLI status, exit code and absence of authority."""
    command = _validation_command(root, evidence, policy_flags)
    completed = subprocess.run(command, cwd=root.parent, capture_output=True, text=True, check=False)
    assert completed.returncode == (0 if expected == "pass" else 2), completed.stderr + completed.stdout
    value = json.loads(completed.stdout)
    assert value["status"] == expected
    assert not value["execution_authorized"] and not value["release_ready"] and not value["mutation_performed"]
    return value


def _assert_schema_rejects(payload: dict[str, object], message: str) -> None:
    """Check rejection by the packaged validation schema."""
    try:
        SchemaRegistry().validate(SCHEMA, payload)
    except ContractError:
        return
    raise AssertionError(message)


def _verify(root: Path, payload: dict[str, object]) -> None:
    """Check installed evidence verification, role and digest forgery rejection, and recovery."""
    evidence = root.parent / "validation.json"
    good = json.dumps(payload)
    assert "SYNTHETIC-PRIVATE-SETTING" not in good
    assert verify_plugin_package_validation(root, payload, source_revision=REVISION).status == "pass"
    _write_and_verify(evidence, good, root, "pass")
    forged_role = json.loads(good)
    forged_role["skills"][0]["validation"]["files"][0]["role"] = "asset"
    _assert_schema_rejects(forged_role, "installed schema path accepted a forged SKILL.md role")
    forged = json.loads(good)
    forged["manifest"]["openai_settings_sha256"] = "0" * 64
    assert verify_plugin_package_validation(root, forged, source_revision=REVISION).status == "blocked"
    _write_and_verify(evidence, json.dumps(forged), root, "blocked")
    _write_and_verify(evidence, good, root, "pass")


def _write_and_verify(evidence: Path, payload: str, root: Path, status: str) -> None:
    """Write the supplied evidence and check the corresponding installed CLI decision."""
    evidence.write_text(payload, encoding="utf-8")
    _cli(root, status, evidence)


def _verify_policy(root: Path) -> None:
    """Preserve strict validation policy across evidence rejection and recovery."""
    manifest = root / "plugin.json"
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    metadata.update(version="1.0.0", description="Synthetic fixture.")
    manifest.write_text(json.dumps(metadata), encoding="utf-8")
    original = manifest.read_bytes()
    good = validate_plugin_package(root, source_revision=REVISION, policy=STRICT_POLICY)
    assert good.status == "pass"
    forged = good.model_dump(mode="json")
    forged["manifest"]["openai_settings_sha256"] = "0" * 64
    _verify_policy_api(root, good, forged)
    _verify_policy_cli(root, good.model_dump_json(), forged)
    assert manifest.read_bytes() == original


def _verify_policy_api(root: Path, good: PluginPackageValidation, forged: dict[str, object]) -> None:
    """Check strict evidence rejection and recovery through the installed API."""
    for supplied in ({}, forged):
        rejected = verify_plugin_package_validation(root, supplied, source_revision=REVISION, policy=STRICT_POLICY)
        assert rejected.status == "blocked" and rejected.policy == STRICT_POLICY
        SchemaRegistry().validate(SCHEMA, rejected.model_dump(mode="json"))
        assert verify_plugin_package_validation(root, good, source_revision=REVISION, policy=STRICT_POLICY) == good


def _verify_policy_cli(root: Path, good: str, forged: dict[str, object]) -> None:
    """Check strict policy is returned for malformed and accepted CLI evidence."""
    evidence = root.parent / "strict-validation.json"
    expected_policy = STRICT_POLICY.model_dump(mode="json")
    for invalid in ("{", "{}", json.dumps(forged)):
        evidence.write_text(invalid, encoding="utf-8")
        assert _cli(root, "blocked", evidence, STRICT_FLAGS)["policy"] == expected_policy
        evidence.write_text(good, encoding="utf-8")
        assert _cli(root, "pass", evidence, STRICT_FLAGS)["policy"] == expected_policy


def _verify_blocked_child(root: Path) -> None:
    """Reject forged blocked-child IDs through installed contracts and recover."""
    entrypoint = root / "skills" / "fixture-skill" / "SKILL.md"
    original = entrypoint.read_bytes()
    invalid = "---\nname: [\n---\n"
    entrypoint.write_text(invalid, encoding="utf-8")
    _check_blocked_child_evidence(root)
    assert entrypoint.read_text(encoding="utf-8") == invalid
    entrypoint.write_bytes(original)
    recovered = validate_plugin_package(root, source_revision=REVISION)
    assert recovered.status == "pass"
    assert verify_plugin_package_validation(root, recovered, source_revision=REVISION) == recovered


def _check_blocked_child_evidence(root: Path) -> None:
    """Accept genuine blocked-child evidence and reject a forged child identity."""
    blocked = validate_plugin_package(root, source_revision=REVISION)
    assert blocked.status == "blocked" and blocked.skills[0].validation.identity is None
    assert PluginPackageValidation.model_validate(blocked) == blocked
    SchemaRegistry().validate(SCHEMA, blocked.model_dump(mode="json"))
    forged = blocked.model_dump(mode="json")
    forged["skills"][0]["validation"]["candidate"]["package_id"] = "other-skill"
    _assert_schema_rejects(forged, "installed schema accepted a forged blocked-child candidate ID")
    rejected = verify_plugin_package_validation(root, forged, source_revision=REVISION)
    assert rejected.status == "blocked" and rejected.findings[0].code == "plugin_evidence_invalid"


def _reject_envelope(root: Path, payload: dict[str, object]) -> None:
    """Reject malformed retained evidence through installed schema, service and CLI."""
    _assert_schema_rejects(payload, "installed schema accepted invalid plugin evidence")
    rejected = verify_plugin_package_validation(root, payload, source_revision=REVISION)
    assert rejected.status == "blocked" and rejected.findings[0].code == "plugin_evidence_invalid"
    evidence = root.parent / "invalid-envelope.json"
    evidence.write_text(json.dumps(payload), encoding="utf-8")
    assert (
        _fixture_mapping(_fixture_list(_fixture_mapping(_cli(root, "blocked", evidence))["findings"])[0])["code"]
        == "plugin_evidence_invalid"
    )


def _verify_canonical_sizes(root: Path) -> None:
    """Reject coerced child sizes and recover through the installed public entrypoints."""
    asset = root / "skills" / "fixture-skill" / "one-byte.txt"
    asset.write_bytes(b"x")
    good = validate_plugin_package(root, source_revision=REVISION)
    assert good.status == "pass"
    for size in ("1", True):
        payload = good.model_dump(mode="json")
        for item in payload["skills"][0]["validation"]["files"]:
            if item["path"] == asset.name:
                item["size_bytes"] = size
        _reject_envelope(root, payload)
    assert verify_plugin_package_validation(root, good, source_revision=REVISION) == good
    _check_evidence_file_kind(root, good.model_dump_json())
    assert asset.read_bytes() == b"x"


def _check_evidence_file_kind(root: Path, good: str) -> None:
    """Reject a FIFO evidence path and recover with a regular file."""
    evidence = root.parent / "canonical-evidence.json"
    _write_and_verify(evidence, good, root, "pass")
    evidence.unlink()
    os.mkfifo(evidence)
    _cli(root, "blocked", evidence)
    evidence.unlink()
    _write_and_verify(evidence, good, root, "pass")


def _verify_component_kind(root: Path) -> None:
    """Retain a root skills-file blocker and recover without disturbing child fixtures."""
    candidate = root.parent / "wrong-kind-plugin"
    candidate.mkdir()
    (candidate / "plugin.json").write_bytes((root / "plugin.json").read_bytes())
    component = candidate / "skills"
    component.write_bytes(b"ordinary file, invalid component")
    _check_blocked_component_kind(candidate)
    component.unlink()
    component.mkdir()
    recovered = validate_plugin_package(candidate, source_revision=REVISION)
    assert recovered.status == "pass"
    _write_and_verify(root.parent / "corrected-kind.json", recovered.model_dump_json(), candidate, "pass")


def _check_blocked_component_kind(candidate: Path) -> None:
    """Verify the genuine blocker and reject tampering with its status."""
    blocked = validate_plugin_package(candidate, source_revision=REVISION)
    assert blocked.status == "blocked" and blocked.candidate is not None
    SchemaRegistry().validate(SCHEMA, blocked.model_dump(mode="json"))
    _cli(candidate, "blocked")
    forged = blocked.model_dump(mode="json")
    forged.update(status="pass", findings=[])
    _reject_envelope(candidate, forged)


def _verify_retained_settings_and_mcp(root: Path) -> None:
    """Require retained settings selection and the explicit unassessed MCP warning."""
    overlay = root / ".codex-plugin" / "plugin.json"
    overlay.parent.mkdir()
    overlay.write_text("invalid but superseded by inline settings", encoding="utf-8")
    (root / "mcp.json").write_bytes(b"unparsed synthetic MCP data")
    good = validate_plugin_package(root, source_revision=REVISION)
    assert good.manifest is not None
    assert good.status == "pass" and good.manifest.openai_settings_source == "inline"
    _reject_forged_settings_and_findings(root, good)
    assert verify_plugin_package_validation(root, good, source_revision=REVISION) == good
    _write_and_verify(root.parent / "retained-settings.json", good.model_dump_json(), root, "pass")


def _reject_forged_settings_and_findings(root: Path, good: PluginPackageValidation) -> None:
    """Reject evidence with forged metadata, missing findings, or padded finding codes."""
    forged = good.model_dump(mode="json")
    forged["manifest"].update(openai_settings_source="none", openai_settings_sha256=None)
    _reject_envelope(root, forged)
    forged = good.model_dump(mode="json")
    forged["findings"] = [item for item in forged["findings"] if item["code"] != "plugin_mcp_not_assessed"]
    _reject_envelope(root, forged)
    forged = good.model_dump(mode="json")
    for finding in forged["findings"]:
        finding["code"] = " " + finding["code"] + "\t"
    _reject_envelope(root, forged)


def _verify_required_metadata_findings(root: Path) -> None:
    """Reject erased policy reasons and recover with the genuine manifest."""
    manifest = root / "plugin.json"
    original = manifest.read_bytes()
    metadata = json.loads(original)
    metadata.pop("version", None)
    metadata.pop("description", None)
    manifest.write_text(json.dumps(metadata), encoding="utf-8")
    _reject_erased_policy_findings(root)
    manifest.write_bytes(original)
    recovered = validate_plugin_package(root, source_revision=REVISION, policy=STRICT_POLICY)
    assert recovered.status == "pass"
    evidence = root.parent / "recovered-policy.json"
    evidence.write_text(recovered.model_dump_json(), encoding="utf-8")
    _cli(root, "pass", evidence, STRICT_FLAGS)


def _reject_erased_policy_findings(root: Path) -> None:
    """Verify the missing metadata blocker and reject omitted required findings."""
    blocked = validate_plugin_package(root, source_revision=REVISION, policy=STRICT_POLICY)
    assert blocked.status == "blocked" and blocked.candidate is not None
    SchemaRegistry().validate(SCHEMA, blocked.model_dump(mode="json"))
    for field in ("version", "description"):
        forged = blocked.model_dump(mode="json")
        forged["findings"] = [
            item for item in forged["findings"] if item["code"] != "sdk_plugin_" + field + "_required"
        ]
        _reject_envelope(root, forged)


def _write_plugin_fixture(root: Path) -> Path:
    """Create the synthetic source skill and asset used by all intake checks."""
    child = root / "skills" / "fixture-skill"
    child.mkdir(parents=True)
    (child / "SKILL.md").write_bytes(SKILL)
    (root / "assets").mkdir()
    (root / "assets" / "icon.txt").write_text("Synthetic icon", encoding="utf-8")
    return child


def _verify_manifest_recovery(root: Path, child: Path) -> dict[str, object]:
    """Check API and CLI decisions for the valid, malformed, and restored manifest."""
    metadata = _manifest_metadata()
    manifest = root / "plugin.json"
    for content, expected in ((metadata, "pass"), ("{}", "blocked"), (metadata, "pass")):
        manifest.write_text(content, encoding="utf-8")
        result = validate_plugin_package(root, source_revision=REVISION)
        assert result.status == expected, result.model_dump(mode="json")
        if expected == "pass":
            _check_valid_manifest(result)
        _cli(root, expected)
        assert (child / "SKILL.md").read_bytes() == SKILL
    return result.model_dump(mode="json")


def _manifest_metadata() -> str:
    """Serialize synthetic plugin metadata with a private settings marker."""
    return json.dumps(
        {
            "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
            "name": "fixture-.plugin",
            "extensions": {"com.openai": {"private": "SYNTHETIC-PRIVATE-SETTING"}},
        }
    )


def _check_valid_manifest(result: PluginPackageValidation) -> None:
    """Check accepted source identity, included files, and packaged schema validity."""
    assert result.candidate is not None
    assert result.candidate.package_id == "plugin-" + hashlib.sha256(b"fixture-.plugin").hexdigest()
    assert "assets/icon.txt" in {item.path for item in result.files}
    assert result.skills[0].validation.status == "pass"
    SchemaRegistry().validate(SCHEMA, result.model_dump(mode="json"))


def _exercise_plugin_intake(root: Path) -> None:
    """Run complete-source intake and evidence regressions against one plugin fixture."""
    child = _write_plugin_fixture(root)
    _verify(root, _verify_manifest_recovery(root, child))
    _verify_policy(root)
    _verify_blocked_child(root)
    _verify_special_file(root)
    _verify_canonical_sizes(root)
    _verify_component_kind(root)
    _verify_exact_identities(root)
    _verify_retained_settings_and_mcp(root)
    _verify_required_metadata_findings(root)


def _verify_special_file(root: Path) -> None:
    """Reject a synthetic FIFO and recover without exercising real devices."""
    special = root / "known-pipe"
    os.mkfifo(special)
    result = validate_plugin_package(root, source_revision=REVISION)
    assert result.status == "blocked" and result.findings[0].code == "plugin_input_invalid"
    _cli(root, "blocked")
    special.unlink()
    assert validate_plugin_package(root, source_revision=REVISION).status == "pass"
    _cli(root, "pass")


def _verify_exact_identities(root: Path) -> None:
    """Reject padded root and child identities through installed boundaries and recover."""
    good = validate_plugin_package(root, source_revision=REVISION)
    for child in (False, True):
        for field in ("package_id", "source_revision", "content_sha256"):
            payload = good.model_dump(mode="json")
            candidate = payload["skills"][0]["validation"]["candidate"] if child else payload["candidate"]
            candidate[field] = " " + candidate[field] + "\t"
            _reject_envelope(root, payload)
    assert verify_plugin_package_validation(root, good, source_revision=REVISION) == good
    _write_and_verify(root.parent / "exact-identity.json", good.model_dump_json(), root, "pass")


def main() -> int:
    """Exercise installed API and CLI acceptance, rejection and recovery without siblings."""
    import skills_sdk

    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    with TemporaryDirectory(prefix="sdk-portable-plugin-") as directory:
        root = Path(directory).resolve()
        _exercise_plugin_intake(root / "different-checkout-name")
        verify_standalone_normalization(root)
    print("installed portable plugin API and CLI: accepted/rejected/recovery pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
