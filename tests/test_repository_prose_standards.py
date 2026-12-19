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


@pytest.mark.parametrize(
    ("before", "after", "rule"),
    [
        ("The job was canceled.", "The job was cancelled.", "SkillsSDK.BritishEnglish"),
        ("Choose a color.", "Choose a colour.", "SkillsSDK.BritishEnglish"),
        ("Use pydantic models.", "Use Pydantic models.", "Vale.Terms"),
        ("Publish to Tessell.", "Publish to Tessl.", "Vale.Avoid"),
        ("Use Skills sdk.", "Use Skills SDK.", "SkillsSDK.ProductName"),
    ],
)
def test_house_style_rejects_prose_and_accepts_repairs(tmp_path: Path, before: str, after: str, rule: str) -> None:
    source = tmp_path / "guide.md"
    source.write_text(before + "\n", encoding="utf-8")
    rejected = _run_vale(source)
    assert rejected.returncode == 1 and rule in rejected.stdout, rejected.stdout + rejected.stderr
    source.write_text(f"{after} Keep `{before}` literal.\n\n```text\n{before}\n```\n", encoding="utf-8")
    repaired = _run_vale(source)
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr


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


@pytest.mark.parametrize(
    ("destination", "message"),
    [("missing.md", "missing local target"), ("guide.md#old-heading", "missing Markdown heading")],
)
def test_instruction_links_reject_missing_files_and_headings(tmp_path: Path, destination: str, message: str) -> None:
    source = tmp_path / "src" / "skills_sdk" / "AGENTS.md"
    source.parent.mkdir(parents=True)
    source.write_text(f"[Guide]({destination})\n", encoding="utf-8")
    source.with_name("guide.md").write_text("# New heading\n", encoding="utf-8")

    findings = _local_link_findings(tmp_path)

    assert [(finding.path, finding.line, finding.code) for finding in findings] == [
        ("src/skills_sdk/AGENTS.md", 1, "broken-link"),
    ]
    assert message in findings[0].message


def test_instruction_links_accept_rendered_headings(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "## Local heading\n[Local](#local-heading)\n[Schema][route]\n[route]: guide.md#schema-validation-1\n",
        encoding="utf-8",
    )
    (tmp_path / "guide.md").write_text(
        "# Schema `validation`\n\nSchema validation\n-----------------\n", encoding="utf-8"
    )

    assert _local_link_findings(tmp_path) == []


def test_instruction_links_ignore_fenced_headings_and_external_fragments(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "```markdown\n# Demo\n```\n[Demo](#demo)\n[External](https://example.com/guide#demo)\n",
        encoding="utf-8",
    )

    findings = _local_link_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", 4)]


def test_checkout_scans_tracked_nested_instructions(tmp_path: Path) -> None:
    tracked = tmp_path / "src" / "skills_sdk" / "AGENTS.md"
    tracked.parent.mkdir(parents=True)
    tracked.write_text("[Guide](missing.md)\n", encoding="utf-8")
    untracked = tmp_path / "src" / "AGENTS.md"
    untracked.write_text("[Draft](missing.md)\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "--", str(tracked)], cwd=tmp_path, check=True)

    findings = _local_link_findings(tmp_path)

    assert [(finding.path, finding.line, finding.code) for finding in findings] == [
        ("src/skills_sdk/AGENTS.md", 1, "broken-link"),
    ]


def test_instruction_links_accept_only_rendered_html_anchors(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "[Block](guide.md#acceptance-for-implementation)\n[Inline](guide.md#legacy)\n"
        "[Fence](guide.md#fenced)\n[Code](guide.md#code)\n[Comment](guide.md#comment)\n",
        encoding="utf-8",
    )
    (tmp_path / "guide.md").write_text(
        '<a id="acceptance-for-implementation"></a>\n\n## Implementation and verification\n\n'
        "See <a name='legacy'></a> this section.\n\n"
        '```html\n<a id="fenced"></a>\n```\n\n`<a id="code"></a>`\n\n<!-- <a id="comment"></a> -->\n',
        encoding="utf-8",
    )
    assert [finding.line for finding in _local_link_findings(tmp_path)] == [3, 4, 5]


@pytest.mark.parametrize(
    "example",
    [
        "`[Inline](#missing-inline)`",
        "`` `[Double delimiter](#missing-double)` ``",
        "`Prefix\n[Multiline code](#missing-multiline-code)`",
        "<!-- [Inline comment](#missing-comment) -->",
        "<!--\n```markdown\n[Comment body](#missing-comment-body)\n-->",
        "<!--\n\n[Hidden link](#missing-comment-after-blank)\n-->",
    ],
)
def test_instruction_link_examples_do_not_hide_rendered_links(tmp_path: Path, example: str) -> None:
    source = tmp_path / "AGENTS.md"
    source.write_text(f"# Start\n\n{example}\n\n[Valid](#start) [Broken](#missing-rendered)\n", encoding="utf-8")

    findings = _local_link_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", example.count("\n") + 5)]
    assert "#missing-rendered" in findings[0].message


def test_instruction_links_keep_rendered_text_after_inline_literals(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "`[Hidden](#hidden)` [Broken](#inline)\nText <!-- [Hidden](#hidden) --> [Broken](#comment)\n",
        encoding="utf-8",
    )

    findings = _local_link_findings(tmp_path)

    assert [finding.line for finding in findings] == [1, 2]
    assert all("#hidden" not in finding.message for finding in findings)


def test_instruction_link_code_spans_stay_within_their_block(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "- A single unmatched `\n- [Broken](#between-markers)\n- Another unmatched `\n",
        encoding="utf-8",
    )

    assert [finding.line for finding in _local_link_findings(tmp_path)] == [2]


def test_instruction_link_keeps_inline_code_in_reference_labels(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("[Command][`route`]\n\n[`route`]: #missing-target\n", encoding="utf-8")

    findings = _local_link_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", 3)]
    assert "#missing-target" in findings[0].message


def test_instruction_link_titles_do_not_hide_the_links_between_them(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        '[First](guide.md "`") [Broken](missing.md) [Last](guide.md "`")\n',
        encoding="utf-8",
    )
    (tmp_path / "guide.md").write_text("# Guide\n", encoding="utf-8")

    findings = _local_link_findings(tmp_path)

    assert [(finding.code, finding.line) for finding in findings] == [("broken-link", 1)]
    assert "missing.md" in findings[0].message


@pytest.mark.parametrize(
    ("heading", "fragment"),
    [("![SDK](logo.svg) Setup", "setup"), ("cafe\u0301", "cafe%CC%81"), ("नमस्ते", "नमस्ते")],
)
def test_instruction_links_accept_rendered_heading_fragments(tmp_path: Path, heading: str, fragment: str) -> None:
    source = tmp_path / "AGENTS.md"
    source.write_text(f"[Heading](guide.md#{fragment})\n", encoding="utf-8")
    source.with_name("guide.md").write_text(f"# {heading}\n", encoding="utf-8")

    assert _local_link_findings(tmp_path) == []
