"""Raster images inside a PDF: decoding them, finding their regions, and
building the cleaned replacement (JPEG plus OCR text layer)."""

from __future__ import annotations

import numpy as np
import pymupdf

from pdfbg.engine.rewrite import ImageEdit, TextLine
from pdfbg.raster.clean import METHOD_OCR_TEXT, Region, clean_image, find_colour_blocks, find_text_regions
from pdfbg.raster.ocr import recognise

MIN_SIDE = 48  # px: smaller images are icons, not worth OCR
DEFAULT_QUALITY = 90
VISION_FORMATS = {"jpeg", "jpg", "png", "tiff", "bmp"}
TEXT_SIZE = 0.78  # font size as a share of the OCR line height
BASELINE = 0.22  # baseline height above the line box bottom, same share

# libjpeg's standard luminance quantisation table (quality 50).
_STD_LUMA = [
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
]


def jpeg_quality(data: bytes) -> int:
    """libjpeg quality that matches the JPEG's first quantisation table,
    so the cleaned copy is about as good as the original."""
    i = data.find(b"\xff\xdb")
    if i < 0 or len(data) < i + 5 + 64:
        return DEFAULT_QUALITY
    wide = data[i + 4] >> 4
    raw = data[i + 5 : i + 5 + (128 if wide else 64)]
    table = [int.from_bytes(raw[k : k + 2]) for k in range(0, 128, 2)] if wide else list(raw)
    scale = sum(table) * 100 / sum(_STD_LUMA)
    q = (200 - scale) / 2 if scale <= 100 else 5000 / scale
    return int(min(95, max(50, round(q))))


def decode(doc: pymupdf.Document, xref: int) -> np.ndarray | None:
    """The image as HxWx3 RGB, or None for masks and tiny images."""
    try:
        pix = pymupdf.Pixmap(doc, xref)
    except (RuntimeError, ValueError):
        return None
    if min(pix.width, pix.height) < MIN_SIDE or pix.n - pix.alpha < 1:
        return None
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace is None or pix.colorspace.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride // 3, 3)[:, : pix.width].copy()


def encode_jpeg(img: np.ndarray, quality: int) -> bytes:
    a = np.ascontiguousarray(img)
    pix = pymupdf.Pixmap(pymupdf.csRGB, a.shape[1], a.shape[0], a.tobytes(), False)
    return pix.tobytes("jpeg", jpg_quality=quality)


def original_quality(doc: pymupdf.Document, xref: int) -> int:
    info = doc.extract_image(xref)
    return jpeg_quality(info["image"]) if info and info.get("ext") in ("jpeg", "jpg") else DEFAULT_QUALITY


def find_regions(doc: pymupdf.Document, xref: int, img: np.ndarray) -> list[Region]:
    """OCR the image, then its text regions and its flat colour blocks."""
    h, w, _ = img.shape
    info = doc.extract_image(xref)
    if info and info.get("ext") in VISION_FORMATS and (info["width"], info["height"]) == (w, h):
        data = info["image"]
    else:
        data = pymupdf.Pixmap(pymupdf.csRGB, w, h, np.ascontiguousarray(img).tobytes(), False).tobytes("png")
    lines = recognise(data, w, h)
    regions = find_text_regions(img, lines)
    return regions + find_colour_blocks(img, regions)


def text_lines(regions: list[Region], visible: bool) -> list[TextLine]:
    """One text line per OCR line, in image pixels. Visible text is fitted
    into its box and centred; invisible text is stretched to the box, so a
    selection covers the printed words."""
    out = []
    for r in regions:
        for line in r.lines:
            x0, y0, x1, y1 = line.box
            h = y1 - y0
            size = h * TEXT_SIZE
            natural = pymupdf.get_text_length(line.text, "helv", size)
            if natural <= 0:
                continue
            if visible:
                scale = min(1.0, (x1 - x0) / natural)
                x = (x0 + x1 - natural * scale) / 2
            else:
                scale = (x1 - x0) / natural
                x = x0
            colour = tuple(c / 255 for c in r.print_ink) if visible else None
            out.append(TextLine(line.text, x, y1 - h * BASELINE, size, scale, colour))  # type: ignore[arg-type]
    return out


def make_edit(key, img: np.ndarray, regions: list[Region], method: str, quality: int) -> ImageEdit:
    cleaned = clean_image(img, regions, method)
    h, w, _ = cleaned.shape
    visible = method == METHOD_OCR_TEXT
    return ImageEdit(key, encode_jpeg(cleaned, quality), w, h, text_lines(regions, visible))
