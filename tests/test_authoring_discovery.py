"""Held-out authoring probes and dependency closure in a disposable plugin."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_plugin_archive_emission import _restore_fixture_archive
from test_plugin_build import REVISION, _harden, _plugin, _snapshot

from scripts import authoring_discovery as discovery
from scripts.check_managed_plugin import reference_notes
from skills_sdk.packaging import build_plugin_package, emit_plugin_archive

TARGET = discovery.TARGET


def test_blind_prompt_and_explicit_control() -> None:
    entry = discovery.authoring_entry()
    assert entry.selector == TARGET
    names = discovery.prepare("check", "names", [entry], 8000)
    assert names["catalogue"] == [f"{TARGET} ({entry.path})"]
    assert TARGET not in str(names["prompt"])
    assert entry.description in str(discovery.prepare("check", "descriptions", [entry], 8000)["catalogue"])
    assert str(discovery.prepare("check", "explicit", [entry], 8000)["prompt"]).startswith(f"${TARGET} ")
    with pytest.raises(ValueError):
        discovery.prepare("publish", "explicit", [entry], 8000)


def test_collision_visibility_and_context_limit() -> None:
    entry = discovery.authoring_entry()
    other = discovery.Entry("other:author-managed-plugin", "other/SKILL.md", "Other creator.")
    hidden = discovery.Entry("hidden:create", "hidden/SKILL.md", "Explicit only.", implicit=False)
    entries = [hidden, other, entry]
    assert discovery.collisions(entries) == ["author-managed-plugin"]
    assert discovery.catalogue(entries, len(other.render(False)), True) == [other.render(False)]
    assert discovery.catalogue(entries, 0, False) == []
    assert discovery.classify("update", [other.selector], "skip") == "not_visible"
    assert discovery.classify("update", [other.selector, TARGET], other.selector) == "wrong_route"


@pytest.mark.parametrize(
    ("mode", "budget", "expected"),
    [
        ("names", 8000, "correct"),
        ("descriptions", 8000, "correct"),
        ("names", 0, "not_visible"),
        ("explicit", 0, "correct"),
    ],
)
def test_classify_prepared_catalogue_and_prompt(mode: str, budget: int, expected: str) -> None:
    sample = discovery.prepare("check", mode, [discovery.authoring_entry()], budget)
    assert discovery.classify("check", sample["catalogue"], TARGET, prompt=sample["prompt"]) == expected


@pytest.mark.parametrize("case", discovery.CASES)
def test_classify_offline_routes(case: str) -> None:
    expected = TARGET if case in {"create", "update", "check"} else "skip"
    if case == "ambiguous":
        expected = "clarify"
    assert discovery.classify(case, [TARGET], expected) == "correct"
    if expected != TARGET:
        assert discovery.classify(case, [TARGET], TARGET) == "false_activation"


def test_authoring_skill_survives_packaging(tmp_path: Path) -> None:
    root = _plugin(tmp_path)
    shutil.copytree(discovery.ROOT / "skills", root / "skills", dirs_exist_ok=True)
    build = build_plugin_package(root, source_revision=REVISION)
    archive = emit_plugin_archive(root, _harden(root, build))
    restored = _restore_fixture_archive(archive, tmp_path / "restore" / root.name, _snapshot(root))
    assert build_plugin_package(restored, source_revision=REVISION) == build
    assert reference_notes(restored) == []
    skill = restored / discovery.LOCATION
    reference = skill.parent / "references" / "findings.md"
    assert reference.is_file() and "references/findings.md" in skill.read_text()
    reference.unlink()
    assert build_plugin_package(restored, source_revision=REVISION) != build
