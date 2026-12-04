"""Check prose and documentation validation through the repository's maintained routes."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.check_repository_standards import _local_link_findings

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _run_vale(source: Path) -> subprocess.CompletedProcess[str]:
    mise = shutil.which("mise")
    if mise is None:
        pytest.fail("mise is a mandatory repository tool; install the pinned toolchain before testing")
    environment = os.environ.copy()
    environment["MISE_CEILING_PATHS"] = str(REPOSITORY_ROOT.parent)
    environment["MISE_TRUSTED_CONFIG_PATHS"] = str(REPOSITORY_ROOT / ".mise.toml")
    return subprocess.run(
        [mise, "exec", "--", "vale", "--config", str(REPOSITORY_ROOT / ".vale.ini"), str(source)],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


def test_run_vale_uses_repository_mise_boundary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured_environment: dict[str, str] = {}

    def capture_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        environment = kwargs["env"]
        assert isinstance(environment, dict)
        captured_environment.update({str(key): str(value) for key, value in environment.items()})
        return subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

    monkeypatch.setattr(shutil, "which", lambda executable: f"/tools/{executable}")
    monkeypatch.setattr(subprocess, "run", capture_run)
    _run_vale(tmp_path / "document.md")

    assert captured_environment["MISE_CEILING_PATHS"] == str(REPOSITORY_ROOT.parent)
    assert captured_environment["MISE_TRUSTED_CONFIG_PATHS"] == str(REPOSITORY_ROOT / ".mise.toml")


@pytest.mark.parametrize(
    "claim",
    [
        "This package is production-ready in every environment.",
        "This package is fully validated across all lanes.",
        "Security is guaranteed.",
        "There are no security risks.",
    ],
)
def test_vale_rejects_absolute_readiness_claim(tmp_path: Path, claim: str) -> None:
    source = tmp_path / "overclaim.md"
    source.write_text(f"# Status\n\n{claim}\n", encoding="utf-8")

    result = _run_vale(source)

    assert result.returncode == 1
    assert "SkillsSDK.ClaimsBoundary" in result.stdout


def test_vale_accepts_qualified_or_negated_readiness_claims(tmp_path: Path) -> None:
    source = tmp_path / "bounded-claim.md"
    source.write_text(
        "# Status\n\n"
        "This package is not production-ready in every environment.\n\n"
        "It is not fully validated across all lanes.\n\n"
        "It is fully validated against the declared local contract.\n",
        encoding="utf-8",
    )

    result = _run_vale(source)

    assert result.returncode == 0, result.stdout + result.stderr


def test_local_links_include_images_and_reference_style(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "links.md"
    source.parent.mkdir()
    source.write_text("![diagram](missing.png)\n[guide][g]\n[g]: missing.md\n", encoding="utf-8")

    findings = _local_link_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", 1), ("broken-link", 3)]


def test_local_links_include_shortcut_references(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "links.md"
    source.parent.mkdir()
    source.write_text("[guide]\n\n[guide]: missing.md\n", encoding="utf-8")

    findings = _local_link_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", 3)]


def test_shortcut_reference_scan_ignores_non_shortcut_brackets(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "links.md"
    target = tmp_path / "docs" / "guide.md"
    source.parent.mkdir()
    target.write_text("# Guide\n", encoding="utf-8")
    source.write_text(
        "[plain text]\n[inline](guide.md)\n![image](guide.md)\n[full][guide]\n[guide]: guide.md\n",
        encoding="utf-8",
    )

    assert _local_link_findings(tmp_path) == []


def test_local_link_scan_ignores_fenced_and_indented_code(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "links.md"
    source.parent.mkdir()
    source.write_text(
        "```markdown\n[missing](fenced.md)\n```\n\n    [missing](indented.md)\n",
        encoding="utf-8",
    )

    assert _local_link_findings(tmp_path) == []


def test_missing_local_documentation_link_is_rejected(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("[Missing](missing.md)\n", encoding="utf-8")

    findings = _local_link_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", 1)]


def test_whitespace_only_documentation_link_does_not_crash(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("[Empty](   )\n", encoding="utf-8")

    assert _local_link_findings(tmp_path) == []


def test_existing_documentation_link_outside_repository_is_rejected(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    docs = repository / "docs"
    docs.mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\n", encoding="utf-8")
    (docs / "index.md").write_text("[Outside](../../outside.md)\n", encoding="utf-8")

    findings = _local_link_findings(repository)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", 1)]
