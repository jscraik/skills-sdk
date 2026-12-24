"""Installed public presentation proof with and without the images extra."""

from __future__ import annotations

import argparse
import importlib.util
import json
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

from installed_observed_calibration_smoke import _fixture_present

REVISION = "1" * 40
RECEIPT_SCHEMA = "plugin-presentation-check.v1"

ICON_APPROVAL_CHECKS = {
    "professional": True,
    "rights_confirmed": True,
    "recognisable": True,
    "small_size": True,
    "light_dark": True,
    "distinctive": True,
}


def _png() -> bytes:
    """Build a tiny static fixture using only standard-library codecs."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 48, 48, 8, 2, 0, 0, 0)
    pixels = (b"\0" + b"\xff" * (48 * 3)) * 48
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def _request(root: Path, image_path: str) -> dict[str, object]:
    """Bind synthetic image and copy approvals to a fresh plugin capture."""
    from skills_sdk.validation import validate_plugin_package

    capture = validate_plugin_package(root, source_revision=REVISION)
    assert capture.status == "pass"
    assert capture.candidate is not None
    candidate = capture.candidate.model_dump(mode="json")
    image = next(item for item in capture.files if item.path == image_path)
    return {
        "candidate": candidate,
        "mode_manifest_sha256": capture.mode_manifest_sha256,
        "image_approvals": [_image_approval(candidate, image_path, image.sha256)],
        "copy_approval": _copy_approval(candidate, _fixture_present(capture.manifest).openai_settings_sha256),
    }


def _image_approval(candidate: dict[str, object], path: str, sha256: str) -> dict[str, object]:
    """Record synthetic assertions about the captured icon."""
    return {
        "candidate": candidate,
        "image_path": path,
        "image_sha256": sha256,
        "kind": "icon",
        **ICON_APPROVAL_CHECKS,
        "evidence_ref": "synthetic:icon",
        "evidence_sha256": "a" * 64,
    }


def _copy_approval(candidate: dict[str, object], settings_sha256: str | None) -> dict[str, object]:
    """Bind the copy approval to its exact retained settings digest."""
    return {
        "candidate": candidate,
        "openai_settings_sha256": settings_sha256,
        "accurate": True,
        "evidence_ref": "synthetic:copy",
        "evidence_sha256": "b" * 64,
    }


def _check(
    root: Path,
    path: str,
    expected: str,
    blocker: str | None = None,
    *,
    retained_request: dict[str, object] | None = None,
) -> None:
    """Compare installed API and CLI decisions with packaged schema proof."""
    request = retained_request if retained_request is not None else _request(root, path)
    _check_api(root, request, expected, blocker)
    _check_cli(root, request, expected, blocker)


def _check_api(root: Path, request: dict[str, object], expected: str, blocker: str | None) -> None:
    """Validate the API result and reject a forged release-authority claim."""
    from skills_sdk.core.schema_registry import SchemaRegistry
    from skills_sdk.validation import check_plugin_presentation

    result = check_plugin_presentation(root, source_revision=REVISION, request=request)
    assert result.status == expected, result.model_dump(mode="json")
    if blocker is not None:
        assert result.findings[0].code == blocker
    SchemaRegistry().validate(RECEIPT_SCHEMA, result.model_dump(mode="json"))
    _reject_forged_authority(result.model_dump(mode="json"))


def _reject_forged_authority(payload: dict[str, object]) -> None:
    """Ensure the packaged schema rejects a forged release claim."""
    from skills_sdk.core.errors import ContractError
    from skills_sdk.core.schema_registry import SchemaRegistry

    try:
        SchemaRegistry().validate(RECEIPT_SCHEMA, {**payload, "release_ready": True})
    except ContractError:
        return
    raise AssertionError("schema accepted forged release authority")


def _check_cli(root: Path, request: dict[str, object], expected: str, blocker: str | None) -> None:
    """Verify the installed CLI reports matching findings and no authority."""
    request_path = root.parent / "request.json"
    request_path.write_text(json.dumps(request), encoding="utf-8")
    invocation = _cli_command(root, request_path)
    completed = subprocess.run(invocation, cwd=root.parent, capture_output=True, text=True, check=False)
    assert completed.returncode == (0 if expected == "pass" else 2), completed.stderr + completed.stdout
    output = json.loads(completed.stdout)
    assert output["status"] == expected and not output["release_ready"] and not output["host_display_observed"]
    if blocker is not None:
        assert output["findings"][0]["code"] == blocker


def _cli_command(root: Path, request: Path) -> list[str]:
    """Build the installed presentation validation command."""
    base = [sys.executable, "-m", "skills_sdk.cli.main", "check-plugin-presentation", str(root)]
    return [*base, "--source-revision", REVISION, "--request", str(request), "--json", "--robot"]


def _retained_approval_drift(root: Path, path: str) -> None:
    """Prove that changed bytes or modes require renewed synthetic approval."""
    image = root / path
    original, mode = image.read_bytes(), image.stat().st_mode
    retained = _request(root, path)
    _check(root, path, "pass", retained_request=retained)
    _check_changed_bytes(root, path, original, retained)
    _check_changed_mode(root, path, mode, retained)


def _check_changed_bytes(root: Path, path: str, original: bytes, retained: dict[str, object]) -> None:
    """Reject stale approval for changed icon bytes and recover on restoration."""
    image = root / path
    image.write_bytes(original.replace(b"<rect ", b'<rect fill="#000" '))
    _check(root, path, "blocked", "plugin_presentation_binding_mismatch", retained_request=retained)
    _check(root, path, "pass")
    image.write_bytes(original)
    _check(root, path, "pass", retained_request=retained)


def _check_changed_mode(root: Path, path: str, mode: int, retained: dict[str, object]) -> None:
    """Reject stale approval for a changed executable mode and recover on restoration."""
    image = root / path
    image.chmod(mode ^ 0o100)
    _check(root, path, "blocked", "plugin_presentation_binding_mismatch", retained_request=retained)
    _check(root, path, "pass")
    image.chmod(mode)
    _check(root, path, "pass", retained_request=retained)


def _manifest(root: Path, image: str, *, screenshot: bool = False) -> None:
    interface: dict[str, object] = {"logo": "./" + image, "composerIcon": "./" + image}
    if screenshot:
        interface["screenshots"] = ["./" + image]
    (root / "plugin.json").write_text(
        json.dumps(
            {
                "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "presentation-fixture",
                "extensions": {"com.openai": {"interface": interface}},
            }
        ),
        encoding="utf-8",
    )


def main() -> int:
    """Run from an installed wheel without repository fixtures or sibling code."""
    import skills_sdk

    arguments = _parse_arguments()
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    assert (importlib.util.find_spec("pyvips") is None) == arguments.without_images
    with TemporaryDirectory(prefix="sdk-installed-presentation-") as directory:
        root = Path(directory).resolve() / "plugin"
        _create_source(root)
        _check_svg(root)
        _check_raster(root, without_images=arguments.without_images)
        _check_cli_help(root)
    print("installed presentation public API/schema/CLI: pass")
    return 0


def _parse_arguments() -> argparse.Namespace:
    """Require an explicit test expectation for the optional images extra."""
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--without-images", action="store_true")
    modes.add_argument("--with-images", action="store_true")
    return parser.parse_args()


def _create_source(root: Path) -> None:
    """Create the standalone synthetic local plugin and icon directory."""
    (root / "assets").mkdir(parents=True)
    skill = root / "skills" / "presentation-fixture"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: presentation-fixture\ndescription: Summarise supplied fixture notes.\n---\n"
        "# Presentation fixture\n\nUse only the supplied notes and report missing evidence.\n",
        encoding="utf-8",
    )


def _check_svg(root: Path) -> None:
    """Prove SVG icon acceptance, stale approval rejection and screenshot recovery."""
    svg = "assets/icon.svg"
    (root / svg).write_bytes(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>'
    )
    _manifest(root, svg)
    _check(root, svg, "pass")
    _retained_approval_drift(root, svg)
    _manifest(root, svg, screenshot=True)
    _check(root, svg, "blocked", "plugin_presentation_images_invalid")
    _manifest(root, svg)
    _check(root, svg, "pass")


def _check_raster(root: Path, *, without_images: bool) -> None:
    """Check decoder absence or exercise valid, truncated, and restored PNGs."""
    raster = "assets/icon.png"
    image = _png()
    (root / raster).write_bytes(image)
    _manifest(root, raster, screenshot=True)
    if without_images:
        _check(root, raster, "blocked", "image_decoder_unavailable")
        return
    _check(root, raster, "pass")
    (root / raster).write_bytes(image[: len(image) // 2])
    _check(root, raster, "blocked", "plugin_presentation_images_invalid")
    (root / raster).write_bytes(image)
    _check(root, raster, "pass")


def _check_cli_help(root: Path) -> None:
    """Require installed command discovery in the CLI help output."""
    help_result = subprocess.run(
        [sys.executable, "-m", "skills_sdk.cli.main", "--help"],
        cwd=root.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_result.returncode == 0 and "check-plugin-presentation" in help_result.stdout


if __name__ == "__main__":
    raise SystemExit(main())
