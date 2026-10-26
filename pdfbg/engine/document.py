"""The engine's public face: analyse pages, preview one page, save a copy.

Hand overrides are keyed by page number and shape id (`Item.id`, the
drawing order on that page), which stay the same for a given file. Raster
regions (with "Clean text in images" on) have their own overrides, keyed by
page, image item id and region index.
"""

from __future__ import annotations

import io
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pikepdf
import pymupdf

from pdfbg.engine.classify import Rules, Shape, find_shapes, removed_ids, text_to_darken
from pdfbg.engine.geometry import Box
from pdfbg.engine.interpret import Item, crop_box, page_box, walk_page
from pdfbg.engine.rewrite import ImageEdit, apply_patches, build_patches
from pdfbg.raster.clean import Region

Overrides = dict[tuple[int, int], bool]  # (page, shape id) -> remove?
RegionOverrides = dict[tuple[int, int, int], bool]  # (page, image item id, region index) -> clean?

SUFFIX = " (no background)"
EDIT_CACHE = 8  # cleaned images kept for quick preview refreshes


def output_path(src: str | Path) -> Path:
    p = Path(src)
    return p.with_name(p.stem + SUFFIX + p.suffix)


@dataclass
class PageAnalysis:
    items: list[Item]
    shapes: list[Shape]
    box: Box  # MediaBox, PDF user space
    crop: Box  # CropBox within it: the area a viewer shows

    def shape(self, shape_id: int) -> Shape:
        return next(s for s in self.shapes if s.id == shape_id)


@dataclass
class ImageRegion:
    """A region of a raster image placed on a page."""

    item_id: int
    index: int  # in the image's region list
    region: Region
    box: Box  # page space

    @property
    def is_text(self) -> bool:
        return self.region.is_text


def region_rule(region: Region, rules: Rules) -> bool:
    """Whether a region is cleaned when there is no hand override."""
    return rules.clean_images and (not region.near_white or rules.near_white)


@dataclass
class PagePlan:
    removed: set[int]
    darkened: set[int]
    cleaned: dict[int, tuple[int, ...]] = field(default_factory=dict)  # image item id -> region indices


class Document:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.pdf = pikepdf.open(self.path)
        self._analyses: dict[int, PageAnalysis] = {}
        self._fitz: pymupdf.Document | None = None
        self._regions: dict[tuple[int, int], list[Region]] = {}  # image object id -> regions
        self._quality: dict[tuple[int, int], int] = {}
        self._decoded: tuple[tuple[int, int], np.ndarray | None] | None = None  # the last decoded image
        self._edits: OrderedDict[tuple, ImageEdit] = OrderedDict()

    @property
    def page_count(self) -> int:
        return len(self.pdf.pages)

    def analyse(self, pno: int) -> PageAnalysis:
        if pno not in self._analyses:
            page = self.pdf.pages[pno]
            box = page_box(page.obj)
            items = walk_page(page)
            self._analyses[pno] = PageAnalysis(items, find_shapes(items, box), box, crop_box(page.obj))
        return self._analyses[pno]

    def plan(self, pno: int, rules: Rules, overrides: Overrides | None = None,
             region_overrides: RegionOverrides | None = None) -> PagePlan:
        a = self.analyse(pno)
        page_overrides = {sid: v for (p, sid), v in (overrides or {}).items() if p == pno}
        removed = removed_ids(a.shapes, rules, page_overrides)
        cleaned: dict[int, tuple[int, ...]] = {}
        if rules.clean_images:
            for r in self.image_regions(pno, removed):
                if (region_overrides or {}).get((pno, r.item_id, r.index), region_rule(r.region, rules)):
                    cleaned[r.item_id] = cleaned.get(r.item_id, ()) + (r.index,)
        return PagePlan(removed, text_to_darken(a.items, a.shapes, removed, rules), cleaned)

    # ---- raster images

    def _image(self, ref: tuple[int, int]) -> np.ndarray | None:
        from pdfbg.raster.pdfimage import decode

        if self._decoded is None or self._decoded[0] != ref:
            self._decoded = (ref, decode(self._fitz_doc(), ref[0]))
        return self._decoded[1]

    def _fitz_doc(self) -> pymupdf.Document:
        if self._fitz is None:
            self._fitz = pymupdf.open(self.path)
        return self._fitz

    def image_regions(self, pno: int, removed: set[int] | None = None) -> list[ImageRegion]:
        """Regions of the raster images on page `pno` that are not removed
        whole. Runs OCR the first time an image is seen."""
        from pdfbg.raster.pdfimage import find_regions

        out = []
        for it in self.analyse(pno).items:
            if it.kind != "image" or it.ref is None or it.matrix is None or it.id in (removed or ()):
                continue
            if it.ref not in self._regions:
                img = self._image(it.ref)
                self._regions[it.ref] = [] if img is None else find_regions(self._fitz_doc(), it.ref[0], img)
            regions = self._regions[it.ref]
            if not regions:
                continue
            img = self._image(it.ref)
            h, w, _ = img.shape  # type: ignore[union-attr]
            for i, r in enumerate(regions):
                x0, y0, x1, y1 = r.box
                unit = Box(x0 / w, 1 - y1 / h, x1 / w, 1 - y0 / h)
                out.append(ImageRegion(it.id, i, r, unit.transformed(it.matrix).intersect(it.bbox)))
        return out

    def _image_edits(self, pno: int, plan: PagePlan, method: str) -> dict[int, ImageEdit]:
        from pdfbg.raster.pdfimage import make_edit, original_quality

        items = {it.id: it for it in self.analyse(pno).items}
        edits = {}
        for item_id, indices in plan.cleaned.items():
            ref = items[item_id].ref
            assert ref is not None
            key = (ref, indices, method)
            if key not in self._edits:
                if ref not in self._quality:
                    self._quality[ref] = original_quality(self._fitz_doc(), ref[0])
                regions = [self._regions[ref][i] for i in indices]
                self._edits[key] = make_edit(key, self._image(ref), regions, method, self._quality[ref])
                while len(self._edits) > EDIT_CACHE:
                    self._edits.popitem(last=False)
            self._edits.move_to_end(key)
            edits[item_id] = self._edits[key]
        return edits

    def _apply(self, target: pikepdf.Pdf, target_page: int, pno: int, plan: PagePlan,
               method: str, streams: dict) -> None:
        images = self._image_edits(pno, plan, method) if plan.cleaned else None
        patches = build_patches(self.analyse(pno).items, plan.removed, plan.darkened, images, streams)
        apply_patches(target, target.pages[target_page], patches)

    # ---- output

    def preview_bytes(self, pno: int, rules: Rules, overrides: Overrides | None = None,
                      region_overrides: RegionOverrides | None = None) -> bytes:
        """A one-page PDF of page `pno` with the plan applied."""
        out = pikepdf.new()
        out.pages.append(self.pdf.pages[pno])
        self._apply(out, 0, pno, self.plan(pno, rules, overrides, region_overrides), rules.image_method, {})
        buf = io.BytesIO()
        out.save(buf)
        return buf.getvalue()

    def save(self, dest: str | Path, rules: Rules, overrides: Overrides | None = None,
             region_overrides: RegionOverrides | None = None) -> Path:
        """Write the whole document with every page's plan applied. Never
        writes over the source file."""
        dest = Path(dest)
        if dest.resolve() == self.path.resolve():
            raise ValueError("refusing to overwrite the original PDF")
        streams: dict = {}  # one new image stream per cleaned image, shared by its placements
        with pikepdf.open(self.path) as fresh:
            for pno in range(len(fresh.pages)):
                plan = self.plan(pno, rules, overrides, region_overrides)
                self._apply(fresh, pno, pno, plan, rules.image_method, streams)
            tmp = dest.with_name(dest.name + ".part")
            fresh.save(tmp)
        tmp.replace(dest)
        return dest
