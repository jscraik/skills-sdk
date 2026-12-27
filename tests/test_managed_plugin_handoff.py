"""Prove that the installed report and managed admission share checks, never authority."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import yaml
from test_managed_admission import _Authority, _safety
from test_managed_plugin_report import ARGS, EXPECTED, PROFILE
from test_plugin_presentation import _request as presentation_request
from test_plugin_quality import REVISION, _add_extra_child, _bind_request, _capture, _PluginFixture, _tree_state
from test_quality_workflow import _assessment
from test_skillspector import _docker, _profile
from test_stage_one_intake import _plugin_input, _source_context

from skills_sdk.cli.main import main
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.host import managed_admission, managed_report, skillspector
from skills_sdk.host.managed_admission import Decision, ManagedPolicy, admit_managed_plugin
from skills_sdk.intake.stage_one_contracts import StageOneChild, StageOneRequest
from skills_sdk.models.intake import SkillPackageIntakeContext
from skills_sdk.models.plugin_quality import PluginQualityRequest


def _publisher(root: Path) -> None:
    path = root / "plugin.json"
    manifest = json.loads(path.read_text())
    manifest["author"] = {"name": PROFILE.name, "email": PROFILE.email, "url": PROFILE.url}
    manifest["license"] = "Apache-2.0"
    listing = manifest["extensions"]["com.openai"]["interface"]
    listing.update(developerName=PROFILE.name, websiteURL=PROFILE.url, category=PROFILE.category)
    path.write_text(json.dumps(manifest))


def _managed_child(child: Path, extra_category: str | None) -> None:
    category = extra_category if child.name == "zz-extra" else PROFILE.category
    metadata = {"author": PROFILE.name, "email": PROFILE.email, "url": PROFILE.url, "category": category}
    fields = {"name": child.name, "description": "Review synthetic examples.", "metadata": metadata}
    lines = ["---", yaml.safe_dump(fields).rstrip(), "---", "# Synthetic skill"]
    for path in sorted((child / "references").rglob("*")):
        if path.is_file():
            content = path.read_text().replace("synthetic-skill", child.name)
            path.write_text(content)
            note = f"When checking, read {path.relative_to(child)} in full, about {len(content.split())} words."
            lines.append(note)
    (child / "SKILL.md").write_text("\n".join(lines) + "\n")


def _pin(root: Path, item: dict[str, Any]) -> tuple[StageOneChild, dict[str, object]]:
    path = item["path"]
    payload = item["request"]
    context = _source_context(SkillPackageIntakeContext.model_validate(payload["intake"]), f"plugins/fixture/{path}")
    assessment = _assessment(root / path)
    payload["candidate"] = payload["coverage_plan"]["candidate"] = assessment["candidate"]
    payload["intake"] = context
    child = StageOneChild.model_validate({"path": path, "candidate": payload["candidate"], "intake": context})
    return child, assessment


def _two_skills(tmp_path: Path, extra_category: str | None = PROFILE.category) -> StageOneRequest:
    fixture = _PluginFixture.create(tmp_path)
    _add_extra_child(fixture)
    _publisher(fixture.root)
    for child in fixture.request["children"]:
        _managed_child(fixture.root / child["path"], extra_category)
    _bind_request(fixture.request, _capture(fixture.root))
    records = [_pin(fixture.root, item) for item in fixture.request["children"]]
    pins = tuple(pin for pin, _ in records)
    assessments = {pin.path: evidence for pin, evidence in records}
    quality = PluginQualityRequest.model_validate(fixture.request)
    request = _plugin_input(fixture.root, quality, pins[0], assessments, presentation_request(fixture.root))
    return request.model_copy(update={"children": pins})


def _inspect(request: StageOneRequest, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(request.root), *ARGS, "--json", "--robot"]) == 0
    output = capsys.readouterr()
    assert not output.err
    payload = json.loads(output.out)
    SchemaRegistry().validate("managed-plugin-report.v1", payload)
    assert payload == managed_report.inspect(request.root, REVISION, EXPECTED).payload()
    assert payload["candidate"] == request.candidate.model_dump(mode="json")
    assert payload["mechanical"]["4"] == {"skills/synthetic-skill": [], "skills/zz-extra": []}
    assert payload["staging_ready"] is False and "11" in payload["outstanding"]


def test_inspection_pass_cannot_clear_a_missing_child_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    request = _two_skills(tmp_path)
    before = _tree_state(request.root)
    scanner = Mock(wraps=_docker)
    monkeypatch.setattr(skillspector, "_execute", scanner)
    _inspect(request, capsys)
    scanner.assert_not_called()
    _check_approval(request, scanner)
    assert _tree_state(request.root) == before


def _check_approval(request: StageOneRequest, scanner: Mock) -> None:
    obligation = "reference_accuracy/skills/zz-extra"
    verifier = _Authority(missing={obligation})
    policy = ManagedPolicy(verifier, EXPECTED, _profile())
    safety = _safety(request)
    blocked = asyncio.run(admit_managed_plugin(request, safety, policy))
    assert blocked == Decision("02", "review_required", (obligation,))
    scanner.assert_not_called()
    verifier.missing.clear()
    ready = asyncio.run(admit_managed_plugin(request, safety, policy))
    assert ready == Decision("03", "evaluation_preparation")
    assert scanner.call_count == 2
    assert [scan.child for scan in verifier.reviews[-1].scans] == [pin.path for pin in request.children]


def test_one_checklist_per_admission_keeps_independent_safety_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _two_skills(tmp_path)
    checks = Mock(wraps=managed_report.managed_checklist.check_rows)
    scan = Mock(wraps=_docker)
    assess = Mock(wraps=managed_admission.assess_plugin_pre_execution_safety)
    monkeypatch.setattr(managed_report.managed_checklist, "check_rows", checks)
    monkeypatch.setattr(skillspector, "_execute", scan)
    monkeypatch.setattr(managed_admission, "assess_plugin_pre_execution_safety", assess)
    read = Mock(wraps=EXPECTED.read)
    policy = ManagedPolicy(_Authority(), managed_report.Expectations(PROFILE, read), _profile())
    assert asyncio.run(admit_managed_plugin(request, _safety(request), policy)).ready
    assert (checks.call_count, read.call_count) == (1, 3)
    assert (assess.call_count, scan.call_count) == (2, 2)


class _ChangesLayoutAtApproval(_Authority):
    def __init__(self, change: Callable[[], None]) -> None:
        super().__init__()
        self.change = change

    def verified(self, review: managed_admission.Review, *, timeout_seconds: float) -> frozenset[str]:
        approvals = super().verified(review, timeout_seconds=timeout_seconds)
        if review.scans:
            self.change()
        return approvals


def test_final_review_cannot_leave_stale_layout_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _two_skills(tmp_path)
    safety = _safety(request)
    monkeypatch.setattr(skillspector, "_execute", _docker)
    policy = ManagedPolicy(_ChangesLayoutAtApproval((request.root / "tests").mkdir), EXPECTED, _profile())
    result = asyncio.run(admit_managed_plugin(request, safety, policy))
    assert result == Decision("03", "mechanical_checks_blocked")
    report = managed_report.inspect(request.root, REVISION, EXPECTED).payload()
    assert report["candidate"] == request.candidate.model_dump(mode="json")
    rows = report["mechanical"]
    assert isinstance(rows, dict)
    assert rows["8"] == [{"row": 8, "code": "maintenance_file_in_payload", "path": "tests"}]
    (request.root / "tests").rmdir()
    recovered = ManagedPolicy(_Authority(), EXPECTED, _profile())
    assert asyncio.run(admit_managed_plugin(request, safety, recovered)).ready


@pytest.mark.parametrize("relative", [".", "skills/zz-extra/references"])
def test_final_inventory_checks_directory_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: str
) -> None:
    request = _two_skills(tmp_path)
    folder = request.root / relative
    original = folder.stat().st_mode
    verifier = _ChangesLayoutAtApproval(lambda: folder.chmod(original ^ 0o040))
    policy = ManagedPolicy(verifier, EXPECTED, _profile())
    monkeypatch.setattr(skillspector, "_execute", _docker)
    safety = _safety(request)
    assert asyncio.run(admit_managed_plugin(request, safety, policy)) == Decision("03", "mechanical_checks_blocked")
    folder.chmod(original)
    recovered = ManagedPolicy(_Authority(), EXPECTED, _profile())
    assert asyncio.run(admit_managed_plugin(request, safety, recovered)).ready


def test_final_inventory_rejects_an_identical_replacement_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _two_skills(tmp_path)

    def replace_root() -> None:
        original = request.root.rename(tmp_path / "original")
        shutil.copytree(original, request.root)

    monkeypatch.setattr(skillspector, "_execute", _docker)
    safety = _safety(request)
    policy = ManagedPolicy(_ChangesLayoutAtApproval(replace_root), EXPECTED, _profile())
    assert asyncio.run(admit_managed_plugin(request, safety, policy)) == Decision("03", "mechanical_checks_blocked")
    recovered = ManagedPolicy(_Authority(), EXPECTED, _profile())
    assert asyncio.run(admit_managed_plugin(request, safety, recovered)).ready


def test_layout_must_still_match_after_final_screening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _two_skills(tmp_path)
    monkeypatch.setattr(skillspector, "_execute", _docker)
    assess = Mock(wraps=managed_admission.assess_plugin_pre_execution_safety)

    def screen(*args: Any, **kwargs: Any) -> object:
        result = assess(*args, **kwargs)
        if assess.call_count == 2:
            (request.root / "tests").mkdir()
        return result

    monkeypatch.setattr(managed_admission, "assess_plugin_pre_execution_safety", screen)
    policy = ManagedPolicy(_Authority(), EXPECTED, _profile())
    result = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert result == Decision("03", "mechanical_checks_blocked")


def test_checker_coverage_is_recomputed_at_admission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = _two_skills(tmp_path)
    report = managed_report.inspect(request.root, REVISION, EXPECTED)
    assert report.root.status == "pass"
    verifier = _Authority()
    policy = ManagedPolicy(verifier, EXPECTED, _profile())
    monkeypatch.setattr(managed_report.managed_checklist, "check_rows", lambda _: {2: [], 8: [], 9: [], 10: []})
    assert asyncio.run(admit_managed_plugin(request, None, policy)) == Decision("02", "mechanical_checks_blocked")
    assert not verifier.reviews


@pytest.mark.parametrize("children", [(), ("synthetic-skill",), ("zz-extra", "zz-extra"), ("synthetic-skill", "other")])
def test_incomplete_or_unrelated_scans_stop_before_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, children: tuple[str, ...]
) -> None:
    request = _two_skills(tmp_path)
    scans = tuple(skillspector.Scan(f"skills/{child}", "f" * 64, 0, 0, datetime.now(UTC)) for child in children)
    monkeypatch.setattr(managed_admission, "scan_children", Mock(return_value=scans))
    verifier = _Authority()
    policy = ManagedPolicy(verifier, EXPECTED, _profile())
    result = asyncio.run(admit_managed_plugin(request, _safety(request), policy))
    assert result == Decision("03", "skillspector_incomplete")
    assert len(verifier.reviews) == 1 and verifier.reviews[0].safety is None


_CATEGORIES = (("skills/synthetic-skill", "Developer Tools"), ("skills/zz-extra", "Productivity"))


def _check_categories(
    request: StageOneRequest,
    capsys: pytest.CaptureFixture[str],
    categories: tuple[tuple[str, str], ...],
    exit_code: int,
) -> dict[str, Any]:
    args = ["check-managed-plugin", str(request.root), *ARGS, "--json", "--robot"]
    for path, category in categories:
        args.extend(["--skill-category", path, category])
    assert main(args) == exit_code
    captured = capsys.readouterr()
    assert not captured.err
    payload: dict[str, Any] = json.loads(captured.out)
    SchemaRegistry().validate("managed-plugin-report.v1", payload)
    return payload


def test_independent_skill_categories_are_shared_by_inspection_and_admission(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _two_skills(tmp_path, "Productivity")
    verifier = _Authority()
    scanner = Mock(wraps=_docker)
    monkeypatch.setattr(skillspector, "_execute", scanner)
    wrong = _check_categories(request, capsys, (), 2)
    assert wrong["mechanical"]["4"]["skills/zz-extra"][0]["code"] == "mismatch"
    policy = ManagedPolicy(verifier, EXPECTED, _profile())
    assert asyncio.run(admit_managed_plugin(request, None, policy)) == Decision("02", "mechanical_checks_blocked")
    assert not verifier.reviews
    scanner.assert_not_called()
    _check_mixed_recovery(request, capsys, verifier)


def _check_mixed_recovery(request: StageOneRequest, capsys: pytest.CaptureFixture[str], verifier: _Authority) -> None:
    profile = managed_report.Expectations(PROFILE, skill_categories=_CATEGORIES)
    report = _check_categories(request, capsys, _CATEGORIES, 0)
    assert report == managed_report.inspect(request.root, REVISION, profile).payload()
    assert report["mechanical"]["4"] == {"skills/synthetic-skill": [], "skills/zz-extra": []}
    policy = ManagedPolicy(verifier, profile, _profile())
    assert asyncio.run(admit_managed_plugin(request, _safety(request), policy)).ready


@pytest.mark.parametrize(
    "categories",
    [_CATEGORIES[:1], (*_CATEGORIES, ("skills/foreign", "Other")), (*_CATEGORIES, _CATEGORIES[1]), (("../x", "X"),)],
)
def test_explicit_categories_must_match_every_skill_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], categories: tuple[tuple[str, str], ...]
) -> None:
    report = _check_categories(_two_skills(tmp_path, "Productivity"), capsys, categories, 2)
    assert report["status"] == "blocked" and report["staging_ready"] is False
    if categories == _CATEGORIES[:1]:
        assert report["mechanical"]["4"]["skills/zz-extra"][0]["code"] == "expected_category_required"


@pytest.mark.parametrize("change", ["bytes", "mode"])
def test_prior_inspection_expires_when_source_changes(tmp_path: Path, change: str) -> None:
    request = _two_skills(tmp_path)
    safety = _safety(request)
    report = managed_report.inspect(request.root, REVISION, EXPECTED)
    assert report.root.status == "pass"
    entry = request.root / "skills/zz-extra/SKILL.md"
    if change == "mode":
        entry.chmod(entry.stat().st_mode ^ 0o040)
    else:
        entry.write_text(entry.read_text() + "\nUpdated instructions.\n")
    verifier = _Authority()
    policy = ManagedPolicy(verifier, EXPECTED, _profile())
    decision = asyncio.run(admit_managed_plugin(request, safety, policy))
    assert decision.stage == "01" and not decision.ready
    assert not verifier.reviews


def test_checkout_exclusion_does_not_extend_to_admission(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    request = _two_skills(tmp_path)
    (request.root / ".git").mkdir()
    (request.root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    _inspect(request, capsys)
    verifier = _Authority()
    policy = ManagedPolicy(verifier, EXPECTED, _profile())
    result = asyncio.run(admit_managed_plugin(request, None, policy))
    assert result.stage == "01" and not result.ready
    assert not verifier.reviews


def test_checkout_metadata_appearing_after_intake_blocks_inspection(tmp_path: Path) -> None:
    request = _two_skills(tmp_path)
    policy = ManagedPolicy(_Authority(), EXPECTED, _profile())
    identity = asyncio.run(managed_admission._identity(request, policy))
    assert isinstance(identity, managed_admission.StageOneReady)
    assert isinstance(identity.handoff, managed_admission.StageOnePluginHandoff)
    assert managed_admission._mechanical(identity.handoff, EXPECTED) is not None
    (request.root / ".git").mkdir()
    (request.root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert managed_admission._mechanical(identity.handoff, EXPECTED) is None
