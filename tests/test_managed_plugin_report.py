"""Exercise the authoring report without modifying or running candidate content."""

from __future__ import annotations

import json
import re
import shlex
import shutil
from pathlib import Path

import pytest
from test_plugin_build import REVISION, _snapshot

from scripts.check_checklist_parity import SKILL, SOP
from skills_sdk.cli.main import _read_intake_context, main
from skills_sdk.core.schema_registry import SchemaRegistry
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


@pytest.mark.parametrize("guide", [SOP, SKILL], ids=["sop-03", "authoring-skill"])
def test_documented_inspection_command(guide: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commands = re.findall(r"`skills-sdk (check-managed-plugin [^`]+)`", guide.read_text(encoding="utf-8"))
    assert len(commands) == 1
    values = dict(zip(("SHA", "NAME", "EMAIL", "URL", "CATEGORY"), ARGS[1::2], strict=True))
    values["ROOT"] = str(AUTHORING)
    args = [values.get(token, token) for token in shlex.split(commands[0])]
    assert args == ["check-managed-plugin", str(AUTHORING), *ARGS, "--json", "--robot"]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "pass" and not report["staging_ready"]


def test_cli_matches_typed_inspection(capsys: pytest.CaptureFixture[str]) -> None:
    expected = managed_report.inspect(AUTHORING, REVISION, EXPECTED)
    args = ["check-managed-plugin", str(AUTHORING), *ARGS]
    assert main(args) == 0
    original = capsys.readouterr().out
    assert json.loads(original) == expected.payload()
    assert main([*args, "--json", "--robot"]) == 0
    assert capsys.readouterr().out == original


def test_invalid_revision_is_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["check-managed-plugin", str(AUTHORING), *ARGS, "--source-revision", "HEAD"])
    assert exit_info.value.code == 2
    assert not capsys.readouterr().out


def test_supplied_reader_cannot_replace_captured_metadata(tmp_path: Path) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "copy")
    (root / "plugin.json").write_text((root / "plugin.json").read_text().replace(PROFILE.name, "Wrong Author"))

    def other_copy(path: Path) -> bytes:
        return (AUTHORING / path.name).read_bytes() if path.name == "plugin.json" else path.read_bytes()

    result = managed_report.inspect(root, REVISION, managed_report.Expectations(PROFILE, other_copy))
    assert result.root.status == "blocked"
    assert json.loads(result.model_dump_json(by_alias=True))["mechanical"]["3"][0]["code"] == "unreadable"


def test_reader_cannot_leave_a_changed_private_copy(tmp_path: Path) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "checkout")

    def change_copy(path: Path) -> bytes:
        if path.name == "plugin.json":
            assert path.parent != root
            (path.parent / "late").mkdir()
        return path.read_bytes()

    report = managed_report.inspect(root, REVISION, managed_report.Expectations(PROFILE, change_copy))
    assert report.root.status == "blocked"
    assert report.payload()["error"] == "source_changed"
    assert report.payload()["mechanical"] == {}
    assert not (root / "late").exists()
    assert managed_report.inspect(root, REVISION, EXPECTED).root.status == "pass"


def test_authoring_snapshot(tmp_path: Path) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "authoring")
    before = _snapshot(root)
    result = managed_report.inspect(root, REVISION, EXPECTED)
    assert result.root.status == "pass", result
    assert before == _snapshot(root)


def test_managed_inspection_ignores_root_git_metadata(tmp_path: Path) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "checkout")
    delivered = shutil.copytree(AUTHORING, tmp_path / "delivered")
    expected = managed_report.inspect(root, REVISION, EXPECTED, delivered)
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (delivered / ".git").write_text("gitdir: elsewhere\n")
    assert expected.root.status == "pass"
    assert managed_report.inspect(root, REVISION, EXPECTED, delivered) == expected
    with pytest.raises(ValueError, match="unsafe plugin resource"):
        capture_plugin_source(root)


def test_missing_coverage_blocks_an_empty_findings_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(managed_checklist, "check_rows", lambda root: {2: [], 8: [], 9: [], 10: []})
    assert managed_report.inspect(AUTHORING, REVISION, EXPECTED).root.status == "blocked"


def test_authoring_report(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS]) == 0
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
    result = managed_report.inspect(AUTHORING / ".." / AUTHORING.name, REVISION, EXPECTED)
    assert result.root.status == "blocked"
    assert result.payload()["error"] == "invalid_profile_or_unsafe_capture"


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
    assert main(["check-managed-plugin", str(root), *ARGS]) == 2
    rows = json.loads(capsys.readouterr().out)["mechanical"]
    assert rows["1"]["errors"][0]["code"] == "manifest_unreadable"
    assert "2" not in rows and "3" not in rows
    assert rows["8"][0]["code"] == "maintenance_file_in_payload"
    assert rows["9"][0]["code"] == "licence_missing"


def test_metadata_mismatch_does_not_disclose_expected_values(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-managed-plugin", str(AUTHORING), *ARGS, "--author", "different-author"]) == 2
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
    assert main(["check-managed-plugin", str(root), *ARGS]) == 2
    assert json.loads(capsys.readouterr().out)["mechanical"] == {}


def test_source_cannot_supply_its_own_delivery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    source = shutil.copytree(AUTHORING, tmp_path / "checkout")
    monkeypatch.chdir(tmp_path)
    args = ["check-managed-plugin", "checkout", *ARGS, "--delivered-root"]
    assert main([*args, str(source)]) == 2
    report = json.loads(capsys.readouterr().out)
    SchemaRegistry().validate("managed-plugin-report.v1", report)
    assert report["status"] == "blocked" and report["mechanical"]["1"]["status"] == "pass"
    assert report["delivery"] == {"matches": False, "error": "delivered_copy_is_source"}
    copy = shutil.copytree(source, tmp_path / "copy")
    assert main([*args, str(copy)]) == 0
    assert json.loads(capsys.readouterr().out)["delivery"]["matches"] is True


def test_delivery_includes_empty_directories(tmp_path: Path) -> None:
    delivered = shutil.copytree(AUTHORING, tmp_path / "delivered")
    invalid = delivered / "mcp.json"
    invalid.mkdir()
    report = managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered)
    assert report.root.status == "blocked"
    assert report.payload()["delivery"] == {"matches": False, "missing": [], "unexpected": ["mcp.json"], "changed": []}
    invalid.rmdir()
    assert managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered).root.status == "pass"


def test_delivery_detects_directory_mode_drift(tmp_path: Path) -> None:
    delivered = shutil.copytree(AUTHORING, tmp_path / "delivered")
    path = "skills/author-managed-plugin"
    directory = delivered / path
    original = directory.stat().st_mode & 0o777
    directory.chmod(original ^ 0o040)
    observed = managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered)
    assert observed.root.status == "blocked"
    assert observed.payload()["delivery"] == {"matches": False, "missing": [], "unexpected": [], "changed": [path]}
    directory.chmod(original)
    assert managed_report.inspect(AUTHORING, REVISION, EXPECTED, delivered).root.status == "pass"


def test_delivered_copy_detects_incomplete_and_stale_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    copy = shutil.copytree(AUTHORING, tmp_path / "installed")
    args = [str(AUTHORING), *ARGS, "--delivered-root", str(copy)]
    assert main(["check-managed-plugin", *args]) == 0
    assert json.loads(capsys.readouterr().out)["delivery"]["matches"]
    reference = "skills/author-managed-plugin/references/findings.md"
    (copy / reference).unlink()
    (copy / "plugin.json").write_text("{}")
    (copy / "stale").touch()
    assert main(["check-managed-plugin", *args]) == 2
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
    assert result.root.status == "blocked"
    assert result.payload()["error"] == "source_changed"
    assert result.payload()["mechanical"] == {}


def test_delivery_compares_root_permissions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "plugin")
    copy = shutil.copytree(root, tmp_path / "delivery")
    args = ["check-managed-plugin", str(root), *ARGS, "--delivered-root", str(copy)]
    root.chmod(0o755)
    copy.chmod(0o700)
    assert main(args) == 2
    report = json.loads(capsys.readouterr().out)
    SchemaRegistry().validate("managed-plugin-report.v1", report)
    paths: dict[str, list[str]] = {"changed": [], "missing": [], "unexpected": []}
    assert report["delivery"] == {"matches": False, "root_mode_changed": True, **paths}
    copy.chmod(0o755)
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["delivery"]["matches"]


@pytest.mark.parametrize("relative", [".", "skills"])
def test_reader_cannot_change_private_directory_modes(tmp_path: Path, relative: str) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "source")
    original = (root / relative).stat().st_mode

    def change_mode(path: Path) -> bytes:
        if path.name == "plugin.json":
            directory = path.parent / relative
            directory.chmod(directory.stat().st_mode ^ 0o040)
        return path.read_bytes()

    report = managed_report.inspect(root, REVISION, managed_report.Expectations(PROFILE, change_mode))
    assert report.root.status == "blocked" and report.payload()["error"] == "source_changed"
    assert (root / relative).stat().st_mode == original
    assert managed_report.inspect(root, REVISION, EXPECTED).root.status == "pass"


def test_managed_output_omits_unknown_manifest_keys(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "plugin")
    manifest = root / "plugin.json"
    fields = json.loads(manifest.read_bytes())
    fields["extra=private-field-marker"] = "private-value-marker"
    manifest.write_text(json.dumps(fields), encoding="utf-8")
    assert main(["check-managed-plugin", str(root), *ARGS]) == 0
    output = capsys.readouterr()
    assert "private-" not in output.out + output.err
    payload = json.loads(output.out)
    assert payload == managed_report.inspect(root, REVISION, EXPECTED).payload()
    warnings = payload["mechanical"]["1"]["findings"]
    assert any(item["code"] == "plugin_unknown_fields_ignored" for item in warnings)
    SchemaRegistry().validate("managed-plugin-report.v1", payload)


@pytest.mark.parametrize("location", ["delivery", "reference", "category"])
def test_report_withholds_sensitive_paths(tmp_path: Path, capsys: pytest.CaptureFixture[str], location: str) -> None:
    root = shutil.copytree(AUTHORING, tmp_path / "plugin")
    marker = "api_key=synthetic-marker"
    extra = _sensitive_path(root, location, marker)
    assert main(["check-managed-plugin", str(root), *ARGS, *extra]) == 2
    output = capsys.readouterr()
    assert marker not in output.out + output.err
    report = json.loads(output.out)
    assert report["error"] == "invalid_profile_or_unsafe_capture" and report["mechanical"] == {}
    SchemaRegistry().validate("managed-plugin-report.v1", report)


def _sensitive_path(root: Path, location: str, marker: str) -> list[str]:
    if location == "delivery":
        copy = shutil.copytree(root, root.parent / "copy")
        (copy / marker).touch()
        return ["--delivered-root", str(copy)]
    if location == "reference":
        (root / "skills/author-managed-plugin/references" / marker).touch()
        return []
    return ["--skill-category", f"skills/{marker}", "Developer Tools"]
