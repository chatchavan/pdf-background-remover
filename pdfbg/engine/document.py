"""The engine's public face: analyse pages, preview one page, save a copy.

Hand overrides are keyed by page number and shape id (`Item.id`, the
drawing order on that page), which stay the same for a given file.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from pdfbg.engine.classify import Rules, Shape, find_shapes, removed_ids, text_to_darken
from pdfbg.engine.geometry import Box
from pdfbg.engine.interpret import Item, crop_box, page_box, walk_page
from pdfbg.engine.rewrite import apply_patches, build_patches

Overrides = dict[tuple[int, int], bool]  # (page, shape id) -> remove?

SUFFIX = " (no background)"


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
class PagePlan:
    removed: set[int]
    darkened: set[int]


class Document:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.pdf = pikepdf.open(self.path)
        self._analyses: dict[int, PageAnalysis] = {}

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

    def plan(self, pno: int, rules: Rules, overrides: Overrides | None = None) -> PagePlan:
        a = self.analyse(pno)
        page_overrides = {sid: v for (p, sid), v in (overrides or {}).items() if p == pno}
        removed = removed_ids(a.shapes, rules, page_overrides)
        return PagePlan(removed, text_to_darken(a.items, a.shapes, removed, rules))

    def _apply(self, target: pikepdf.Pdf, target_page: int, pno: int, plan: PagePlan) -> None:
        patches = build_patches(self.analyse(pno).items, plan.removed, plan.darkened)
        apply_patches(target, target.pages[target_page], patches)

    def preview_bytes(self, pno: int, rules: Rules, overrides: Overrides | None = None) -> bytes:
        """A one-page PDF of page `pno` with the plan applied."""
        out = pikepdf.new()
        out.pages.append(self.pdf.pages[pno])
        self._apply(out, 0, pno, self.plan(pno, rules, overrides))
        buf = io.BytesIO()
        out.save(buf)
        return buf.getvalue()

    def save(self, dest: str | Path, rules: Rules, overrides: Overrides | None = None) -> Path:
        """Write the whole document with every page's plan applied. Never
        writes over the source file."""
        dest = Path(dest)
        if dest.resolve() == self.path.resolve():
            raise ValueError("refusing to overwrite the original PDF")
        with pikepdf.open(self.path) as fresh:
            for pno in range(len(fresh.pages)):
                plan = self.plan(pno, rules, overrides)
                patches = build_patches(self.analyse(pno).items, plan.removed, plan.darkened)
                apply_patches(fresh, fresh.pages[pno], patches)
            tmp = dest.with_name(dest.name + ".part")
            fresh.save(tmp)
        tmp.replace(dest)
        return dest
