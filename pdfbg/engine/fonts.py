"""Approximate glyph advances and vertical extent of PDF fonts.

Only good enough to place a box around each text-showing operation, which
is what "content on top of a fill" needs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pikepdf

DEFAULT_WIDTH = 500  # glyph-space units (1/1000 em) when a font gives none


@dataclass
class FontMetrics:
    two_byte: bool = False
    widths: dict[int, float] = field(default_factory=dict)
    default_width: float = DEFAULT_WIDTH
    scale: float = 0.001  # glyph space -> text space (Type 3 uses FontMatrix)
    ascent: float = 0.8
    descent: float = -0.2

    def codes(self, data: bytes) -> list[int]:
        if self.two_byte:
            return [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data) - 1, 2)]
        return list(data)

    def width(self, code: int) -> float:
        return self.widths.get(code, self.default_width) * self.scale


_cache: dict[tuple[int, int], FontMetrics] = {}


def metrics(font: pikepdf.Object | None) -> FontMetrics:
    if font is None:
        return FontMetrics()
    key = font.objgen
    if key != (0, 0) and key in _cache:
        return _cache[key]
    m = _build(font)
    if key != (0, 0):
        _cache[key] = m
    return m


def _build(font: pikepdf.Object) -> FontMetrics:
    m = FontMetrics()
    subtype = str(font.get("/Subtype", ""))
    descriptor = font.get("/FontDescriptor")
    if subtype == "/Type0":
        m.two_byte = True
        descendants = font.get("/DescendantFonts")
        cid = descendants[0] if descendants is not None and len(descendants) else None
        if cid is not None:
            m.default_width = float(cid.get("/DW", 1000))
            _read_cid_widths(cid.get("/W"), m.widths)
            descriptor = cid.get("/FontDescriptor", descriptor)
    else:
        first = int(font.get("/FirstChar", 0))
        for i, w in enumerate(font.get("/Widths", [])):
            try:
                m.widths[first + i] = float(w)
            except (TypeError, ValueError):
                pass
        if descriptor is not None and "/MissingWidth" in descriptor:
            m.default_width = float(descriptor.MissingWidth)
        if "Courier" in str(font.get("/BaseFont", "")):
            m.default_width = 600
        if subtype == "/Type3":
            fm = font.get("/FontMatrix")
            if fm is not None:
                m.scale = abs(float(fm[0]))
    if descriptor is not None:
        asc = float(descriptor.get("/Ascent", 0))
        desc = float(descriptor.get("/Descent", 0))
        if asc > 0:
            m.ascent = asc / 1000
        if desc < 0:
            m.descent = desc / 1000
    return m


def _read_cid_widths(w: pikepdf.Object | None, out: dict[int, float]) -> None:
    """/W array: `c [w1 w2 …]` or `c_first c_last w`."""
    if w is None:
        return
    items = list(w)
    i = 0
    while i < len(items):
        start = int(items[i])
        nxt = items[i + 1] if i + 1 < len(items) else None
        if isinstance(nxt, pikepdf.Array):
            for k, width in enumerate(nxt):
                out[start + k] = float(width)
            i += 2
        elif nxt is not None and i + 2 < len(items):
            for c in range(start, int(nxt) + 1):
                out[c] = float(items[i + 2])
            i += 3
        else:
            break
