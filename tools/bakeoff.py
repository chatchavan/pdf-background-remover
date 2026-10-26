"""WP5 bake-off: render each text region of a raster PDF with every
cleaning method side by side, to choose a method by eye.

    .venv/bin/python tools/bakeoff.py sample/raster-background.pdf docs-dev/bakeoff/bakeoff.png
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pdfbg.raster.clean import (  # noqa: E402
    Region,
    clean_blank,
    clean_mask,
    clean_unmix,
    find_text_regions,
    whiten_shadow,
)
from pdfbg.raster.ocr import recognise  # noqa: E402

CELL_H = 260
GAP = 16
LABEL_H = 28
COLUMNS = ["Original", "a. Colour mask", "b. Unmix + re-ink", "c. OCR text"]


def to_array(pix: pymupdf.Pixmap) -> np.ndarray:
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[..., :3].copy()


def to_pixmap(a: np.ndarray) -> pymupdf.Pixmap:
    a = np.ascontiguousarray(a)
    return pymupdf.Pixmap(pymupdf.csRGB, a.shape[1], a.shape[0], a.tobytes(), False)


def crop(a: np.ndarray, box, margin: int) -> np.ndarray:
    x0, y0, x1, y1 = box
    h, w, _ = a.shape
    return a[max(0, y0 - margin) : min(h, y1 + margin), max(0, x0 - margin) : min(w, x1 + margin)]


def ocr_text_render(blank: np.ndarray, region: Region, origin: tuple[int, int]) -> pymupdf.Pixmap:
    """Draw the OCR lines in Helvetica over the whitened crop, each line
    fitted to its box, in the print ink colour."""
    doc = pymupdf.open()
    h, w, _ = blank.shape
    page = doc.new_page(width=w, height=h)
    page.insert_image(page.rect, pixmap=to_pixmap(blank))
    ox, oy = origin
    colour = tuple(c / 255 for c in region.print_ink)
    for line in region.lines:
        x0, y0, x1, y1 = line.box
        size = (y1 - y0) * 0.78
        width = pymupdf.get_text_length(line.text, "helv", size)
        if width > (x1 - x0):
            size *= (x1 - x0) / width
            width = x1 - x0
        cx = (x0 + x1) / 2 - ox
        page.insert_text(((cx - width / 2), y1 - oy - (y1 - y0) * 0.22), line.text,
                         fontname="helv", fontsize=size, color=colour)
    return page.get_pixmap(alpha=False)


def main(src: str, dest: str) -> None:
    doc = pymupdf.open(src)
    page = doc[0]
    xref = page.get_images()[0][0]
    info = doc.extract_image(xref)
    img = to_array(pymupdf.Pixmap(info["image"]))
    t = time.time()
    lines = recognise(info["image"], info["width"], info["height"])
    regions = find_text_regions(img, lines)
    print(f"OCR + regions: {time.time() - t:.1f} s, {len(lines)} lines, {len(regions)} regions")

    rows = []
    for r in regions:
        margin = int(min(r.box[2] - r.box[0], r.box[3] - r.box[1]) * 0.12)
        origin = (max(0, r.box[0] - margin), max(0, r.box[1] - margin))
        masked = whiten_shadow(clean_mask(img, r), r)
        unmixed = whiten_shadow(clean_unmix(img, r), r)
        blank = whiten_shadow(clean_blank(img, r), r)
        cells = [
            to_pixmap(crop(img, r.box, margin)),
            to_pixmap(crop(masked, r.box, margin)),
            to_pixmap(crop(unmixed, r.box, margin)),
            ocr_text_render(crop(blank, r.box, margin), r, origin),
        ]
        rows.append(cells)

    scale = CELL_H / max(c.height for row in rows for c in row)
    cell_w = max(c.width for row in rows for c in row) * scale
    out = pymupdf.open()
    W = GAP + len(COLUMNS) * (cell_w + GAP)
    H = LABEL_H + GAP + len(rows) * (CELL_H + GAP)
    sheet = out.new_page(width=W, height=H)
    sheet.draw_rect(sheet.rect, color=None, fill=(0.82, 0.82, 0.82))
    for i, name in enumerate(COLUMNS):
        sheet.insert_text((GAP + i * (cell_w + GAP), LABEL_H - 6), name, fontsize=18, fontname="hebo")
    for j, row in enumerate(rows):
        y = LABEL_H + GAP + j * (CELL_H + GAP)
        for i, cell in enumerate(row):
            x = GAP + i * (cell_w + GAP)
            sheet.insert_image(pymupdf.Rect(x, y, x + cell.width * scale, y + cell.height * scale), pixmap=cell)
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    sheet.get_pixmap(dpi=96, alpha=False).save(dest)
    print("wrote", dest)


if __name__ == "__main__":
    main(*sys.argv[1:3])
