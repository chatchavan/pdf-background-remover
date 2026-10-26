"""Turning PDF colour operands into approximate sRGB.

Exact colour management is not needed: colours are only compared with each
other (picked colours), tested for near-white and for text lightness.
"""

from __future__ import annotations

import pikepdf

RGB = tuple[float, float, float]
BLACK: RGB = (0.0, 0.0, 0.0)


def luminance(c: RGB) -> float:
    r, g, b = c
    return 0.299 * r + 0.587 * g + 0.114 * b


def is_near_white(c: RGB | None, threshold: float = 0.95) -> bool:
    return c is not None and min(c) >= threshold


def same_colour(a: RGB | None, b: RGB | None, tol: float = 0.02) -> bool:
    return a is not None and b is not None and all(abs(x - y) <= tol for x, y in zip(a, b))


def _clamp(v: float) -> float:
    return min(1.0, max(0.0, float(v)))


def gray(g: float) -> RGB:
    g = _clamp(g)
    return (g, g, g)


def cmyk(c: float, m: float, y: float, k: float) -> RGB:
    c, m, y, k = (_clamp(v) for v in (c, m, y, k))
    return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))


def from_components(values: list[float]) -> RGB | None:
    """Device colour from its number of components."""
    if len(values) == 1:
        return gray(values[0])
    if len(values) == 3:
        return (_clamp(values[0]), _clamp(values[1]), _clamp(values[2]))
    if len(values) == 4:
        return cmyk(*values)
    return None


class ColourSpace:
    """A resolved colour space: `to_rgb(operands)` and its initial colour."""

    def __init__(self, obj: pikepdf.Object | None, resources: pikepdf.Object | None) -> None:
        self.kind = "DeviceGray"
        self.n = 1
        self._base: ColourSpace | None = None
        self._lookup: bytes = b""
        self._alt: ColourSpace | None = None
        self._function: pikepdf.Object | None = None
        self._resolve(obj, resources)

    def _resolve(self, obj: pikepdf.Object | None, resources: pikepdf.Object | None) -> None:
        if obj is None:
            return
        if isinstance(obj, pikepdf.Name):
            name = str(obj)
            simple = {"/DeviceGray": 1, "/G": 1, "/DeviceRGB": 3, "/RGB": 3, "/DeviceCMYK": 4, "/CMYK": 4}
            if name in simple:
                self.kind, self.n = name[1:], simple[name]
                return
            if name == "/Pattern":
                self.kind, self.n = "Pattern", 0
                return
            spaces = resources.get("/ColorSpace") if resources is not None else None
            if spaces is not None and name in spaces:
                self._resolve(spaces[name], resources)
            return
        if isinstance(obj, pikepdf.Array) and len(obj) > 0:
            family = str(obj[0])
            if family == "/ICCBased":
                n = int(obj[1].get("/N", 3))
                self.kind, self.n = {1: "DeviceGray", 3: "DeviceRGB", 4: "DeviceCMYK"}.get(n, "DeviceRGB"), n
            elif family in ("/CalRGB", "/Lab"):
                self.kind, self.n = ("DeviceRGB" if family == "/CalRGB" else "Lab"), 3
            elif family == "/CalGray":
                self.kind, self.n = "DeviceGray", 1
            elif family in ("/Indexed", "/I"):
                self.kind, self.n = "Indexed", 1
                self._base = ColourSpace(obj[1], resources)
                lookup = obj[3]
                self._lookup = lookup.read_bytes() if isinstance(lookup, pikepdf.Stream) else bytes(lookup)
            elif family == "/Separation":
                self.kind, self.n = "Separation", 1
                self._alt = ColourSpace(obj[2], resources)
                self._function = obj[3]
            elif family == "/DeviceN":
                self.kind, self.n = "DeviceN", len(obj[1])
                self._alt = ColourSpace(obj[2], resources)
                self._function = obj[3]
            elif family == "/Pattern":
                self.kind, self.n = "Pattern", 0

    def initial(self) -> RGB | None:
        if self.kind == "Pattern":
            return None
        if self.kind in ("Separation", "DeviceN"):
            return self.to_rgb([1.0] * self.n)
        if self.kind == "DeviceCMYK":
            return BLACK
        return self.to_rgb([0.0] * max(1, self.n))

    def to_rgb(self, values: list[float]) -> RGB | None:
        if self.kind == "Pattern":
            return None
        if self.kind == "Lab":
            return gray(values[0] / 100 if values else 0)
        if self.kind == "Indexed" and self._base is not None:
            i = int(values[0]) if values else 0
            n = self._base.n
            chunk = self._lookup[i * n : (i + 1) * n]
            if len(chunk) < n:
                return BLACK
            return self._base.to_rgb([b / 255 for b in chunk])
        if self.kind in ("Separation", "DeviceN"):
            alt = eval_function(self._function, values)
            if alt is not None and self._alt is not None and len(alt) == self._alt.n:
                return self._alt.to_rgb(alt)
            # Unknown tint transform: treat full tint as black ink.
            return gray(1 - (max(values) if values else 1))
        return from_components(values[: self.n])


def eval_function(fn: pikepdf.Object | None, values: list[float]) -> list[float] | None:
    """One-input tint transforms: sampled (FunctionType 0) or exponential
    (FunctionType 2). Others (PostScript, stitching) return None."""
    if fn is None or len(values) != 1:
        return None
    kind = int(fn.get("/FunctionType", -1))
    if kind == 0:
        return _eval_type0(fn, values[0])
    if kind == 2:
        return _eval_type2(fn, values)
    return None


def _eval_type0(fn: pikepdf.Object, x: float) -> list[float] | None:
    """Nearest sample of a one-input sampled function."""
    try:
        size = int(fn.Size[0])
        bps = int(fn.BitsPerSample)
        rng = [float(v) for v in fn.Range]
        n_out = len(rng) // 2
        d0, d1 = (float(v) for v in fn.get("/Domain", [0, 1])[:2])
        e0, e1 = (float(v) for v in fn.get("/Encode", [0, size - 1])[:2])
        dec = [float(v) for v in fn.get("/Decode", rng)]
        t = (_clamp((x - d0) / (d1 - d0)) if d1 != d0 else 0.0)
        i = min(size - 1, max(0, round(e0 + t * (e1 - e0))))
        data = fn.read_bytes()
        out = []
        for k in range(n_out):
            bit = (i * n_out + k) * bps
            raw = int.from_bytes(data[bit // 8 : bit // 8 + (bps + 7) // 8 + 1], "big")
            total = ((bps + 7) // 8 + 1) * 8
            v = (raw >> (total - (bit % 8) - bps)) & ((1 << bps) - 1)
            lo, hi = dec[2 * k], dec[2 * k + 1]
            out.append(lo + v / ((1 << bps) - 1) * (hi - lo))
        return out
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, ZeroDivisionError, pikepdf.PdfError):
        return None


def _eval_type2(fn: pikepdf.Object, values: list[float]) -> list[float] | None:
    try:
        c0 = [float(v) for v in fn.get("/C0", [0.0])]
        c1 = [float(v) for v in fn.get("/C1", [1.0])]
        n = float(fn.get("/N", 1))
        t = _clamp(values[0]) ** n
        return [a + t * (b - a) for a, b in zip(c0, c1)]
    except (TypeError, ValueError, KeyError):
        return None
