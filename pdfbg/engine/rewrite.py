"""Patching content streams by the locations `interpret.py` recorded.

- A removed fill keeps its path but paints nothing (`f` → `n`), and a fill
  that is also stroked keeps its outline (`B` → `S`, `b` → `s`).
- A removed shading (`sh`), image (`Do`) or inline image is dropped.
- Darkened text gets `0 g` (and `0 G` when stroked) before its showing
  operator and the original colour operators after it.
- A cleaned raster image's `Do` paints a new image XObject instead (the
  original stays for other uses) and is followed by its OCR text layer.

A Form XObject with patches inside is cloned for that one `Do`, and the
clone gets a new resource name. The original stays as it was, because other
pages or other placements may use it unchanged.
"""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass, field

import pikepdf

from pdfbg.engine.interpret import Item, inherited

Instr = pikepdf.ContentStreamInstruction
Chain = tuple[int, ...]
# op index -> instructions that replace the original one
Patches = dict[Chain, dict[int, list]]

FILL_TO_NO_FILL = {"f": "n", "F": "n", "f*": "n", "B": "S", "B*": "S", "b": "s", "b*": "s"}
TEXT_FONT = pikepdf.Name("/PdfbgHelv")


@dataclass
class TextLine:
    """A line of OCR text in image pixels (top-left origin)."""

    text: str
    x: float
    baseline: float
    size: float
    scale_x: float  # horizontal stretch to fit the OCR box
    colour: tuple[float, float, float] | None  # None: invisible (render mode 3)


@dataclass
class ImageEdit:
    """A cleaned replacement for one image placement."""

    key: Hashable  # equal keys share one new image stream per output file
    jpeg: bytes
    width: int
    height: int
    lines: list[TextLine] = field(default_factory=list)


def _op(name: str, *operands) -> Instr:
    return Instr(list(operands), pikepdf.Operator(name))


def build_patches(
    items: list[Item], remove: set[int], darken: set[int],
    images: dict[int, ImageEdit] | None = None, streams: dict | None = None,
) -> Patches:
    """`images` maps image item ids to their cleaned replacement; `streams`
    collects the new image streams so one output file holds each once."""
    patches: Patches = {}
    streams = {} if streams is None else streams
    for it in items:
        chain, idx = it.loc
        if it.id in remove:
            if it.kind in ("fill", "shading") and it.operator in FILL_TO_NO_FILL:
                patches.setdefault(chain, {})[idx] = [_op(FILL_TO_NO_FILL[it.operator])]
            else:  # sh, image Do, inline image
                patches.setdefault(chain, {})[idx] = []
        elif it.id in darken:
            patches.setdefault(chain, {})[idx] = [_DarkenMarker(it)]
        elif images and it.id in images and it.operator == "Do":
            patches.setdefault(chain, {})[idx] = [_ImageMarker(images[it.id], streams)]
    return patches


class _DarkenMarker:
    """Placeholder that becomes darken + original + restore once the
    original instruction is at hand."""

    def __init__(self, item: Item) -> None:
        self.item = item

    def expand(self, original) -> list:
        it = self.item
        fills = it.render_mode in (0, 2, 4, 6)
        strokes = it.render_mode in (1, 2, 5, 6)
        before, after = [], []
        if fills:
            before.append(_op("g", 0))
            after.extend(it.fill_ops or [_op("g", 0)])
        if strokes:
            before.append(_op("G", 0))
            after.extend(it.stroke_ops or [_op("G", 0)])
        return [*before, original, *after]


class _ImageMarker:
    """Placeholder for a cleaned image: needs the target file and the
    resources of the stream it lands in."""

    def __init__(self, edit: ImageEdit, streams: dict) -> None:
        self.edit = edit
        self.streams = streams

    def expand(self, original, pdf: pikepdf.Pdf, resources: pikepdf.Dictionary) -> list:
        e = self.edit
        name = original.operands[0]
        source = resources.XObject[name]
        stream = self.streams.get(e.key)
        if stream is None:
            stream = pikepdf.Stream(pdf, b"")
            stream.write(e.jpeg, filter=pikepdf.Name.DCTDecode)
            stream.Type = pikepdf.Name.XObject
            stream.Subtype = pikepdf.Name.Image
            stream.Width = e.width
            stream.Height = e.height
            stream.ColorSpace = pikepdf.Name.DeviceRGB
            stream.BitsPerComponent = 8
            for key in ("/SMask", "/Interpolate", "/Intent"):
                if key in source:
                    stream[key] = source[key]
            stream = pdf.make_indirect(stream)
            self.streams[e.key] = stream
        new_name = _free_name(resources.XObject, str(name)[1:] + "_clean")
        resources.XObject[new_name] = stream
        return [_op("Do", new_name), *self._text_layer(resources)]

    def _text_layer(self, resources: pikepdf.Dictionary) -> list:
        e = self.edit
        if not e.lines:
            return []
        if "/Font" not in resources:
            resources.Font = pikepdf.Dictionary()
        resources.Font[TEXT_FONT] = pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica, Encoding=pikepdf.Name.WinAnsiEncoding,
        )
        # Image pixel space, y down: the unit square the image is drawn in,
        # flipped and scaled. Glyphs get a negative y scale to stand upright.
        ops = [_op("q"), _op("cm", 1 / e.width, 0, 0, -1 / e.height, 0, 1), _op("BT"), _op("Tf", TEXT_FONT, 1)]
        for t in e.lines:
            if t.colour is None:
                ops.append(_op("Tr", 3))
            else:
                ops += [_op("Tr", 0), _op("rg", *t.colour)]
            ops.append(_op("Tm", t.size * t.scale_x, 0, 0, -t.size, t.x, t.baseline))
            ops.append(_op("Tj", pikepdf.String(t.text.encode("cp1252", "replace"))))
        return ops + [_op("ET"), _op("Q")]


def _free_name(names: pikepdf.Dictionary, base: str) -> pikepdf.Name:
    n = 1
    while pikepdf.Name(f"/{base}{n}") in names:
        n += 1
    return pikepdf.Name(f"/{base}{n}")


def _prefixes(patches: Patches) -> set[Chain]:
    out: set[Chain] = set()
    for chain in patches:
        for i in range(1, len(chain) + 1):
            out.add(chain[:i])
    return out


def apply_patches(pdf: pikepdf.Pdf, page: pikepdf.Page, patches: Patches) -> None:
    if not patches:
        return
    prefixes = _prefixes(patches)
    resources = inherited(page.obj, "/Resources")
    resources = _copy_resources(resources)
    ops = pikepdf.parse_content_stream(page)
    new_ops = _patch_ops(pdf, ops, (), resources, patches, prefixes)
    page.obj.Resources = resources
    page.obj.Contents = pdf.make_stream(pikepdf.unparse_content_stream(new_ops))


def _copy_resources(resources: pikepdf.Object | None) -> pikepdf.Dictionary:
    """A shallow copy whose /XObject and /Font subdictionaries can be
    changed freely."""
    out = pikepdf.Dictionary()
    if resources is not None:
        for key, value in resources.items():
            out[key] = value
        for sub in ("/XObject", "/Font"):
            if sub in resources:
                out[sub] = pikepdf.Dictionary({k: v for k, v in resources[sub].items()})
    return out


def _patch_ops(pdf, ops, chain: Chain, resources: pikepdf.Dictionary, patches: Patches, prefixes) -> list:
    own = patches.get(chain, {})
    out = []
    for idx, ins in enumerate(ops):
        if idx in own:
            for rep in own[idx]:
                if isinstance(rep, _DarkenMarker):
                    out.extend(rep.expand(ins))
                elif isinstance(rep, _ImageMarker):
                    out.extend(rep.expand(ins, pdf, resources))
                else:
                    out.append(rep)
            continue
        sub = chain + (idx,)
        if sub in prefixes and not isinstance(ins, pikepdf.ContentStreamInlineImage) and str(ins.operator) == "Do":
            new_name = _clone_form(pdf, ins.operands[0], sub, resources, patches, prefixes)
            if new_name is not None:
                out.append(_op("Do", new_name))
                continue
        out.append(ins)
    return out


def _clone_form(pdf, name, chain: Chain, resources: pikepdf.Dictionary, patches, prefixes) -> pikepdf.Name | None:
    xobjects = resources.get("/XObject")
    if xobjects is None or name not in xobjects:
        return None
    form = xobjects[name]
    inner_res = _copy_resources(form.get("/Resources", resources))
    ops = pikepdf.parse_content_stream(form)
    new_ops = _patch_ops(pdf, ops, chain, inner_res, patches, prefixes)
    clone = pdf.make_stream(pikepdf.unparse_content_stream(new_ops))
    for key, value in form.items():
        if key not in ("/Length", "/Filter", "/DecodeParms", "/Resources"):
            clone[key] = value
    clone.Resources = inner_res
    new_name = _free_name(xobjects, str(name)[1:] + "_nobg")
    xobjects[new_name] = clone
    return new_name
