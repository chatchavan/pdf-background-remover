"""Building small PDFs with hand-written content streams for tests."""

from __future__ import annotations

import zlib
from pathlib import Path

import pikepdf
import pymupdf

W, H = 400, 300


def helvetica(pdf: pikepdf.Pdf) -> pikepdf.Object:
    return pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica,
    ))


def gray_image(pdf: pikepdf.Pdf, value: int = 90) -> pikepdf.Stream:
    img = pdf.make_stream(zlib.compress(bytes([value]) * 16))
    img.Type = pikepdf.Name.XObject
    img.Subtype = pikepdf.Name.Image
    img.Width, img.Height, img.BitsPerComponent = 4, 4, 8
    img.ColorSpace = pikepdf.Name.DeviceGray
    img.Filter = pikepdf.Name.FlateDecode
    return img


def axial_shading(pdf: pikepdf.Pdf) -> pikepdf.Dictionary:
    return pdf.make_indirect(pikepdf.Dictionary(
        ShadingType=2, ColorSpace=pikepdf.Name.DeviceRGB, Coords=[0, 0, W, 0],
        Function=pikepdf.Dictionary(FunctionType=2, Domain=[0, 1], C0=[0.2, 0.2, 0.6], C1=[0.6, 0.2, 0.2], N=1),
        Extend=[True, True],
    ))


def form(pdf: pikepdf.Pdf, content: bytes, resources: pikepdf.Dictionary | None = None) -> pikepdf.Stream:
    f = pdf.make_stream(content)
    f.Type = pikepdf.Name.XObject
    f.Subtype = pikepdf.Name.Form
    f.BBox = [0, 0, W, H]
    if resources is not None:
        f.Resources = resources
    return f


def make_pdf(path: Path, pages: list[tuple[bytes, dict]]) -> Path:
    """`pages`: (content stream, resources) per page; resources may hold
    "font": True to add Helvetica as /F1."""
    pdf = pikepdf.new()
    font = helvetica(pdf)
    for content, res in pages:
        resources = pikepdf.Dictionary()
        if res.pop("font", True):
            resources.Font = pikepdf.Dictionary(F1=font)
        for key, value in res.items():
            resources["/" + key] = value
        page = pikepdf.Page(pikepdf.Dictionary(
            Type=pikepdf.Name.Page, MediaBox=[0, 0, W, H],
            Contents=pdf.make_stream(content), Resources=resources,
        ))
        pdf.pages.append(page)
    pdf.save(path)
    return path


def render(path_or_bytes, pno: int = 0, dpi: int = 72) -> pymupdf.Pixmap:
    doc = pymupdf.open(stream=path_or_bytes) if isinstance(path_or_bytes, bytes) else pymupdf.open(path_or_bytes)
    return doc[pno].get_pixmap(dpi=dpi, alpha=False)


def pixel(pix: pymupdf.Pixmap, x: float, y_pdf: float) -> tuple[int, int, int]:
    """Pixel at PDF coordinates (bottom-left origin) of a 72 dpi render."""
    return pix.pixel(int(x), int(H - y_pdf))
