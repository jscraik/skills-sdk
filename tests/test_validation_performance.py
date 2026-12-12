"""Check documentation scope selection against isolated Git checkouts."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from scripts.validation_scope import git_environment, validation_scope
from scripts.validation_scope import main as validation_main

ROOT = Path(__file__).resolve().parents[1]


def _fixture_environment() -> dict[str, str]:
    """Keep disposable checkouts independent of the caller's CI bootstrap."""
    environment = git_environment()
    for name in ("BASH_ENV", "SDK_CI_BASE_SHA", "SDK_CI_SCOPE", "CIRCLE_BRANCH", "CIRCLE_SHA1"):
        environment.pop(name, None)
    return environment


def _git(root: Path, *arguments: str) -> str:
    """Run an isolated fixture Git command and return its stripped text output."""
    environment = _fixture_environment()
    return subprocess.run(
        ["git", *arguments], cwd=root, env=environment, check=True, capture_output=True, text=True
    ).stdout.strip()


def _repository(root: Path) -> str:
    """Initialize a prose fixture and return its commit registered as accepted main."""
    _git(root, "init")
    _git(root, "config", "user.name", "Validation fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    (root / "README.md").write_text("# Fixture\n")
    _git(root, "add", "README.md")
    _git(root, "-c", "commit.gpgsign=false", "commit", "-m", "fixture baseline")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", "refs/remotes/origin/main", base)
    return base


def _commit_fixture(root: Path, message: str) -> str:
    _git(root, "add", ".")
    _git(root, "-c", "commit.gpgsign=false", "commit", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _accept_main(root: Path, head: str) -> None:
    _git(root, "update-ref", "refs/remotes/origin/main", head)


def _code_checkout(root: Path, message: str) -> tuple[Path, str]:
    _repository(root)
    source = root / "runtime.py"
    source.write_text("value = 1\n")
    source.chmod(0o644)
    head = _commit_fixture(root, message)
    _accept_main(root, head)
    (root / "README.md").write_text("new guidance\n")
    return source, head


def _classify(root: Path, base: str, head: str, *, isolated: bool = True) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(ROOT / "scripts/validation_scope.py"), "--base", base, "--head", head]
    env = _fixture_environment() if isolated else None
    return subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("relative", ["README.md", "GLOSSARY.md", "docs/guide.md", "docs/nested/guide.rst"])
def test_prose_change_selects_docs_and_source_change_restores_full(tmp_path: Path, relative: str) -> None:
    """Verify dirty and committed prose select docs until executable source is added."""
    base = _repository(tmp_path)
    prose = tmp_path / relative
    prose.parent.mkdir(parents=True, exist_ok=True)
    prose.write_text("# Corrected guidance\n")
    assert validation_scope(tmp_path, base, base) == "docs"
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "commit.gpgsign=false", "commit", "-m", "fixture prose")
    head = _git(tmp_path, "rev-parse", "HEAD")
    assert validation_scope(tmp_path, base, head) == "docs"
    (tmp_path / "runtime.py").write_text("value = 1\n")
    assert validation_scope(tmp_path, base, head) == "full"


@pytest.mark.parametrize(
    "relative",
    [
        "AGENTS.md",
        "scripts/AGENTS.md",
        "UBIQUITOUS.md",
        "CODESTYLE.md",
        "CONTRIBUTING.md",
        ".github/template.md",
        "docs/a.py",
        "docs/standards.md",
        "docs/AGENTS.md",
    ],
)
def test_policy_or_executable_changes_require_full_validation(tmp_path: Path, relative: str) -> None:
    """Verify policy files and executable source cannot select the prose route."""
    base = _repository(tmp_path)
    source = tmp_path / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("changed\n")
    assert validation_scope(tmp_path, base, base) == "full"


def test_empty_stale_head_symlink_and_mode_changes_do_not_select_docs(tmp_path: Path) -> None:
    base = _repository(tmp_path)
    assert validation_scope(tmp_path, base, base) == "full"
    prose = tmp_path / "README.md"
    prose.write_text("changed\n")
    prose.chmod(0o755)
    assert validation_scope(tmp_path, base, base) == "full"
    prose.chmod(0o644)
    head = _commit_fixture(tmp_path, "fixture change")
    with pytest.raises(ValueError, match="current checkout"):
        validation_scope(tmp_path, base, base)
    prose.unlink()
    prose.symlink_to(tmp_path / "missing")
    assert validation_scope(tmp_path, base, head) == "full"


def test_missing_base_is_blocked_and_corrected_identity_recovers(tmp_path: Path) -> None:
    """Verify an unknown base blocks classification and a valid base restores docs scope."""
    base = _repository(tmp_path)
    (tmp_path / "README.md").write_text("changed\n")
    with pytest.raises(subprocess.CalledProcessError):
        validation_scope(tmp_path, "missing-reference", base)
    assert validation_scope(tmp_path, base, base) == "docs"


def test_unaccepted_base_and_staged_mode_cannot_hide_executable_changes(tmp_path: Path) -> None:
    base = _repository(tmp_path)
    (tmp_path / "runtime.py").write_text("value = 1\n")
    head = _commit_fixture(tmp_path, "fixture code")
    (tmp_path / "README.md").write_text("new guidance\n")
    with pytest.raises(subprocess.CalledProcessError):
        validation_scope(tmp_path, head, head)
    assert validation_scope(tmp_path, base, head) == "full"
    _accept_main(tmp_path, head)
    _git(tmp_path, "update-index", "--chmod=+x", "README.md")
    assert not (tmp_path / "README.md").stat().st_mode & 0o111
    assert validation_scope(tmp_path, head, head) == "full"
    _git(tmp_path, "update-index", "--chmod=-x", "README.md")
    assert validation_scope(tmp_path, head, head) == "docs"


@pytest.mark.parametrize("change", ["rename", "canceled_worktree"])
def test_staged_source_changes_cannot_hide_in_docs_or_worktree(change: str, tmp_path: Path) -> None:
    source, base = _code_checkout(tmp_path, "fixture code")
    if change == "rename":
        (tmp_path / "docs").mkdir()
        _git(tmp_path, "mv", "runtime.py", "docs/guide.md")
    else:
        source.write_text("value = 2\n")
        _git(tmp_path, "add", "runtime.py")
        source.write_text("value = 1\n")
    assert validation_scope(tmp_path, base, base) == "full"


@pytest.mark.parametrize(
    "flags", [("--assume-unchanged",), ("--skip-worktree",), ("--assume-unchanged", "--skip-worktree")]
)
def test_hidden_index_flags_require_full_proof_without_mutating_index(tmp_path: Path, flags: tuple[str, ...]) -> None:
    source, head = _code_checkout(tmp_path, "fixture code")
    assert validation_scope(tmp_path, head, head) == "docs"
    _set_hidden_flags(tmp_path, flags)
    source.write_text("value = 2\n")
    _assert_hidden_index_classification(tmp_path, head)
    _clear_hidden_flags(tmp_path, flags)
    assert validation_scope(tmp_path, head, head) == "full"
    source.write_text("value = 1\n")
    assert validation_scope(tmp_path, head, head) == "docs"
    _set_hidden_flags(tmp_path, flags)
    assert validation_scope(tmp_path, head, head) == "full"
    _clear_hidden_flags(tmp_path, flags)
    recovered = _classify(tmp_path, head, head, isolated=False)
    assert recovered.returncode == 0 and recovered.stdout.strip() == "docs"


def _set_hidden_flags(root: Path, flags: tuple[str, ...]) -> None:
    for flag in flags:
        _git(root, "update-index", flag, "runtime.py")


def _clear_hidden_flags(root: Path, flags: tuple[str, ...]) -> None:
    _set_hidden_flags(root, tuple(flag.replace("--", "--no-", 1) for flag in flags))


def _assert_hidden_index_classification(root: Path, head: str) -> None:
    index = root / ".git/index"
    before = index.read_bytes()
    assert validation_scope(root, head, head) == "full"
    result = _classify(root, head, head, isolated=False)
    assert result.returncode == 0 and result.stdout.strip() == "full"
    assert index.read_bytes() == before
    invalid = _classify(root, head, "missing-head", isolated=False)
    assert invalid.returncode == 2 and "validation scope blocked" in invalid.stderr


@pytest.mark.parametrize("file_mode", ["true", "false"])
@pytest.mark.parametrize("mode", [0o755, 0o654, 0o645])
def test_worktree_executable_mode_requires_full_even_when_git_ignores_it(
    tmp_path: Path, file_mode: str, mode: int
) -> None:
    source, head = _code_checkout(tmp_path, "fixture mode baseline")
    _git(tmp_path, "config", "core.fileMode", file_mode)
    assert validation_scope(tmp_path, head, head) == "docs"
    source.chmod(mode)
    if file_mode == "false":
        assert _git(tmp_path, "diff", "--name-only") == "README.md"
    expected_state = _checkout_metadata(tmp_path)
    _assert_scope_and_metadata(tmp_path, head, "full", expected_state)
    source.chmod(0o644)
    _assert_scope_and_metadata(tmp_path, head, "docs", expected_state)


def _checkout_metadata(root: Path) -> tuple[bytes, bytes]:
    return (root / ".git/index").read_bytes(), (root / ".git/config").read_bytes()


def _assert_scope_and_metadata(root: Path, head: str, expected: str, metadata: tuple[bytes, bytes]) -> None:
    assert validation_scope(root, head, head) == expected
    result = _classify(root, head, head)
    assert result.returncode == 0 and result.stdout.strip() == expected, result.stderr
    assert _checkout_metadata(root) == metadata


def test_worktree_metadata_error_blocks_cli_and_corrected_access_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source, head = _code_checkout(tmp_path, "fixture metadata baseline")
    before = _checkout_metadata(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["validation_scope", "--base", head, "--head", head])
    _assert_metadata_error(monkeypatch, source)
    assert "validation scope blocked: fixture metadata access denied" in capsys.readouterr().err
    assert _checkout_metadata(tmp_path) == before
    assert validation_main() == 0
    assert capsys.readouterr().out.strip() == "docs"
    assert _checkout_metadata(tmp_path) == before


def _assert_metadata_error(monkeypatch: pytest.MonkeyPatch, source: Path) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", _deny_lstat(source))
        with pytest.raises(SystemExit) as blocked:
            validation_main()
        assert blocked.value.code == 2


def _deny_lstat(source: Path) -> Callable[[Path], os.stat_result]:
    original = Path.lstat

    def denied(path: Path) -> os.stat_result:
        if path == source:
            raise PermissionError("fixture metadata access denied")
        return original(path)

    return denied


@pytest.mark.parametrize("baseline_choice", ["current", "historical"])
def test_base_advanced_after_branch_creation_falls_back_to_full(tmp_path: Path, baseline_choice: str) -> None:
    base, head, advanced = _divergent_fixture(tmp_path)
    declared = advanced if baseline_choice == "current" else base
    assert validation_scope(tmp_path, declared, head) == "full"
    rejected = _classify(tmp_path, declared, head)
    assert rejected.returncode == 0 and rejected.stdout.strip() == "full", rejected.stderr
    _git(tmp_path, "-c", "commit.gpgsign=false", "merge", "--no-edit", advanced)
    rebound = _git(tmp_path, "rev-parse", "HEAD")
    index_before = (tmp_path / ".git/index").read_bytes()
    assert validation_scope(tmp_path, advanced, rebound) == "docs"
    recovered = _classify(tmp_path, advanced, rebound)
    assert recovered.returncode == 0 and recovered.stdout.strip() == "docs", recovered.stderr
    assert (tmp_path / ".git/index").read_bytes() == index_before


def _divergent_fixture(root: Path) -> tuple[str, str, str]:
    base = _repository(root)
    (root / "README.md").write_text("branch guidance\n")
    head = _commit_fixture(root, "fixture candidate")
    _git(root, "checkout", "-b", "advanced-main", base)
    (root / "runtime.py").write_text("value = 1\n")
    advanced = _commit_fixture(root, "fixture main")
    _accept_main(root, advanced)
    _git(root, "checkout", "--detach", head)
    return base, head, advanced


def test_inherited_git_selectors_do_not_mutate_or_classify_the_caller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify inherited Git selectors cannot redirect fixture writes or classification."""
    caller, fixture = tmp_path / "caller", tmp_path / "fixture"
    fixture.mkdir()
    caller_head, sentinel = _caller_fixture(caller, tmp_path)
    _inherit_git_selectors(monkeypatch, caller, sentinel)
    head = _repository(fixture)
    (fixture / "README.md").write_text("fixture guidance\n")
    assert validation_scope(fixture, head, head) == "docs"
    assert _git(caller, "rev-parse", "HEAD") == caller_head
    assert not _git(caller, "status", "--porcelain")
    assert sentinel.read_bytes() == b"caller-owned index sentinel"


def _caller_fixture(caller: Path, temporary: Path) -> tuple[str, Path]:
    caller.mkdir()
    head = _repository(caller)
    sentinel = temporary / "caller-index"
    sentinel.write_bytes(b"caller-owned index sentinel")
    return head, sentinel


def _inherit_git_selectors(monkeypatch: pytest.MonkeyPatch, caller: Path, sentinel: Path) -> None:
    for key, value in {
        "GIT_DIR": str(caller / ".git"),
        "GIT_WORK_TREE": str(caller),
        "GIT_COMMON_DIR": str(caller / ".git"),
        "GIT_INDEX_FILE": str(sentinel),
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.worktree",
        "GIT_CONFIG_VALUE_0": str(caller),
    }.items():
        monkeypatch.setenv(key, value)
