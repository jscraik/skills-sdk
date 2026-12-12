"""Actual presentation CLI acceptance, bounded request rejection and recovery."""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from skills_sdk.cli.main import main
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.validation import validate_plugin_package
from tests.installed_observed_calibration_smoke import _fixture_mapping, _fixture_present, _fixture_text

REVISION = "1" * 40


def _fixture(tmp_path: Path) -> tuple[Path, Path, dict[str, object]]:
    """Write a real local plugin and bind matching approvals to fresh capture."""
    root = _write_fixture_plugin(tmp_path)
    capture = validate_plugin_package(root, source_revision=REVISION)
    assert capture.status == "pass"
    request = _fixture_request(capture)
    path = root.parent / "request.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    return root, path, request


def _write_fixture_plugin(tmp_path: Path) -> Path:
    """Write the synthetic SVG and interface manifest."""
    root = tmp_path.resolve() / "fixture-plugin"
    (root / "assets").mkdir(parents=True)
    (root / "assets" / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>',
        encoding="utf-8",
    )
    (root / "plugin.json").write_text(json.dumps(_fixture_manifest()), encoding="utf-8")
    return root


def _fixture_manifest() -> dict[str, object]:
    """Use the same fixture image for both required icon roles."""
    icon = "./assets/icon.svg"
    return {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        "name": "fixture-plugin",
        "extensions": {"com.openai": {"interface": {"logo": icon, "composerIcon": icon}}},
    }


def _fixture_request(capture: PluginPackageValidation) -> dict[str, object]:
    """Serialize the synthetic evidence for this exact plugin capture."""
    image = next(item for item in capture.files if item.path == "assets/icon.svg")
    assert capture.candidate is not None
    candidate = capture.candidate.model_dump(mode="json")
    assert capture.manifest is not None
    return {
        "candidate": candidate,
        "mode_manifest_sha256": capture.mode_manifest_sha256,
        "image_approvals": [_image_approval(candidate, image.path, image.sha256)],
        "copy_approval": _copy_approval(candidate, _fixture_present(capture.manifest.openai_settings_sha256)),
    }


def _image_approval(candidate: dict[str, object], path: str, digest: str) -> dict[str, object]:
    """Bind all synthetic review criteria to one captured image."""
    return {
        "candidate": candidate,
        "image_path": path,
        "image_sha256": digest,
        "kind": "icon",
        **ICON_CRITERIA,
        "evidence_ref": "synthetic:icon",
        "evidence_sha256": "a" * 64,
    }


ICON_CRITERIA = {
    "professional": True,
    "rights_confirmed": True,
    "recognisable": True,
    "small_size": True,
    "light_dark": True,
    "distinctive": True,
}


def _copy_approval(candidate: dict[str, object], settings_digest: str) -> dict[str, object]:
    """Bind synthetic approval to the captured settings and plugin identity."""
    return {
        "candidate": candidate,
        "openai_settings_sha256": settings_digest,
        "accurate": True,
        "evidence_ref": "synthetic:copy",
        "evidence_sha256": "b" * 64,
    }


def _command(root: Path, request: Path) -> list[str]:
    return [
        "check-plugin-presentation",
        str(root),
        "--source-revision",
        REVISION,
        "--request",
        str(request),
        "--json",
        "--robot",
    ]


def test_actual_cli_accept_reject_recover(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, path, request = _fixture(tmp_path)
    command = _command(root, path)
    assert main(command) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == "plugin-presentation-check/v1" and result["status"] == "pass"
    assert not result["release_ready"] and not result["host_display_observed"]
    _fixture_mapping(request["copy_approval"])["accurate"] = False
    path.write_text(json.dumps(request), encoding="utf-8")
    assert main(command) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    _fixture_mapping(request["copy_approval"])["accurate"] = True
    path.write_text(json.dumps(request), encoding="utf-8")
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"


@pytest.mark.parametrize("change", ["bytes", "mode"])
def test_retained_approval_rejects_valid_source_drift_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    root, path, retained = _fixture(tmp_path)
    image = root / "assets" / "icon.svg"
    original, mode = image.read_bytes(), image.stat().st_mode
    command = _command(root, path)
    assert main(command) == 0
    capsys.readouterr()
    _mutate_valid_image(image, original, mode, change)
    _assert_drift_recovery(root, path, retained, capsys)
    _restore_image(image, original, mode)
    path.write_text(json.dumps(retained), encoding="utf-8")
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"


def _restore_image(image: Path, original: bytes, mode: int) -> None:
    """Restore captured image content and mode before reusing the original approval."""
    image.write_bytes(original)
    image.chmod(mode)


def _mutate_valid_image(image: Path, original: bytes, mode: int, change: str) -> None:
    """Change captured bytes or mode while retaining a valid source."""
    if change == "bytes":
        image.write_bytes(original.replace(b"<rect ", b'<rect fill="#000" '))
    else:
        image.chmod(mode ^ 0o100)


def _assert_drift_recovery(
    root: Path, path: Path, retained: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject the old approval and recover with the renewed binding."""
    capture = validate_plugin_package(root, source_revision=REVISION)
    assert capture.status == "pass"
    command = _command(root, path)
    assert main(command) == 2
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["findings"][0]["code"] == "plugin_presentation_binding_mismatch"
    assert blocked["candidate"] == _fixture_present(capture.candidate).model_dump(mode="json")
    path.write_text(json.dumps(_renew_approval(retained, capture)), encoding="utf-8")
    assert main(command) == 0
    recovered = json.loads(capsys.readouterr().out)
    assert not recovered["release_ready"] and not recovered["host_display_observed"]


def _renew_approval(retained: dict[str, object], capture: PluginPackageValidation) -> dict[str, object]:
    """Bind existing synthetic approvals to the new capture and matching image digests."""
    renewed = json.loads(json.dumps(retained))
    assert capture.candidate is not None
    candidate = capture.candidate.model_dump(mode="json")
    renewed["candidate"] = candidate
    renewed["mode_manifest_sha256"] = capture.mode_manifest_sha256
    renewed["copy_approval"]["candidate"] = candidate
    for approval in renewed["image_approvals"]:
        approval["candidate"] = candidate
        approval["image_sha256"] = next(item.sha256 for item in capture.files if item.path == approval["image_path"])
    return renewed


@pytest.mark.parametrize("field", ["package_id", "source_revision", "content_sha256"])
def test_padded_request_identity_is_typed_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    root, path, request = _fixture(tmp_path)
    canonical = path.read_bytes()
    candidate = _fixture_mapping(request["candidate"])
    candidate[field] = " " + _fixture_text(candidate[field]) + " "
    path.write_text(json.dumps(request), encoding="utf-8")
    assert main(_command(root, path)) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["candidate"] is None
    assert result["findings"][0]["code"] == "plugin_presentation_input_invalid"
    path.write_bytes(canonical)
    assert main(_command(root, path)) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"


@pytest.mark.parametrize("kind", ["duplicate", "malformed", "oversized", "symlink"])
def test_bad_external_request_blocks_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    root, path, request = _fixture(tmp_path)
    _invalidate_external_request(path, kind)
    command = _command(root, path)
    assert main(command) == 2
    rejected = json.loads(capsys.readouterr().out)
    assert rejected["findings"][0]["code"] == "plugin_presentation_input_invalid"
    if kind == "symlink":
        path.unlink()
    path.write_text(json.dumps(request), encoding="utf-8")
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "pass"


def _invalidate_external_request(path: Path, kind: str) -> None:
    """Supply invalid JSON, oversized input, or a nonregular request path."""
    if kind == "duplicate":
        path.write_text('{"candidate":{},"candidate":{}}', encoding="utf-8")
    elif kind == "malformed":
        path.write_text("{", encoding="utf-8")
    elif kind == "oversized":
        path.write_bytes(b" " * (1024 * 1024 + 1))
    else:
        original = path.with_name("ordinary-request.json")
        path.rename(original)
        path.symlink_to(original.name)


def _without_optional_images(monkeypatch: pytest.MonkeyPatch) -> None:
    original = builtins.__import__

    def unavailable(
        name: str,
        globals: dict[str, object] | None = None,
        locals: Mapping[str, object] | None = None,
        fromlist: Sequence[str] = (),
        level: int = 0,
    ) -> object:
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("optional images extra unavailable")
        return original(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", unavailable)


def test_help_needs_no_optional_decoder(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _without_optional_images(monkeypatch)
    for command in (["--help"], ["check-plugin-presentation", "--help"]):
        with pytest.raises(SystemExit) as stopped:
            main(command)
        assert stopped.value.code == 0
        assert "check-plugin-presentation" in capsys.readouterr().out
