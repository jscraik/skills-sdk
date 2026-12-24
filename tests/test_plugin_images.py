"""Decode bounded synthetic artwork without source paths or live rendering."""

from __future__ import annotations

import builtins
import struct
import warnings
import zlib
from collections.abc import Mapping, Sequence

import pytest
from installed_observed_calibration_smoke import _invoke_untyped_fixture

from skills_sdk.validation.plugin_images import inspect_plugin_image


def _raster(image_format: str, size: tuple[int, int] = (48, 48)) -> bytes:
    import pyvips

    return pyvips.Image.black(*size, bands=3).write_to_buffer("." + image_format.lower())


def _svg(
    attributes: str = 'width="48" height="48"', content: str = '<rect width="48" height="48" fill="#fff"/>'
) -> bytes:
    return f'<svg xmlns="http://www.w3.org/2000/svg" {attributes}>{content}</svg>'.encode()


@pytest.mark.parametrize("suffix,image_format", [("png", "PNG"), ("jpg", "JPEG"), ("jpeg", "JPEG"), ("webp", "WEBP")])
def test_raster_complete_decode_and_recovery(suffix: str, image_format: str) -> None:
    payload = _raster(image_format)
    expected = "jpeg" if image_format == "JPEG" else image_format.lower()
    assert inspect_plugin_image("never-opened." + suffix, payload) == (expected, 48.0, 48.0)
    with pytest.raises(ValueError):
        inspect_plugin_image("never-opened." + suffix, payload[: len(payload) // 2])
    assert inspect_plugin_image("never-opened." + suffix, payload) == (expected, 48.0, 48.0)


@pytest.mark.parametrize("size", [(47, 47), (48, 49), (4097, 4097)])
def test_raster_dimensions_block(size: tuple[int, int]) -> None:
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.png", _raster("PNG", size))


def test_raster_extension_and_byte_limits() -> None:
    with pytest.raises(ValueError, match="extension"):
        inspect_plugin_image("icon.jpg", _raster("PNG"))
    for path, payload in [
        ("icon.gif", b"GIF89a"),
        ("icon.png", b"not an image"),
        ("icon.png", b"x" * (5 * 1024 * 1024 + 1)),
    ]:
        with pytest.raises(ValueError):
            inspect_plugin_image(path, payload)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def test_animation_is_unsupported() -> None:
    import pyvips

    header = _chunk(b"IHDR", struct.pack(">IIBBBBB", 48, 48, 8, 0, 0, 0, 0))
    frames = _chunk(b"acTL", struct.pack(">II", 2, 0))
    for index in range(2):
        frames += _chunk(b"fcTL", struct.pack(">IIIIIHHBB", index, 48, 48, 0, 0, 1, 10, 0, 0))
        pixels = zlib.compress((bytes(1) + bytes([index * 255]) * 48) * 48)
        frames += _chunk(b"IDAT", pixels) if not index else _chunk(b"fdAT", struct.pack(">I", 2) + pixels)
    png = b"\x89PNG\r\n\x1a\n" + header + frames + _chunk(b"IEND", b"")
    first = pyvips.Image.black(48, 48, bands=3)
    webp = first.join(first.invert(), "vertical").write_to_buffer(".webp", page_height=48)
    for path, payload in [("icon.png", png), ("icon.webp", webp)]:
        with pytest.raises(ValueError):
            inspect_plugin_image(path, payload)


@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "WEBP"])
def test_missing_final_byte_is_rejected(image_format: str) -> None:
    payload = _raster(image_format)
    with pytest.raises(ValueError):
        inspect_plugin_image("icon." + image_format.lower(), payload[:-1])


def test_progressive_jpeg_accepts_standalone_tem_between_scans() -> None:
    import pyvips

    payload = pyvips.Image.black(48, 48, bands=3).write_to_buffer(".jpg", interlace=True)
    first_scan = payload.index(b"\xff\xda")
    table = payload.index(b"\xff\xc4", first_scan)
    assert table < payload.index(b"\xff\xda", first_scan + 2)
    marked = payload[:table] + b"\xff\x01" + payload[table:]
    assert inspect_plugin_image("icon.jpg", marked) == ("jpeg", 48.0, 48.0)
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.jpg", marked[:-2])


def test_complete_jpeg_accepts_padding_only_after_terminator() -> None:
    payload = _raster("JPEG")
    padding = b"\x00 \r\n\t"
    assert inspect_plugin_image("icon.jpg", payload + padding) == ("jpeg", 48.0, 48.0)
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.jpg", payload[:-2] + padding)


def test_jpeg_ignores_embedded_thumbnail_but_rejects_second_stream() -> None:
    payload = _raster("JPEG")
    metadata = b"\xff\xef" + struct.pack(">H", len(payload) + 2) + payload
    assert inspect_plugin_image("icon.jpg", payload[:2] + metadata + payload[2:]) == ("jpeg", 48.0, 48.0)
    for suffix in (payload, b"extra\xff\xd9"):
        with pytest.raises(ValueError):
            inspect_plugin_image("icon.jpg", payload + suffix)


def test_webp_rejects_extra_frame_or_incomplete_chunk() -> None:
    payload = _raster("WEBP")
    for suffix in (payload[12:], b"ANMF\x00\x00\x00\x00", b"EXIF\x02\x00\x00\x00x"):
        combined = b"RIFF" + struct.pack("<I", len(payload) + len(suffix) - 8) + payload[8:] + suffix
        with pytest.raises(ValueError):
            inspect_plugin_image("icon.webp", combined)


def test_missing_webp_loader_is_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyvips

    payload = _raster("WEBP")
    with monkeypatch.context() as settings:
        settings.setattr(pyvips.Image, "webpload_buffer", None)
        with pytest.raises(ImportError):
            inspect_plugin_image("icon.webp", payload)
    assert inspect_plugin_image("icon.webp", payload) == ("webp", 48.0, 48.0)


@pytest.mark.parametrize(
    "tag,header", [(b"zTXt", b"note\0\0"), (b"iTXt", b"note\0\1\0\0\0"), (b"iCCP", b"profile\0\0")]
)
def test_png_metadata_limit_precedes_native_decode(monkeypatch: pytest.MonkeyPatch, tag: bytes, header: bytes) -> None:
    from skills_sdk.validation import plugin_images

    payload = _raster("PNG")
    monkeypatch.setattr(plugin_images, "_PNG_CHUNK_LIMIT", 16)
    chunk = _chunk(tag, header + zlib.compress(b"a" * 17))
    with pytest.raises(ValueError, match="metadata"):
        plugin_images._check_png(payload[:33] + chunk + payload[33:])


def test_png_metadata_budget_spans_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyvips

    from skills_sdk.validation import plugin_images

    payload = pyvips.Image.black(48, 48).write_to_buffer(".png", strip=True)
    monkeypatch.setattr(plugin_images, "_PNG_METADATA_LIMIT", 10)
    note = _chunk(b"zTXt", b"note\0\0" + zlib.compress(b"hello"))
    valid = payload[:33] + note * 2 + payload[33:]
    assert inspect_plugin_image("icon.png", valid) == ("png", 48.0, 48.0)
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.png", payload[:33] + note * 3 + payload[33:])
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.png", payload[:33] + _chunk(b"zTXt", b"note\0\0bad") + payload[33:])


def test_png_checksum_is_required() -> None:
    payload = _raster("PNG")
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.png", payload[:-1] + bytes([payload[-1] ^ 1]))


def _without_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    original = builtins.__import__

    def missing(
        name: str,
        globals: dict[str, object] | None = None,
        locals: Mapping[str, object] | None = None,
        fromlist: Sequence[str] = (),
        level: int = 0,
    ) -> object:
        if name == "pyvips":
            raise ImportError("optional image decoder unavailable")
        return original(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", missing)


def test_missing_optional_decoder_is_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _without_decoder(monkeypatch)
    with pytest.raises(ImportError):
        inspect_plugin_image("icon.png", b"synthetic")
    assert inspect_plugin_image("icon.svg", _svg()) == ("svg", 48.0, 48.0)


def test_decode_forces_pixels_and_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyvips

    payload = _raster("JPEG")

    def failed_decode(image: pyvips.Image) -> bytes:
        raise pyvips.Error("incomplete pixel data")

    with monkeypatch.context() as settings:
        settings.setattr(pyvips.Image, "write_to_memory", failed_decode)
        with pytest.raises(ValueError):
            inspect_plugin_image("icon.jpg", payload)
    assert inspect_plugin_image("icon.jpg", payload) == ("jpeg", 48.0, 48.0)


def test_caller_warning_as_error_is_typed_and_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyvips

    def warned(image: pyvips.Image) -> bytes:
        warnings.warn("synthetic caller warning", RuntimeWarning, stacklevel=1)
        return b""

    payload = _raster("PNG")
    with monkeypatch.context() as settings:
        settings.setattr(pyvips.Image, "write_to_memory", warned)
        _assert_decode_warning_blocks(payload, RuntimeWarning)
    assert inspect_plugin_image("icon.png", payload) == ("png", 48.0, 48.0)


def _assert_decode_warning_blocks(payload: bytes, warning: type[Warning]) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", warning)
        with pytest.raises(ValueError, match="complete static image decoding"):
            inspect_plugin_image("icon.png", payload)


@pytest.mark.parametrize(
    "attributes", ['width="48px" height="48px"', 'viewBox="0 0 48 48"', 'width="64" height="64" viewBox="0 0 24 24"']
)
def test_static_svg_acceptance(attributes: str) -> None:
    result = inspect_plugin_image("icon.svg", _svg(attributes))
    assert result[0] == "svg" and result[1] == result[2] and result[1] >= 48


@pytest.mark.parametrize(
    "content",
    [
        "<script>unsafe()</script>",
        '<rect onload="unsafe()"/>',
        "<foreignObject/>",
        '<image href="https://example.invalid/image"/>',
        '<use href="#shape"/>',
        "<style>rect {fill:url(https://example.invalid)}</style>",
        '<rect fill="url(#shape)"/>',
        '<animate attributeName="x"/>',
        '<g xmlns="http://other.invalid"/>',
        '<rect style="fill:red"/>',
        "<filter/>",
    ],
)
def test_svg_rejects_active_external_and_complex_content(content: str) -> None:
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.svg", _svg(content=content))
    assert inspect_plugin_image("icon.svg", _svg()) == ("svg", 48.0, 48.0)


@pytest.mark.parametrize(
    "attributes",
    [
        "",
        'width="48"',
        'width="48" height="49"',
        'width="47" height="47"',
        'width="NaN" height="NaN"',
        'viewBox="0 0 48 49"',
        'viewBox="0 0 1e999 1e999"',
        'width="48" height="48" viewBox="0 0 48 49"',
    ],
)
def test_svg_dimensions_reject(attributes: str) -> None:
    with pytest.raises(ValueError):
        inspect_plugin_image("icon.svg", _svg(attributes))


def test_svg_parser_and_structural_bounds() -> None:
    for payload in [
        b"\xff",
        b"<svg/>",
        b'<!DOCTYPE svg [<!ENTITY x "expanded">]>' + _svg(),
        b'<?unsafe external="https://example.invalid"?>' + _svg(),
        _svg(content="<g>" * 33 + "</g>" * 33),
        _svg(content="<rect/>" * 2049),
        _svg()[:-4],
    ]:
        with pytest.raises(ValueError):
            inspect_plugin_image("icon.svg", payload)
    assert inspect_plugin_image("icon.svg", _svg()) == ("svg", 48.0, 48.0)


@pytest.mark.parametrize("image_format,suffix", [("PNG", "png"), ("JPEG", "jpg"), ("WEBP", "webp")])
def test_landscape_screenshots_decode_reject_corruption_and_recover(image_format: str, suffix: str) -> None:
    payload = _raster(image_format, (96, 48))
    expected_format = "jpeg" if image_format == "JPEG" else image_format.lower()
    path = "screenshot." + suffix
    assert inspect_plugin_image(path, payload, kind="screenshot") == (expected_format, 96.0, 48.0)
    with pytest.raises(ValueError):
        inspect_plugin_image(path, payload)
    with pytest.raises(ValueError):
        inspect_plugin_image(path, payload[: len(payload) // 2], kind="screenshot")
    assert inspect_plugin_image(path, payload, kind="screenshot") == (expected_format, 96.0, 48.0)


def test_screenshot_profile_bounds_and_svg_rejection() -> None:
    assert inspect_plugin_image("tiny.png", _raster("PNG", (1, 2)), kind="screenshot") == ("png", 1.0, 2.0)
    assert inspect_plugin_image("wide.png", _raster("PNG", (4096, 1)), kind="screenshot") == ("png", 4096.0, 1.0)
    for size in ((4097, 1), (1, 4097)):
        with pytest.raises(ValueError):
            inspect_plugin_image("large.png", _raster("PNG", size), kind="screenshot")
    with pytest.raises(ValueError, match="SVG screenshots"):
        inspect_plugin_image("screenshot.svg", _svg(), kind="screenshot")


def test_screenshot_missing_decoder_is_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _without_decoder(monkeypatch)
    with pytest.raises(ImportError):
        inspect_plugin_image("screenshot.png", b"synthetic", kind="screenshot")


@pytest.mark.parametrize("kind", ["other", "", None, True, 1])
def test_invalid_kind_rejected(kind: object) -> None:
    with pytest.raises(ValueError, match="inspection kind"):
        _invoke_untyped_fixture(inspect_plugin_image, "icon.svg", _svg(), kind=kind)
