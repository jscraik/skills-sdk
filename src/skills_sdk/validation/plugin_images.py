"""Bounded static icon and raster screenshot inspection, never opening paths.

SVG support intentionally excludes gradients, filters, linked resources, CSS,
fonts, text rendering, animation and embedded content. Static geometry with
plain colours is accepted; broader valid SVG requires a separate safe route.
Square icon limits remain separate from the non-square raster screenshot profile.
SVG screenshots are unsupported because this service never renders SVG.
"""

from __future__ import annotations

import io
import math
import re
import xml.etree.ElementTree as ET
import zlib
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal

from skills_sdk.models.plugin_presentation import PresentationFormat

if TYPE_CHECKING:
    import pyvips

MAX_IMAGE_BYTES = 5 * 1024 * 1024
_NAMESPACE = "http://www.w3.org/2000/svg"
_EXTENSIONS: dict[str, PresentationFormat] = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".svg": "svg",
}
_TAGS = frozenset({"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "title", "desc"})
_ATTRIBUTES = frozenset(
    {
        "width",
        "height",
        "viewBox",
        "version",
        "preserveAspectRatio",
        "id",
        "d",
        "points",
        "transform",
        "x",
        "y",
        "x1",
        "x2",
        "y1",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "fill",
        "stroke",
        "stroke-width",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-miterlimit",
        "fill-rule",
        "clip-rule",
        "opacity",
        "fill-opacity",
        "stroke-opacity",
    }
)
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def _dimension(value: str) -> float:
    if re.fullmatch(rf"\s*({_NUMBER})(?:px)?\s*", value) is None:
        raise ValueError("image dimensions require finite numeric values")
    number = float(value.strip().removesuffix("px"))
    if not math.isfinite(number) or number <= 0:
        raise ValueError("image dimensions require finite positive values")
    return number


def _square(width: float, height: float) -> None:
    if not math.isfinite(width) or not math.isfinite(height) or width != height or width < 48:
        raise ValueError("image requires square dimensions of at least 48")


def _svg_dimensions(attributes: dict[str, str]) -> tuple[float, float]:
    width, height = attributes.get("width"), attributes.get("height")
    bounds = _viewbox_dimensions(attributes.get("viewBox"))
    dimensions = _choose_svg_dimensions(width, height, bounds)
    _square(*dimensions)
    return dimensions


def _viewbox_dimensions(box: str | None) -> tuple[float, float] | None:
    if box is None:
        return None
    parts = re.split(r"[\s,]+", box.strip())
    if len(parts) != 4 or not all(map(_is_number, parts)):
        raise ValueError("SVG viewBox requires four finite numeric values")
    return _square_viewbox_bounds(tuple(map(float, parts)))


def _is_number(value: str) -> bool:
    return re.fullmatch(_NUMBER, value) is not None


def _square_viewbox_bounds(bounds: tuple[float, ...]) -> tuple[float, float]:
    width, height = bounds[2:]
    if not all(map(math.isfinite, bounds)) or width <= 0 or width != height:
        raise ValueError("SVG viewBox requires finite square bounds")
    return width, height


def _choose_svg_dimensions(
    width: str | None, height: str | None, bounds: tuple[float, float] | None
) -> tuple[float, float]:
    if width is None and height is None:
        if bounds is None:
            raise ValueError("SVG requires numeric dimensions or square viewBox")
        return bounds
    return _paired_svg_dimensions(width, height)


def _paired_svg_dimensions(width: str | None, height: str | None) -> tuple[float, float]:
    if width is None or height is None:
        raise ValueError("SVG requires paired dimensions")
    return _dimension(width), _dimension(height)


def _svg_element(element: ET.Element) -> None:
    if not isinstance(element.tag, str) or not element.tag.startswith("{" + _NAMESPACE + "}"):
        raise ValueError("SVG requires its standard namespace")
    _validate_svg_attributes(element.tag.split("}", 1)[1], element.attrib)


def _validate_svg_attributes(tag: str, attributes: dict[str, str]) -> None:
    if tag not in _TAGS or not _ATTRIBUTES.issuperset(attributes):
        raise ValueError("SVG contains unsupported active or complex content")
    for key, value in attributes.items():
        _validate_svg_attribute(key, value)


def _validate_svg_attribute(key: str, value: str) -> None:
    if _has_link(value):
        raise ValueError("SVG linked resources are unsupported")
    if key in {"fill", "stroke"} and re.fullmatch(r"(?:#[0-9A-Fa-f]{3,8}|[A-Za-z]+)", value) is None:
        raise ValueError("SVG paint requires a plain colour")


def _has_link(value: str) -> bool:
    return "url" in value.casefold() or "\\" in value or ":" in value


def _svg_text(payload: bytes) -> str:
    text = payload.decode("utf-8-sig")
    text = re.sub(r"^\s*<\?xml\s+[^?]*\?>", "", text, count=1)
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)|<\?", text, flags=re.IGNORECASE):
        raise ValueError("SVG declarations and processing instructions are unsupported")
    return text


def _svg_root(text: str) -> ET.Element:
    depth, count, root = 0, 0, None
    for event, element in ET.iterparse(io.StringIO(text), events=("start", "end")):
        if event == "end":
            depth -= 1
            continue
        depth += 1
        count += 1
        _check_svg_bounds(element, depth, count)
        _svg_element(element)
        if root is None:
            root = element
    return _require_svg_root(root)


def _check_svg_bounds(element: ET.Element, depth: int, count: int) -> None:
    if depth > 32 or count > 2048 or len(element.attrib) > 64:
        raise ValueError("SVG exceeds structural bounds")


def _require_svg_root(root: ET.Element | None) -> ET.Element:
    if root is None or root.tag != "{" + _NAMESPACE + "}svg":
        raise ValueError("SVG requires a namespaced svg root")
    return root


def _inspect_svg(payload: bytes) -> tuple[Literal["svg"], float, float]:
    try:
        root = _svg_root(_svg_text(payload))
        return "svg", *_svg_dimensions(root.attrib)
    except (UnicodeError, ET.ParseError, OverflowError, ValueError):
        raise ValueError("SVG must satisfy bounded static image requirements") from None


_PNG_CHUNK_LIMIT = 1024 * 1024
_PNG_METADATA_LIMIT = 64 * _PNG_CHUNK_LIMIT


def _inflated_size(data: bytes, remaining: int) -> int:
    limit = min(_PNG_CHUNK_LIMIT, remaining)
    stream = zlib.decompressobj()
    try:
        size = len(stream.decompress(data, limit + 1))
    except zlib.error:
        raise ValueError("invalid compressed PNG metadata") from None
    if size > limit or not stream.eof or stream.unused_data:
        raise ValueError("incomplete or oversized PNG metadata")
    return size


def _international_text_size(data: bytes, remaining: int) -> int:
    if data[:2] not in {b"\0\0", b"\1\0"}:
        raise ValueError("invalid PNG metadata compression")
    _, _, text = data[2:].split(b"\0", 2)
    return _inflated_size(text, remaining) if data[0] else len(text)


def _metadata_size(tag: bytes, data: bytes, remaining: int) -> int:
    _, value = data.split(b"\0", 1)
    if tag == b"tEXt":
        return len(value)
    if tag == b"iTXt":
        return _international_text_size(value, remaining)
    if not value.startswith(b"\0"):
        raise ValueError("invalid PNG metadata compression")
    return _inflated_size(value[1:], remaining)


def _metadata_remaining(tag: bytes, data: bytes, remaining: int) -> int:
    remaining -= _metadata_size(tag, data, remaining)
    if remaining < 0:
        raise ValueError("oversized PNG metadata")
    return remaining


def _png_chunk(payload: bytes, offset: int) -> tuple[bytes, int]:
    size = int.from_bytes(payload[offset : offset + 4], "big")
    tag = payload[offset + 4 : offset + 8]
    end = offset + 8 + size
    if end + 4 > len(payload) or tag in {b"acTL", b"fcTL", b"fdAT"}:
        raise ValueError("incomplete or animated PNG")
    if zlib.crc32(payload[offset + 4 : end]) != int.from_bytes(payload[end : end + 4], "big"):
        raise ValueError("invalid PNG checksum")
    return tag, end + 4


def _check_png(payload: bytes) -> None:
    # The native decoder can stop after the last row without consuming IEND.
    offset, remaining = 8, _PNG_METADATA_LIMIT
    while offset + 12 <= len(payload):
        tag, following = _png_chunk(payload, offset)
        if tag in {b"tEXt", b"zTXt", b"iTXt", b"iCCP"}:
            remaining = _metadata_remaining(tag, payload[offset + 8 : following - 4], remaining)
        if tag == b"IEND":
            break
        offset = following
    else:
        raise ValueError("incomplete PNG")
    if not following == offset + 12 == len(payload):
        raise ValueError("invalid PNG end marker")


def _check_webp_header(payload: bytes) -> None:
    if payload[8:12] != b"WEBP" or int.from_bytes(payload[4:8], "little") + 8 != len(payload):
        raise ValueError("incomplete WebP")


def _check_webp_features(features: bytes) -> None:
    if len(features) != 10 or features[0] & 2:
        raise ValueError("invalid or animated WebP")


def _webp_chunk(payload: bytes, offset: int) -> tuple[bytes, int]:
    tag = payload[offset : offset + 4]
    size = int.from_bytes(payload[offset + 4 : offset + 8], "little")
    end = offset + 8 + size
    if end > len(payload) or tag in {b"ANIM", b"ANMF"}:
        raise ValueError("incomplete or animated WebP")
    if tag == b"VP8X":
        _check_webp_features(payload[offset + 8 : end])
    return tag, end + size % 2


def _check_webp(payload: bytes) -> None:
    _check_webp_header(payload)
    offset, frames = 12, 0
    while offset + 8 <= len(payload):
        tag, offset = _webp_chunk(payload, offset)
        frames += int(tag in {b"VP8 ", b"VP8L"})
    if offset != len(payload) or frames != 1:
        raise ValueError("expected one complete WebP frame")


def _jpeg_segment_end(payload: bytes, start: int) -> int:
    size = int.from_bytes(payload[start : start + 2], "big")
    if size < 2 or start + size > len(payload):
        raise ValueError("invalid JPEG segment length")
    return start + size


def _check_jpeg(payload: bytes) -> None:
    # Skip length-delimited metadata (including embedded thumbnails), stuffed
    # entropy bytes and standalone TEM and restart markers. Only padding may follow EOI.
    marker = re.compile(rb"\xff([^\x00\x01\xff\xd0-\xd7])")
    offset = 2
    while match := marker.search(payload, offset):
        if match[1] == b"\xd9":
            if payload[match.end() :].strip(b"\x00 \r\n\t"):
                raise ValueError("unexpected data after JPEG")
            return
        if match[1] == b"\xd8":
            raise ValueError("nested JPEG stream")
        offset = _jpeg_segment_end(payload, match.end())
    raise ValueError("incomplete JPEG")


def _raster_format(payload: bytes) -> str:
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        _check_png(payload)
        return "png"
    if payload.startswith(b"\xff\xd8\xff"):
        _check_jpeg(payload)
        return "jpeg"
    if payload.startswith(b"RIFF"):
        _check_webp(payload)
        return "webp"
    raise ValueError("unsupported raster format")


def _decode_static(image: pyvips.Image, kind: Literal["icon", "screenshot"]) -> tuple[float, float]:
    width, height = image.width, image.height
    _validate_raster_dimensions(width, height, kind)
    if image.get_typeof("n-pages") and image.get("n-pages") != 1:
        raise ValueError("animated images are unsupported")
    # libvips is lazy. Force all pixels only after checking the dimensions.
    image.write_to_memory()
    if (image.width, image.height) != (width, height):
        raise ValueError("raster decoding changed its identity")
    return float(width), float(height)


def _load_raster(payload: bytes, image_format: str) -> pyvips.Image:
    import pyvips

    # Explicit buffer loaders prevent fallback to unrelated formats or filenames.
    loader = getattr(pyvips.Image, image_format + "load_buffer", None)
    if loader is None:
        raise ImportError("native image codec unavailable")
    return loader(payload, access="sequential", fail_on="warning")


def _inspect_raster(payload: bytes, kind: Literal["icon", "screenshot"]) -> tuple[str, float, float]:
    try:
        import pyvips
    except OSError as exc:
        raise ImportError("native image decoder unavailable") from exc

    try:
        image_format = _raster_format(payload)
        image = _load_raster(payload, image_format)
        return image_format, *_decode_static(image, kind)
    except (pyvips.Error, ValueError, Warning):
        raise ValueError("raster must satisfy complete static image decoding requirements") from None


def _validate_raster_dimensions(width: int, height: int, kind: Literal["icon", "screenshot"]) -> None:
    if kind == "icon":
        _square(float(width), float(height))
        if width > 4096:
            raise ValueError("raster dimensions exceed 4096")
    elif not (1 <= width <= 4096 and 1 <= height <= 4096):
        raise ValueError("screenshot dimensions require one through 4096 pixels")


def _expected_format(path: str, kind: Literal["icon", "screenshot"]) -> PresentationFormat:
    expected = _EXTENSIONS.get(PurePosixPath(path).suffix.lower())
    if expected is None:
        raise ValueError("image extension is unsupported")
    if kind == "screenshot" and expected == "svg":
        raise ValueError("SVG screenshots require a separate rendering route")
    return expected


def _check_named_payload(path: str, payload: bytes) -> None:
    if type(path) is not str or type(payload) is not bytes or not payload or len(payload) > MAX_IMAGE_BYTES:
        raise ValueError("image bytes must be nonempty and within five MiB")


def _validate_kind(kind: object) -> None:
    if type(kind) is not str or kind not in {"icon", "screenshot"}:
        raise ValueError("image inspection kind must be icon or screenshot")


def inspect_plugin_image(
    path: str, payload: bytes, *, kind: Literal["icon", "screenshot"] = "icon"
) -> tuple[PresentationFormat, float, float]:
    """Inspect a named profile using only the supplied bytes."""
    _validate_kind(kind)
    _check_named_payload(path, payload)
    expected = _expected_format(path, kind)
    image_format, width, height = _inspect_svg(payload) if expected == "svg" else _inspect_raster(payload, kind)
    if image_format != expected:
        raise ValueError("image extension must match decoded format")
    return expected, width, height


__all__ = ["inspect_plugin_image"]
