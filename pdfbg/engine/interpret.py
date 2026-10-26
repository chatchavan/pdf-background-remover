"""Walks a page's content streams (recursing into Form XObjects) and lists
everything that paints, in drawing order, with its place in the streams.

Each `Item.loc` says where its operator sits: the chain of `Do` operator
indices that lead from the page's content into the Form XObject, and the
operator index inside that stream. `rewrite.py` patches the streams by these
locations, so the walk here and the rewrite must agree on the operator lists:
both use `pikepdf.parse_content_stream`.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

import pikepdf

from pdfbg.engine import fonts
from pdfbg.engine.colour import RGB, ColourSpace
from pdfbg.engine.geometry import IDENTITY, Box, Matrix, apply, mul

Loc = tuple[tuple[int, ...], int]
# A path in page space: ("m", (x, y)), ("l", (x, y)), ("c", (x1, y1, x2, y2, x3, y3)), ("h", ())
PathSeg = tuple[str, tuple[float, ...]]

MAX_FORM_DEPTH = 24

FILL_OPS = {"f", "F", "f*", "B", "B*", "b", "b*"}
STROKE_OPS = {"S", "s"}
TEXT_SHOW_OPS = {"Tj", "TJ", "'", '"'}
DEVICE_OPS = {"DeviceGray": "g", "DeviceRGB": "rg", "DeviceCMYK": "k"}


@dataclass
class Item:
    id: int  # drawing order on the page
    kind: str  # "fill", "shading", "image", "stroke", "text"
    loc: Loc
    bbox: Box  # page space, clipped to the current clip box
    colour: RGB | None = None  # fill colour (stroke colour for "stroke")
    operator: str = ""
    path: list[PathSeg] = field(default_factory=list)
    even_odd: bool = False
    stroked: bool = False  # a fill that is also stroked (B, b, …)
    # Text only: the instructions that set the current colours, so a
    # rewrite can restore them after darkening one text-showing operator.
    fill_ops: list = field(default_factory=list)
    stroke_ops: list = field(default_factory=list)
    stroke_colour: RGB | None = None
    render_mode: int = 0
    # Images only: the CTM that maps the unit square onto the page, and the
    # image XObject's object id (None for inline images).
    matrix: Matrix | None = None
    ref: tuple[int, int] | None = None

    @property
    def is_shape(self) -> bool:
        return self.kind in ("fill", "shading", "image")


@dataclass
class GState:
    ctm: Matrix = IDENTITY
    clip: Box | None = None
    fill_cs: ColourSpace = field(default_factory=lambda: ColourSpace(None, None))
    fill_rgb: RGB | None = (0.0, 0.0, 0.0)
    fill_ops: list = field(default_factory=list)
    fill_shading: bool = False  # fill colour is a shading pattern
    stroke_cs: ColourSpace = field(default_factory=lambda: ColourSpace(None, None))
    stroke_rgb: RGB | None = (0.0, 0.0, 0.0)
    stroke_ops: list = field(default_factory=list)
    font: fonts.FontMetrics = field(default_factory=fonts.FontMetrics)
    font_size: float = 1.0
    char_spacing: float = 0.0
    word_spacing: float = 0.0
    h_scale: float = 1.0
    leading: float = 0.0
    rise: float = 0.0
    render_mode: int = 0


def inherited(page: pikepdf.Object, key: str) -> pikepdf.Object | None:
    node, hops = page, 0
    while node is not None and hops < 64:
        if key in node:
            return node[key]
        node = node.get("/Parent")
        hops += 1
    return None


def page_box(page: pikepdf.Object) -> Box:
    mb = inherited(page, "/MediaBox") or [0, 0, 612, 792]
    x0, y0, x1, y1 = (float(v) for v in mb)
    return Box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def crop_box(page: pikepdf.Object) -> Box:
    """The visible area: CropBox (inheritable) within the MediaBox."""
    media = page_box(page)
    cb = inherited(page, "/CropBox")
    if cb is None:
        return media
    x0, y0, x1, y1 = (float(v) for v in cb)
    return Box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)).intersect(media)


def _nums(operands) -> list[float]:
    out = []
    for v in operands:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            pass
    return out


class PageWalker:
    def __init__(self, page: pikepdf.Page) -> None:
        self.page = page
        self.items: list[Item] = []
        self.box = page_box(page.obj)

    def walk(self) -> list[Item]:
        resources = inherited(self.page.obj, "/Resources")
        ops = pikepdf.parse_content_stream(self.page)
        self._walk_ops(ops, (), resources, GState(clip=self.box), 0)
        return self.items

    def _add(self, kind: str, loc: Loc, bbox: Box | None, gs: GState, **kw) -> Item | None:
        if bbox is None:
            return None
        bbox = bbox.intersect(gs.clip)
        if bbox.width <= 0 and bbox.height <= 0 and kind not in ("stroke",):
            return None
        item = Item(len(self.items), kind, loc, bbox, **kw)
        self.items.append(item)
        return item

    def _walk_ops(self, ops, chain: tuple[int, ...], resources, gs: GState, depth: int) -> None:
        stack: list[GState] = []
        path: list[PathSeg] = []
        points: list[tuple[float, float]] = []
        pending_clip = False
        tm = tlm = IDENTITY
        for idx, ins in enumerate(ops):
            loc = (chain, idx)
            if isinstance(ins, pikepdf.ContentStreamInlineImage):
                self._add("image", loc, Box(0, 0, 1, 1).transformed(gs.ctm), gs, operator="BI", matrix=gs.ctm)
                continue
            op = str(ins.operator)
            a = list(ins.operands)

            # ---- graphics state
            if op == "q":
                stack.append(copy.copy(gs))
            elif op == "Q":
                if stack:
                    gs = stack.pop()
            elif op == "cm":
                n = _nums(a)
                if len(n) == 6:
                    gs.ctm = mul(tuple(n), gs.ctm)  # type: ignore[arg-type]

            # ---- colour
            elif op in ("g", "rg", "k", "G", "RG", "K"):
                fill = op.islower()
                cs = ColourSpace(pikepdf.Name({"g": "/DeviceGray", "rg": "/DeviceRGB", "k": "/DeviceCMYK"}[op.lower()]), None)
                self._set_colour(gs, fill, cs, cs.to_rgb(_nums(a)), [ins])
            elif op in ("cs", "CS"):
                cs = ColourSpace(a[0] if a else None, resources)
                self._set_colour(gs, op == "cs", cs, cs.initial(), [ins])
            elif op in ("sc", "scn", "SC", "SCN"):
                fill = op.islower()
                cs = gs.fill_cs if fill else gs.stroke_cs
                prior = (gs.fill_ops if fill else gs.stroke_ops)[:1]
                prior = [p for p in prior if str(p.operator) in ("cs", "CS")]
                if not prior and cs.kind in DEVICE_OPS:
                    # The space came from g/rg/k: restore with that operator,
                    # since darkening switches the space to DeviceGray.
                    dev = DEVICE_OPS[cs.kind] if fill else DEVICE_OPS[cs.kind].upper()
                    ins = pikepdf.ContentStreamInstruction(a, pikepdf.Operator(dev))
                shading = False
                if cs.kind == "Pattern" and a and isinstance(a[-1], pikepdf.Name):
                    shading = self._is_shading_pattern(resources, a[-1])
                self._set_colour(gs, fill, cs, cs.to_rgb(_nums(a)), prior + [ins], shading)

            # ---- text state
            elif op == "Tf" and len(a) == 2:
                font_dict = resources.get("/Font") if resources is not None else None
                font = font_dict.get(a[0]) if font_dict is not None else None
                gs.font = fonts.metrics(font)
                gs.font_size = float(a[1])
            elif op == "Tc" and a:
                gs.char_spacing = float(a[0])
            elif op == "Tw" and a:
                gs.word_spacing = float(a[0])
            elif op == "Tz" and a:
                gs.h_scale = float(a[0]) / 100
            elif op == "TL" and a:
                gs.leading = float(a[0])
            elif op == "Ts" and a:
                gs.rise = float(a[0])
            elif op == "Tr" and a:
                gs.render_mode = int(a[0])
            elif op == "BT":
                tm = tlm = IDENTITY
            elif op in ("Td", "TD"):
                n = _nums(a)
                if len(n) == 2:
                    if op == "TD":
                        gs.leading = -n[1]
                    tlm = mul((1, 0, 0, 1, n[0], n[1]), tlm)
                    tm = tlm
            elif op == "Tm":
                n = _nums(a)
                if len(n) == 6:
                    tm = tlm = tuple(n)  # type: ignore[assignment]
            elif op == "T*":
                tlm = mul((1, 0, 0, 1, 0, -gs.leading), tlm)
                tm = tlm
            elif op in TEXT_SHOW_OPS:
                if op in ("'", '"'):
                    if op == '"' and len(a) == 3:
                        gs.word_spacing, gs.char_spacing = float(a[0]), float(a[1])
                    tlm = mul((1, 0, 0, 1, 0, -gs.leading), tlm)
                    tm = tlm
                tm = self._show_text(loc, op, a, gs, tm)

            # ---- paths
            elif op == "m" and len(a) == 2:
                p = apply(gs.ctm, float(a[0]), float(a[1]))
                path.append(("m", p))
                points.append(p)
            elif op == "l" and len(a) == 2:
                p = apply(gs.ctm, float(a[0]), float(a[1]))
                path.append(("l", p))
                points.append(p)
            elif op in ("c", "v", "y"):
                n = _nums(a)
                pts = [apply(gs.ctm, n[i], n[i + 1]) for i in range(0, len(n) - 1, 2)]
                if op == "v" and len(pts) == 2 and points:
                    pts = [points[-1], *pts]
                elif op == "y" and len(pts) == 2:
                    pts = [pts[0], pts[1], pts[1]]
                if len(pts) == 3:
                    path.append(("c", (*pts[0], *pts[1], *pts[2])))
                    points.extend(pts)
            elif op == "re" and len(a) == 4:
                x, y, w, h = (float(v) for v in a)
                corners = [apply(gs.ctm, *p) for p in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
                path.append(("m", corners[0]))
                path.extend(("l", c) for c in corners[1:])
                path.append(("h", ()))
                points.extend(corners)
            elif op == "h":
                path.append(("h", ()))
            elif op in ("W", "W*"):
                pending_clip = True
            elif op in FILL_OPS or op in STROKE_OPS or op == "n":
                bbox = Box.of_points(points)
                if op in FILL_OPS:
                    kind = "shading" if gs.fill_shading else "fill"
                    self._add(
                        kind, loc, bbox, gs,
                        colour=gs.fill_rgb, operator=op, path=path,
                        even_odd=op.endswith("*"), stroked=op[0] in "Bb",
                    )
                elif op in STROKE_OPS:
                    self._add("stroke", loc, bbox, gs, colour=gs.stroke_rgb, operator=op, path=path)
                if pending_clip and bbox is not None:
                    gs.clip = bbox.intersect(gs.clip)
                pending_clip = False
                path, points = [], []

            # ---- shadings, images, forms
            elif op == "sh":
                bbox = gs.clip or self.box
                sh = self._resource(resources, "/Shading", a[0] if a else None)
                if sh is not None and "/BBox" in sh:
                    bbox = Box(*(float(v) for v in sh.BBox)).transformed(gs.ctm).intersect(gs.clip)
                self._add("shading", loc, bbox, gs, operator="sh")
            elif op == "Do" and a:
                xobj = self._resource(resources, "/XObject", a[0])
                if xobj is None:
                    continue
                subtype = str(xobj.get("/Subtype", ""))
                if subtype == "/Image":
                    ref = xobj.objgen if xobj.is_indirect else None
                    self._add("image", loc, Box(0, 0, 1, 1).transformed(gs.ctm), gs, operator="Do", matrix=gs.ctm, ref=ref)
                elif subtype == "/Form" and depth < MAX_FORM_DEPTH:
                    self._walk_form(xobj, chain + (idx,), resources, gs, depth)

    def _walk_form(self, xobj: pikepdf.Stream, chain, parent_res, gs: GState, depth: int) -> None:
        inner = copy.copy(gs)
        m = _nums(xobj.get("/Matrix", [1, 0, 0, 1, 0, 0]))
        if len(m) == 6:
            inner.ctm = mul(tuple(m), gs.ctm)  # type: ignore[arg-type]
        if "/BBox" in xobj:
            inner.clip = Box(*(float(v) for v in xobj.BBox)).transformed(inner.ctm).intersect(gs.clip)
        try:
            ops = pikepdf.parse_content_stream(xobj)
        except pikepdf.PdfError:
            return
        self._walk_ops(ops, chain, xobj.get("/Resources", parent_res), inner, depth + 1)

    @staticmethod
    def _resource(resources, category: str, name) -> pikepdf.Object | None:
        if resources is None or name is None:
            return None
        group = resources.get(category)
        if group is None or name not in group:
            return None
        return group[name]

    def _is_shading_pattern(self, resources, name) -> bool:
        pat = self._resource(resources, "/Pattern", name)
        return pat is not None and int(pat.get("/PatternType", 1)) == 2

    @staticmethod
    def _set_colour(gs: GState, fill: bool, cs: ColourSpace, rgb, ops, shading: bool = False) -> None:
        if fill:
            gs.fill_cs, gs.fill_rgb, gs.fill_ops, gs.fill_shading = cs, rgb, ops, shading
        else:
            gs.stroke_cs, gs.stroke_rgb, gs.stroke_ops = cs, rgb, ops

    def _show_text(self, loc: Loc, op: str, a, gs: GState, tm: Matrix) -> Matrix:
        parts = a[-1] if op == "TJ" and a else (a[-1] if a else b"")
        pieces = list(parts) if isinstance(parts, pikepdf.Array) else [parts]
        size, th = gs.font_size, gs.h_scale
        advance = 0.0
        for piece in pieces:
            if isinstance(piece, pikepdf.String):
                data = bytes(piece)
                for code in gs.font.codes(data):
                    w = gs.font.width(code) * size + gs.char_spacing
                    if code == 32 and not gs.font.two_byte:
                        w += gs.word_spacing
                    advance += w * th
            else:
                try:
                    advance -= float(piece) / 1000 * size * th
                except (TypeError, ValueError):
                    pass
        lo = gs.font.descent * size + gs.rise
        hi = gs.font.ascent * size + gs.rise
        trm = mul(tm, gs.ctm)
        bbox = Box(min(0, advance), lo, max(0, advance), hi).transformed(trm)
        if gs.render_mode not in (3, 7):  # 3 and 7 paint nothing
            self._add(
                "text", loc, bbox, gs,
                colour=gs.fill_rgb, operator=op, fill_ops=list(gs.fill_ops),
                stroke_ops=list(gs.stroke_ops), stroke_colour=gs.stroke_rgb,
                render_mode=gs.render_mode,
            )
        return mul((1, 0, 0, 1, advance, 0), tm)


def walk_page(page: pikepdf.Page) -> list[Item]:
    return PageWalker(page).walk()
