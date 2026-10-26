"""Stand-in for the real engine (WP1/WP2), used only by the WP0 UI mock.

It finds filled shapes with PyMuPDF's `get_drawings()` and guesses which are
backgrounds from text overlap. The "after" preview is faked by whitening the
pixels of each removed shape that match its fill colour. WP1/WP2 replace this
module with a content-stream rewrite that has the same outward shape:
`ShapeInfo` records per page, and an "after" render.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

RGB = tuple[float, float, float]

NEAR_WHITE_LIGHTNESS = 0.95


@dataclass
class ShapeInfo:
    """One filled shape on a page, in PDF points (top-left origin)."""

    index: int  # position in the page's shape list; stable per document
    rect: pymupdf.Rect
    fill: RGB
    kind: str  # "fill", "shading" or "image"
    under_content: bool  # something is drawn on top of it

    @property
    def near_white(self) -> bool:
        return min(self.fill) >= NEAR_WHITE_LIGHTNESS


@dataclass
class Rules:
    under_content: bool = True
    near_white: bool = False
    shadings: bool = True
    images: bool = True
    darken_text: bool = True
    darken_threshold: float = 0.6  # text lighter than this becomes black
    picked_colours: list[RGB] | None = None

    def __post_init__(self) -> None:
        if self.picked_colours is None:
            self.picked_colours = []


def same_colour(a: RGB, b: RGB, tol: float = 0.02) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def rule_removes(shape: ShapeInfo, rules: Rules) -> bool:
    """What the rules alone decide, before any per-shape override."""
    if shape.near_white and not rules.near_white:
        return False
    if any(same_colour(shape.fill, c) for c in rules.picked_colours):
        return True
    if shape.kind == "shading":
        return rules.shadings
    if shape.kind == "image":
        return rules.images
    return rules.under_content and shape.under_content


class MockDocument:
    def __init__(self, path: str) -> None:
        self.path = path
        self.doc = pymupdf.open(path)
        # The same pages without annotations: their appearance streams show
        # up in get_drawings(), but annotations are never touched.
        self._bare = pymupdf.open()
        self._bare.insert_pdf(self.doc, annots=False)
        self._shapes: dict[int, list[ShapeInfo]] = {}

    @property
    def page_count(self) -> int:
        return self.doc.page_count

    def page_size(self, pno: int) -> tuple[float, float]:
        r = self.doc[pno].rect
        return r.width, r.height

    def shapes(self, pno: int) -> list[ShapeInfo]:
        if pno not in self._shapes:
            self._shapes[pno] = self._find_shapes(pno)
        return self._shapes[pno]

    def _find_shapes(self, pno: int) -> list[ShapeInfo]:
        page = self._bare[pno]
        text_rects = [
            pymupdf.Rect(span["bbox"])
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line["spans"]
            if span["text"].strip()
        ]
        shapes = []
        for d in page.get_drawings():
            if not d.get("fill"):
                continue
            rect = pymupdf.Rect(d["rect"])
            covered = any(rect.intersects(t) and rect.height > 2 and rect.width > 2 for t in text_rects)
            fill = tuple(float(v) for v in d["fill"][:3])
            shapes.append(ShapeInfo(len(shapes), rect, fill, "fill", covered))
        return shapes

    def render(self, pno: int, dpi: int, removed: list[ShapeInfo] | None = None) -> pymupdf.Pixmap:
        pix = self.doc[pno].get_pixmap(dpi=dpi, alpha=False)
        if removed:
            pix = _fake_remove(pix, removed, dpi / 72.0)
        return pix


def _fake_remove(pix: pymupdf.Pixmap, removed: list[ShapeInfo], scale: float) -> pymupdf.Pixmap:
    """Whiten pixels inside each removed shape that are close to its fill."""
    buf = bytearray(pix.samples)
    n, stride = pix.n, pix.stride
    for shape in removed:
        target = [round(c * 255) for c in shape.fill]
        r = shape.rect * scale
        x0, y0 = max(0, int(r.x0)), max(0, int(r.y0))
        x1, y1 = min(pix.width, int(r.x1) + 1), min(pix.height, int(r.y1) + 1)
        for y in range(y0, y1):
            row = y * stride
            for x in range(x0, x1):
                i = row + x * n
                if all(abs(buf[i + k] - target[k]) <= 12 for k in range(3)):
                    buf[i : i + 3] = b"\xff\xff\xff"
    return pymupdf.Pixmap(pix.colorspace, pix.width, pix.height, bytes(buf), False)
