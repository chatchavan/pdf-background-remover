"""Patching content streams by the locations `interpret.py` recorded.

- A removed fill keeps its path but paints nothing (`f` → `n`), and a fill
  that is also stroked keeps its outline (`B` → `S`, `b` → `s`).
- A removed shading (`sh`), image (`Do`) or inline image is dropped.
- Darkened text gets `0 g` (and `0 G` when stroked) before its showing
  operator and the original colour operators after it.

A Form XObject with patches inside is cloned for that one `Do`, and the
clone gets a new resource name. The original stays as it was, because other
pages or other placements may use it unchanged.
"""

from __future__ import annotations

import pikepdf

from pdfbg.engine.interpret import Item, inherited

Instr = pikepdf.ContentStreamInstruction
Chain = tuple[int, ...]
# op index -> instructions that replace the original one
Patches = dict[Chain, dict[int, list]]

FILL_TO_NO_FILL = {"f": "n", "F": "n", "f*": "n", "B": "S", "B*": "S", "b": "s", "b*": "s"}


def _op(name: str, *operands) -> Instr:
    return Instr(list(operands), pikepdf.Operator(name))


def build_patches(items: list[Item], remove: set[int], darken: set[int]) -> Patches:
    patches: Patches = {}
    for it in items:
        chain, idx = it.loc
        if it.id in remove:
            if it.kind in ("fill", "shading") and it.operator in FILL_TO_NO_FILL:
                patches.setdefault(chain, {})[idx] = [_op(FILL_TO_NO_FILL[it.operator])]
            else:  # sh, image Do, inline image
                patches.setdefault(chain, {})[idx] = []
        elif it.id in darken:
            patches.setdefault(chain, {})[idx] = [_DarkenMarker(it)]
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
    """A shallow copy whose /XObject subdictionary can be changed freely."""
    out = pikepdf.Dictionary()
    if resources is not None:
        for key, value in resources.items():
            out[key] = value
        if "/XObject" in resources:
            out.XObject = pikepdf.Dictionary({k: v for k, v in resources.XObject.items()})
    return out


def _patch_ops(pdf, ops, chain: Chain, resources: pikepdf.Dictionary, patches: Patches, prefixes) -> list:
    own = patches.get(chain, {})
    out = []
    for idx, ins in enumerate(ops):
        if idx in own:
            for rep in own[idx]:
                out.extend(rep.expand(ins) if isinstance(rep, _DarkenMarker) else [rep])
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
    base = str(name)[1:]
    n = 1
    while pikepdf.Name(f"/{base}_nobg{n}") in xobjects:
        n += 1
    new_name = pikepdf.Name(f"/{base}_nobg{n}")
    xobjects[new_name] = clone
    return new_name
