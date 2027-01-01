from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from test_validation_performance import _commit_fixture, _fixture_environment, _repository

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _load_validator() -> ModuleType:
    path = REPOSITORY_ROOT / ".github" / "scripts" / "validate_pr_template_body.py"
    spec = importlib.util.spec_from_file_location("validate_pr_template_body", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _template() -> str:
    return (REPOSITORY_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")


def _filled_body() -> str:
    validator = _load_validator()
    body = _template().replace("- [ ]", "- [x]")
    body = validator.FIELD_LINE_RE.sub(_fill_field, body)
    return body.replace(
        "- Command:\n",
        "- Command: `mise exec -- uv run --frozen pytest tests/test_pr_template_contract.py -q` -> pass\n"
        "- Command: `bash scripts/validate-repository.sh` -> pass\n",
        1,
    )


def _fill_field(match: re.Match[str]) -> str:
    label = match.group("label")
    if label == "Command" or match.group("value").strip():
        return match.group(0)
    return f"{match.group(0)} repo-relative evidence"


def test_accepts_filled_sdk_template() -> None:
    validator = _load_validator()

    assert validator.validate_pr_body(_template(), _filled_body()) == []


_BEFORE = "## Unreleased\n\n- Preserve old validation results.\n\n## 0.1.0\n\n- Support local receipt parsing.\n"
_INTERNAL = "Changelog exempt (internal): Rename a private implementation helper."


def _range_check(root: Path, path: str, change: str, impact: str) -> subprocess.CompletedProcess[str]:
    """Exercise the documented CLI with committed revisions and an unrelated working copy."""
    (root / "CHANGELOG.md").write_text(_BEFORE)
    _repository(root)
    base = _commit_fixture(root, "original notes")
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n")
    (root / "CHANGELOG.md").write_text(change)
    head = _commit_fixture(root, "candidate")
    (root / "CHANGELOG.md").write_text("## Unreleased\n- Ignore local work.\n")
    return _validate_range(root, base, head, impact)


def _validate_range(root: Path, base: str, head: str, impact: str) -> subprocess.CompletedProcess[str]:
    script = REPOSITORY_ROOT / ".github/scripts/validate_pr_template_body.py"
    template = REPOSITORY_ROOT / ".github/PULL_REQUEST_TEMPLATE.md"
    body = _filled_body().replace("Compatibility: repo-relative evidence", f"Compatibility: {impact}")
    return subprocess.run(
        [sys.executable, str(script), "--template", str(template), "--base", base, "--head", head],
        cwd=root,
        env=_fixture_environment(),
        input=body,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    "path,impact,accepted",
    [
        ("tests/check.py", "None", True),
        ("docs/guide.md", "Security: Update reporting rules", False),
        ("src/skills_sdk/helpers.py", _INTERNAL, True),
        ("src/helpers.py", "Changelog exempt (internal): Remove TODO comments from private helpers.", True),
        ("src/helpers.py", "Changelog exempt (internal): No change to runtime behaviour after formatting.", True),
        ("src/skills_sdk/helpers.py", "Changelog exempt (internal): TODO", False),
        ("src/skills_sdk/models/identity.py", _INTERNAL, False),
        ("src/skills_sdk/cli/main.py", _INTERNAL, False),
        ("src/skills_sdk/schemas/sample.json", _INTERNAL, False),
        ("src/skills_sdk/__init__.py", _INTERNAL, False),
        ("pyproject.toml", _INTERNAL, False),
        ("uv.lock", _INTERNAL, False),
    ],
)
def test_changelog_exemption_scope(tmp_path: Path, path: str, impact: str, accepted: bool) -> None:
    result = _range_check(tmp_path, path, _BEFORE, impact)
    assert result.returncode == (0 if accepted else 1), result.stdout + result.stderr
    expected = "Changelog:" if accepted else "Unreleased"
    assert expected in result.stdout


@pytest.mark.parametrize(
    "change",
    [
        _BEFORE + "- Add an unrelated historical entry.\n",
        _BEFORE.replace("Preserve", "Keep"),
        "## Unreleased\n- Preserve old validation results.\n- Reject invalid package names.\n",
        _BEFORE.replace("## Unreleased", "## Unreleased\n- Support local receipt parsing."),
        _BEFORE.replace("## Unreleased", "## Unreleased\n```\n- Ignore sample notes.\n```"),
        _BEFORE.replace("## Unreleased", "## Unreleased\n## Unreleased\n- Ignore duplicate sections."),
    ],
)
def test_range_requires_a_new_visible_note(tmp_path: Path, change: str) -> None:
    result = _range_check(tmp_path, "src/feature.py", change, "Compatible")
    assert result.returncode == 1
    assert "Unreleased" in result.stdout


@pytest.mark.parametrize(
    "change,message",
    [
        ("## Unreleased\n\n- Preserve old validation results.\n", "Preserve published"),
        ("## Unreleased\n\n## 0.1.0\n\n- Support local receipt parsing.\n", "Retain existing Unreleased"),
    ],
)
def test_documentation_change_cannot_delete_changelog_history(tmp_path: Path, change: str, message: str) -> None:
    result = _range_check(tmp_path, "docs/guide.md", change, "None")
    assert result.returncode == 1, result.stdout + result.stderr
    assert message in result.stdout


def test_documentation_change_may_add_a_changelog_note(tmp_path: Path) -> None:
    change = _BEFORE.replace("## Unreleased\n", "## Unreleased\n\n- Document the new guide.\n", 1)
    result = _range_check(tmp_path, "docs/guide.md", change, "None")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "no package or dependency changes" in result.stdout


def test_release_can_roll_notes_forward_without_net_growth(tmp_path: Path) -> None:
    release = _BEFORE.replace("## Unreleased", "## 0.2.0")
    after = "## Unreleased\n- Reject placeholder credentials during validation.\n\n" + release
    result = _range_check(tmp_path, "pyproject.toml", after, "Compatible")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Changelog: new entry" in result.stdout


def test_rollover_preserves_wrapped_notes() -> None:
    validator = _load_validator()
    before = "## Unreleased\n- Check provider responses\n  before recording a result.\n"
    after = "## Unreleased\n- Report malformed responses.\n" + before.replace("Unreleased", "0.2.0")
    assert validator._new_entries(before, after) == ["Report malformed responses."]
    with pytest.raises(ValueError, match="Retain existing"):
        validator._new_entries(before, after.replace("  before recording a result.", ""))


@pytest.mark.parametrize("action,expected", [("Update package flags.", 1), ("Migration: Use the new option.", 0)])
def test_breaking_change_requires_migration(tmp_path: Path, action: str, expected: int) -> None:
    after = _BEFORE.replace("## Unreleased", f"## Unreleased\n- {action}")
    result = _range_check(tmp_path, "src/feature.py", after, "Breaking: remove an option")
    assert result.returncode == expected, result.stdout + result.stderr


def test_rejects_stale_body_missing_current_section() -> None:
    validator = _load_validator()
    body = _filled_body().replace("## Readiness", "## Review", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert any("sections must match" in error for error in errors)


def test_rejects_missing_required_field() -> None:
    validator = _load_validator()
    body = _filled_body().replace("- Creation and update checks: repo-relative evidence\n", "", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert "Missing required field in ## Readiness: Creation and update checks:" in errors


@pytest.mark.parametrize(
    "label", ["Hosted checks and CircleCI", "Independent review and approvals", "CodeRabbit", "Codex"]
)
def test_rejects_empty_readiness_field(label: str) -> None:
    validator = _load_validator()
    body = _filled_body().replace(f"- {label}: repo-relative evidence", f"- {label}:", 1)

    assert f"Required field in ## Readiness is empty: {label}:" in validator.validate_pr_body(_template(), body)


def test_commands_in_other_sections_do_not_satisfy_evidence() -> None:
    validator = _load_validator()
    command = "- Command: `bash scripts/validate-repository.sh` -> pass\n"
    body = _filled_body().replace(command, "", 1).replace("## Readiness\n", f"## Readiness\n{command}", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert "Validation must include Command evidence for bash scripts/validate-repository.sh." in errors


def test_rejects_empty_required_field() -> None:
    validator = _load_validator()
    field = "- Problem and who it affects:"
    body = _filled_body().replace(f"{field} repo-relative evidence", field, 1)

    errors = validator.validate_pr_body(_template(), body)

    assert "Required field in ## Summary is empty: Problem and who it affects:" in errors


def test_rejects_duplicate_required_field() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- Problem and who it affects: repo-relative evidence",
        "- Problem and who it affects: repo-relative evidence\n- Problem and who it affects: duplicate",
        1,
    )

    errors = validator.validate_pr_body(_template(), body)

    assert "Duplicate field in ## Summary: Problem and who it affects:" in errors


def test_rejects_changed_checklist_text() -> None:
    validator = _load_validator()
    body = _filled_body().replace("The branch is dedicated", "This branch is dedicated", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert "Checklist item text and order must match the template exactly." in errors


def test_allows_explicit_pending_checklist_state() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- [x] Required validation passed without a waiver or suppression.",
        "- [ ] **(Pending)** Required validation passed without a waiver or suppression.",
        1,
    )

    assert validator.validate_pr_body(_template(), body) == []


def test_allows_indented_pending_checklist_state() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- [x] Required validation passed without a waiver or suppression.",
        "- [ ]   **(Pending)** Required validation passed without a waiver or suppression.",
        1,
    )

    assert validator.validate_pr_body(_template(), body) == []


def test_allows_documented_dotted_not_applicable_checklist_state() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- [x] Required validation passed without a waiver or suppression.",
        "- [ ] **(n.a.)** Required validation passed without a waiver or suppression.",
        1,
    )

    assert validator.validate_pr_body(_template(), body) == []


def test_rejects_unclassified_unchecked_checklist_item() -> None:
    validator = _load_validator()
    body = _filled_body().replace("- [x] Required validation", "- [ ] Required validation", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert any("requires an explicit Pending or N/A marker" in error for error in errors)


@pytest.mark.parametrize("status", ["Pending", "n.a.", "N/A", "not applicable"])
def test_rejects_status_marker_on_checked_checklist_item(status: str) -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- [x] Required validation passed without a waiver or suppression.",
        f"- [x] **({status})** Required validation passed without a waiver or suppression.",
        1,
    )

    errors = validator.validate_pr_body(_template(), body)

    assert any("Checked checklist item cannot use" in error for error in errors)


def test_rejects_missing_or_malformed_command_evidence() -> None:
    validator = _load_validator()
    body = re.sub(r"^- Command:.*$", "- Command: pytest -> maybe", _filled_body(), flags=re.MULTILINE)

    errors = validator.validate_pr_body(_template(), body)

    assert any("Invalid Command evidence" in error for error in errors)


def test_rejects_validation_without_aggregate_repository_evidence() -> None:
    validator = _load_validator()
    body = _filled_body().replace("- Command: `bash scripts/validate-repository.sh` -> pass\n", "", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert "Validation must include Command evidence for bash scripts/validate-repository.sh." in errors


def test_rejects_not_applicable_command_outcome() -> None:
    validator = _load_validator()
    body = re.sub(r"^- Command:.*$", "- Command: pytest -> n.a. (not run)", _filled_body(), flags=re.MULTILINE)

    errors = validator.validate_pr_body(_template(), body)

    assert any("Invalid Command evidence" in error for error in errors)


@pytest.mark.parametrize(
    "detail",
    ["not run", "not-run", "not executed", "not-executed", "unexecuted", "blocked by missing tool"],
)
def test_rejects_passing_command_with_nonexecution_detail(detail: str) -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "`bash scripts/validate-repository.sh` -> pass",
        f"`bash scripts/validate-repository.sh` -> pass ({detail})",
        1,
    )

    errors = validator.validate_pr_body(_template(), body)

    assert any("cannot contradict the execution result" in error for error in errors)


@pytest.mark.parametrize("detail", ["not blocked; executed", "not   blocked; executed", "not-unexecuted"])
def test_allows_passing_command_with_negated_blocker_detail(detail: str) -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "`bash scripts/validate-repository.sh` -> pass",
        f"`bash scripts/validate-repository.sh` -> pass ({detail})",
        1,
    )

    assert validator.validate_pr_body(_template(), body) == []


@pytest.mark.parametrize("detail", ["tests failed", "failure", "error", "three errors"])
def test_rejects_passing_command_with_failure_detail(detail: str) -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "`bash scripts/validate-repository.sh` -> pass",
        f"`bash scripts/validate-repository.sh` -> pass ({detail})",
        1,
    )

    errors = validator.validate_pr_body(_template(), body)

    assert any("cannot contradict the execution result" in error for error in errors)


def test_allows_passing_command_with_negated_error_detail() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "`bash scripts/validate-repository.sh` -> pass",
        "`bash scripts/validate-repository.sh` -> pass (no errors; tests passed)",
        1,
    )

    assert validator.validate_pr_body(_template(), body) == []


def test_command_line_does_not_fill_empty_required_field() -> None:
    validator = _load_validator()
    body = _filled_body().replace("- After: repo-relative evidence\n", "- After:\n", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert "Required field in ## Evidence is empty: After:" in errors


def test_indented_code_does_not_satisfy_command_evidence() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- Command: `bash scripts/validate-repository.sh` -> pass",
        "    - Command: `bash scripts/validate-repository.sh` -> pass",
        1,
    )

    errors = validator.validate_pr_body(_template(), body)

    assert "Validation must include Command evidence for bash scripts/validate-repository.sh." in errors


@pytest.mark.parametrize("marker", ["n.a.", "N/A", "not applicable"])
def test_rejects_bare_not_applicable_field(marker: str) -> None:
    validator = _load_validator()
    field = "- Public API and schema:"
    body = _filled_body().replace(f"{field} repo-relative evidence", f"{field} {marker}", 1)

    errors = validator.validate_pr_body(_template(), body)

    assert "Not-applicable field in ## Impact and risk requires a concrete reason: Public API and schema:" in errors


def test_allows_not_applicable_field_with_reason() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- Public API and schema: repo-relative evidence",
        "- Public API and schema: n.a. because no public model changes.",
        1,
    )

    assert validator.validate_pr_body(_template(), body) == []


def test_rejects_local_absolute_path() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- Problem and who it affects: repo-relative evidence",
        "- Problem and who it affects: observed at /" + "private/tmp/sdk-fixture",
    )

    errors = validator.validate_pr_body(_template(), body)

    assert "PR body must not contain local absolute paths." in errors


def test_allows_web_urls_and_repository_relative_paths() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- Problem and who it affects: repo-relative evidence",
        "- Problem and who it affects: see https://example.test/evidence and docs/standards.md",
    )

    assert validator.validate_pr_body(_template(), body) == []


def test_allows_html_details_and_markdown_autolinks() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "- Problem and who it affects: repo-relative evidence",
        "- Problem and who it affects: <details><summary>Evidence</summary><https://example.test/evidence></details>",
    )

    assert validator.validate_pr_body(_template(), body) == []


def test_rejects_genuine_placeholder_tokens() -> None:
    validator = _load_validator()
    field = "- Problem and who it affects:"
    body = _filled_body().replace(f"{field} repo-relative evidence", f"{field} <describe the problem>")

    errors = validator.validate_pr_body(_template(), body)

    assert "Replace unresolved placeholder token: <describe the problem>" in errors


def test_rejects_template_contract_rendered_only_inside_fenced_code() -> None:
    validator = _load_validator()
    body = f"```markdown\n{_filled_body()}\n```\n"

    errors = validator.validate_pr_body(_template(), body)

    assert any("sections must match" in error for error in errors)
    assert "Validation must include at least one Command evidence line." in errors


def test_rejects_fenced_template_with_longer_valid_closing_fence() -> None:
    validator = _load_validator()
    body = f"```markdown\n{_filled_body()}\n````\n"

    errors = validator.validate_pr_body(_template(), body)

    assert any("sections must match" in error for error in errors)
    assert "Validation must include at least one Command evidence line." in errors


def test_html_comment_inside_fence_does_not_hide_following_contract() -> None:
    validator = _load_validator()
    body = _filled_body().replace(
        "## Summary",
        "```markdown\n<!-- literal comment opener\n```\n-->\n## Summary",
        1,
    )

    assert validator.validate_pr_body(_template(), body) == []
