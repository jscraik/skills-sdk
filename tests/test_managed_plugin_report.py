"""Exercise the authoring report without modifying or running candidate content."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from test_plugin_build import REVISION, _snapshot

from scripts import managed_plugin_report as report
from skills_sdk.cli.main import _read_intake_context, main
from skills_sdk.host import managed_checklist, managed_report
from skills_sdk.validation.developer_metadata import DeveloperProfile
from skills_sdk.validation.plugin_capture import capture_plugin_source

AUTHORING = Path(__file__).resolve().parents[1] / "plugins" / "skills-sdk-authoring"
PROFILE = DeveloperProfile("Jamie Scott Craik", "jscraik@brainwav.io", "https://jscraik.com", "Developer Tools")
EXPECTED = managed_report.Expectations(PROFILE, _read_intake_context)
ARGS = [
    "--source-revision",
    REVISION,
    "--author",
    PROFILE.name,
    "--email",
    PROFILE.email,
    "--url",
    PROFILE.url,
    "--category",
    "Developer Tools",
]


def test_cli_matches_checkout_report(capsys: pytest.CaptureFixture[str]) -> None:
    args = [str(AUTHORING), *ARGS]
    assert report.main(args) == 0
    original = capsys.readouterr().out
    assert main(["check-managed-plugin", *args, "--json", "--robot"]) == 0
    assert capsys.readouterr().out == original


def test_invalid_revision_is_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["check-managed-plugin", str(AUTHORING), *ARGS, "--source-revision", "HEAD"])
    assert exit_info.value.code == 2
    assert not capsys.readouterr().out


def test_authoring_snapshot(tmp_path: Path) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "authoring")
    before = _snapshot(root)
    result = managed_report.inspect(root, REVISION, EXPECTED)
    assert result["status"] == "pass", result
    assert before == _snapshot(root)


def test_managed_inspection_ignores_root_git_metadata(tmp_path: Path) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "checkout")
    delivered = shutil.copytree(AUTHORING, tmp_path / "delivered")
    expected = managed_report.inspect(root, REVISION, EXPECTED, delivered)
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (delivered / ".git").write_text("gitdir: elsewhere\n")
    assert expected["status"] == "pass"
    assert managed_report.inspect(root, REVISION, EXPECTED, delivered) == expected
    with pytest.raises(ValueError, match="unsafe plugin resource"):
        capture_plugin_source(root)


def test_missing_coverage_blocks_an_empty_findings_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(managed_checklist, "check_rows", lambda root: {2: [], 8: [], 9: [], 10: []})
    assert managed_report.inspect(AUTHORING, REVISION, EXPECTED)["status"] == "blocked"


def test_authoring_report(capsys: pytest.CaptureFixture[str]) -> None:
    assert report.main([str(AUTHORING), *ARGS]) == 0
    output = capsys.readouterr()
    assert not output.err
    data = json.loads(output.out)
    assert data["candidate"]["source_revision"] == REVISION
    assert sorted(map(int, data["mechanical"])) == [1, 2, 3, 4, 8, 9, 10, 11]
    assert data["mechanical"]["4"] == {"skills/author-managed-plugin": []}
    assert sorted(map(int, data["outstanding"])) == [5, 6, 7, 8, 9, 11]
    assert not data["staging_ready"]
    ref = "skills/author-managed-plugin/references/findings.md"
    assert data["reference_words"] == {ref: len((AUTHORING / ref).read_text().split())}


def test_inspect_rejects_parent_traversal() -> None:
    with pytest.raises(ValueError, match="unsafe plugin path"):
        managed_report.inspect(AUTHORING / ".." / AUTHORING.name, REVISION, EXPECTED)


def test_reference_words_stream_across_boundaries(tmp_path: Path) -> None:
    refs = tmp_path / "skills" / "sample" / "references"
    refs.mkdir(parents=True)
    (refs / "empty").write_bytes(b"")
    (refs / "binary").write_bytes(b"word " * 15000 + b"\xff")
    (refs / "text").write_text("a" * 131073 + "\u2003two\r\nthree\t" + "aa " * 50000, encoding="utf-8")
    assert managed_report._reference_sizes(tmp_path) == {
        "skills/sample/references/empty": 0,
        "skills/sample/references/binary": None,
        "skills/sample/references/text": 50003,
    }


def test_bad_manifest_preserves_independent_findings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "broken")
    (root / "plugin.json").write_text("[]")
    (root / "tests").mkdir()
    assert report.main([str(root), *ARGS]) == 2
    rows = json.loads(capsys.readouterr().out)["mechanical"]
    assert rows["1"]["errors"][0]["code"] == "manifest_unreadable"
    assert "2" not in rows and "3" not in rows
    assert rows["8"][0]["code"] == "maintenance_file_in_payload"
    assert rows["9"][0]["code"] == "licence_missing"


def test_metadata_mismatch_does_not_disclose_expected_values(capsys: pytest.CaptureFixture[str]) -> None:
    assert report.main([str(AUTHORING), *ARGS, "--author", "different-author"]) == 2
    output = capsys.readouterr().out
    assert "different-author" not in output
    rows = json.loads(output)["mechanical"]
    assert rows["3"] and rows["4"]["skills/author-managed-plugin"]


@pytest.mark.parametrize("resource", ["symlink", "nested-git"])
def test_unsafe_capture_has_no_coverage(tmp_path: Path, capsys: pytest.CaptureFixture[str], resource: str) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "unsafe")
    if resource == "symlink":
        (root / "outside").symlink_to(AUTHORING)
    else:
        (root / "skills" / ".git").mkdir()
    assert report.main([str(root), *ARGS]) == 2
    assert json.loads(capsys.readouterr().out)["mechanical"] == {}


def test_delivery_includes_empty_directories(tmp_path: Path) -> None:
    delivered = shutil.copytree(AUTHORING, tmp_path / "delivered")
    invalid = delivered / "mcp.json"
    invalid.mkdir()
    report = managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered)
    assert report["status"] == "blocked"
    assert report["delivery"] == {"matches": False, "missing": [], "unexpected": ["mcp.json"], "changed": []}
    invalid.rmdir()
    assert managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered)["status"] == "pass"


def test_delivery_detects_directory_mode_drift(tmp_path: Path) -> None:
    delivered = shutil.copytree(AUTHORING, tmp_path / "delivered")
    path = "skills/author-managed-plugin"
    directory = delivered / path
    original = directory.stat().st_mode & 0o777
    directory.chmod(original ^ 0o040)
    observed = managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered)
    assert observed["status"] == "blocked"
    assert observed["delivery"] == {"matches": False, "missing": [], "unexpected": [], "changed": [path]}
    directory.chmod(original)
    assert managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered)["status"] == "pass"


def test_delivered_copy_detects_incomplete_and_stale_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    copy = shutil.copytree(AUTHORING, tmp_path / "installed")
    args = [str(AUTHORING), *ARGS, "--delivered-root", str(copy)]
    assert report.main(args) == 0
    assert json.loads(capsys.readouterr().out)["delivery"]["matches"]
    reference = "skills/author-managed-plugin/references/findings.md"
    (copy / reference).unlink()
    (copy / "plugin.json").write_text("{}")
    (copy / "stale").touch()
    assert report.main(args) == 2
    delivery = json.loads(capsys.readouterr().out)["delivery"]
    assert delivery == {"matches": False, "missing": [reference], "unexpected": ["stale"], "changed": ["plugin.json"]}


def test_changed_candidate_discards_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "changing")
    (root / ".git").mkdir()
    original = managed_report._reference_sizes

    def change(snapshot: Path) -> dict[str, int | None]:
        (root / "README.md").write_text("updated")
        return original(snapshot)

    monkeypatch.setattr(managed_report, "_reference_sizes", change)
    result = managed_report.inspect(root, REVISION, EXPECTED)
    assert result == {"status": "blocked", "error": "source_changed", "mechanical": {}}
