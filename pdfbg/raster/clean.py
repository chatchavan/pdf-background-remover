"""Finding text regions in a raster image and cleaning their background.

All functions work on HxWx3 uint8 RGB numpy arrays, boxes are pixel
(x0, y0, x1, y1) with top-left origin and exclusive x1/y1.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from pdfbg.raster.ocr import OcrLine

Box = tuple[int, int, int, int]
RGB = tuple[int, int, int]

NEAR_TOL = 28  # max channel difference to count as "background colour"
GROW_STEP = 4  # px per growth step
GROW_FRACTION = 0.9  # a new strip must be this much background to grow into
LIGHT_INK = 0.6  # ink lighter than this luminance (0..1) prints as black
SHADOW_MAX_CHROMA = 24
SHADOW_MIN_LUMA = 110
NEAR_WHITE = 242  # 0.95, as for vector fills
PAGE_WHITE = 250  # a background this light (every channel) is the page itself


@dataclass
class Region:
    box: Box
    bg: RGB
    ink: RGB
    lines: list[OcrLine] = field(default_factory=list)

    @property
    def is_text(self) -> bool:
        """False for a flat colour block without text."""
        return bool(self.lines)

    @property
    def near_white(self) -> bool:
        return min(self.bg) >= NEAR_WHITE

    @property
    def print_ink(self) -> RGB:
        """Ink colour in the output: the original, unless it is light."""
        return (0, 0, 0) if luma(self.ink) > LIGHT_INK else self.ink


def luma(c) -> float:
    return (0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]) / 255


def _clip(box: Box, w: int, h: int) -> Box:
    x0, y0, x1, y1 = box
    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def background_colour(img: np.ndarray, box: Box) -> RGB:
    """The most common colour around and inside a text box: text covers a
    minority of its own box, so the mode is the background."""
    h, w, _ = img.shape
    x0, y0, x1, y1 = box
    pad = max(4, (y1 - y0) // 3)
    x0, y0, x1, y1 = _clip((x0 - pad, y0 - pad, x1 + pad, y1 + pad), w, h)
    px = img[y0:y1, x0:x1].reshape(-1, 3)
    bins = (px >> 3).astype(np.int32)
    keys = bins[:, 0] * 1024 + bins[:, 1] * 32 + bins[:, 2]
    values, counts = np.unique(keys, return_counts=True)
    top = values[np.argmax(counts)]
    return tuple(int(v) for v in px[keys == top].mean(axis=0).round())  # type: ignore[return-value]


def tolerance(bg: RGB) -> int:
    """Colour tolerance around a background. A near-white background
    needs a tight one, or the region grows into the white page."""
    return int(min(NEAR_TOL, max(4, (255 - min(bg)) / 2)))


def near_mask(img: np.ndarray, colour: RGB, tol: int = NEAR_TOL) -> np.ndarray:
    diff = np.abs(img.astype(np.int16) - np.array(colour, dtype=np.int16))
    return diff.max(axis=2) <= tol


def grow(img: np.ndarray, box: Box, colour: RGB, tol: int) -> Box:
    """Grow a box outwards while the strip just outside each side is
    background coloured: finds the rectangle of colour around the text.
    Only the strips are compared, never the whole image."""
    h, w, _ = img.shape
    x0, y0, x1, y1 = _clip(box, w, h)
    s = GROW_STEP

    def background(strip: np.ndarray) -> bool:
        return strip.size > 0 and near_mask(strip, colour, tol).mean() >= GROW_FRACTION

    changed = True
    while changed:
        changed = False
        if x0 - s >= 0 and background(img[y0:y1, x0 - s : x0]):
            x0 -= s
            changed = True
        if x1 + s <= w and background(img[y0:y1, x1 : x1 + s]):
            x1 += s
            changed = True
        if y0 - s >= 0 and background(img[y0 - s : y0, x0:x1]):
            y0 -= s
            changed = True
        if y1 + s <= h and background(img[y1 : y1 + s, x0:x1]):
            y1 += s
            changed = True
    return x0, y0, x1, y1


def _overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _same(a: RGB, b: RGB, tol: int = NEAR_TOL) -> bool:
    return max(abs(x - y) for x, y in zip(a, b)) <= tol


def find_text_regions(img: np.ndarray, lines: list[OcrLine]) -> list[Region]:
    """One region per block of background colour holding OCR lines. Lines
    on the plain white page get none."""
    regions: list[Region] = []
    for line in lines:
        bg = background_colour(img, line.box)
        if min(bg) >= PAGE_WHITE:
            continue
        box = grow(img, line.box, bg, tolerance(bg))
        for r in regions:
            if _same(r.bg, bg) and _overlap(r.box, box):
                r.box = (min(r.box[0], box[0]), min(r.box[1], box[1]), max(r.box[2], box[2]), max(r.box[3], box[3]))
                r.lines.append(line)
                break
        else:
            regions.append(Region(box, bg, (0, 0, 0), [line]))
    for r in regions:
        r.ink = ink_colour(img, r)
    return regions


def ink_colour(img: np.ndarray, region: Region) -> RGB:
    """Median of the pixels farthest from the background inside the text lines."""
    samples = []
    for line in region.lines:
        x0, y0, x1, y1 = line.box
        samples.append(img[y0:y1, x0:x1].reshape(-1, 3))
    px = np.concatenate(samples).astype(np.int16)
    dist = np.abs(px - np.array(region.bg, dtype=np.int16)).max(axis=1)
    far = px[dist >= max(1, dist.max()) * 0.7]
    return tuple(int(v) for v in np.median(far, axis=0))  # type: ignore[return-value]


# Flat colour blocks without text: the image is cut into cells, flat cells
# of similar colour are joined, and a join that is big and nearly fills its
# bounding box is a block.
BLOCK_CELLS = 400  # cells along the longer image side
BLOCK_CELL_FLAT = 12  # max channel spread inside a flat cell
BLOCK_JOIN = 10  # max mean difference between neighbouring cells (gradients)
BLOCK_MIN_AREA = 0.002  # of the image
BLOCK_MIN_FILL = 0.85  # of the block's bounding box
BLOCK_MIN_SIDE = 0.05  # of the shorter image side: thick rules and bars are not blocks


def find_colour_blocks(img: np.ndarray, taken: list[Region]) -> list[Region]:
    """Flat, non-white rectangles that no text region already covers."""
    h, w, _ = img.shape
    step = max(1, max(h, w) // 2000)  # sample big images sparsely
    small = img[::step, ::step]
    c = max(4, max(small.shape[:2]) // BLOCK_CELLS)
    gh, gw = small.shape[0] // c, small.shape[1] // c
    if gh < 2 or gw < 2:
        return []
    cells = small[: gh * c, : gw * c].reshape(gh, c, gw, c, 3)
    mean = cells.mean(axis=(1, 3))
    spread = (cells.max(axis=(1, 3)).astype(np.int16) - cells.min(axis=(1, 3))).max(axis=2)
    flat = (spread <= BLOCK_CELL_FLAT) & (mean.min(axis=2) < NEAR_WHITE)
    seen = np.zeros_like(flat)
    blocks: list[Region] = []
    for j, i in zip(*np.nonzero(flat)):
        if seen[j, i]:
            continue
        seen[j, i] = True
        stack, members = [(j, i)], []
        while stack:
            y, x = stack.pop()
            members.append((y, x))
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if (0 <= ny < gh and 0 <= nx < gw and flat[ny, nx] and not seen[ny, nx]
                        and np.abs(mean[ny, nx] - mean[y, x]).max() <= BLOCK_JOIN):
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        ys, xs = zip(*members)
        y0, y1, x0, x1 = min(ys), max(ys) + 1, min(xs), max(xs) + 1
        if (len(members) < BLOCK_MIN_AREA * gh * gw
                or len(members) < BLOCK_MIN_FILL * (y1 - y0) * (x1 - x0)
                or min(y1 - y0, x1 - x0) < BLOCK_MIN_SIDE * min(gh, gw)):
            continue
        k = c * step
        box = (int(x0) * k, int(y0) * k, min(w, int(x1) * k), min(h, int(y1) * k))
        if any(_overlap(box, r.box) for r in taken):
            continue
        bg = tuple(int(v) for v in np.median(mean[ys, xs], axis=0).round())
        blocks.append(Region(box, bg, bg))  # type: ignore[arg-type]
    return blocks


# ---- methods ---------------------------------------------------------

def clean_mask(img: np.ndarray, region: Region) -> np.ndarray:
    """Hard colour masking: background-coloured pixels become white."""
    out = img.copy()
    x0, y0, x1, y1 = region.box
    sub = out[y0:y1, x0:x1]
    sub[near_mask(sub, region.bg, tolerance(region.bg))] = 255
    return out


def clean_unmix(img: np.ndarray, region: Region) -> np.ndarray:
    """Each pixel as a blend of background and ink: redraw its ink share
    on white, in the print ink colour."""
    out = img.copy()
    x0, y0, x1, y1 = region.box
    sub = out[y0:y1, x0:x1].astype(np.float32)
    bg = np.array(region.bg, dtype=np.float32)
    v = np.array(region.ink, dtype=np.float32) - bg
    denom = float(v @ v) or 1.0
    alpha = ((sub - bg) @ v) / denom
    # Clamp the noisy ends so paper is pure white and stems are solid.
    alpha = np.clip((alpha - 0.12) / 0.76, 0.0, 1.0)[..., None]
    ink = np.array(region.print_ink, dtype=np.float32)
    out[y0:y1, x0:x1] = (255.0 * (1 - alpha) + ink * alpha).round().astype(np.uint8)
    return out


def clean_blank(img: np.ndarray, region: Region) -> np.ndarray:
    """Whiten the whole region; the OCR text is drawn on top elsewhere."""
    out = img.copy()
    x0, y0, x1, y1 = region.box
    out[y0:y1, x0:x1] = 255
    return out


def whiten_shadow(img: np.ndarray, region: Region, margin_ratio: float = 0.12) -> np.ndarray:
    """Light, grey pixels in a ring around the region (drop shadows,
    anti-aliased edges) become white."""
    h, w, _ = img.shape
    x0, y0, x1, y1 = region.box
    m = max(4, int(min(x1 - x0, y1 - y0) * margin_ratio))
    X0, Y0, X1, Y1 = _clip((x0 - m, y0 - m, x1 + m, y1 + m), w, h)
    out = img.copy()
    sub = out[Y0:Y1, X0:X1]
    s = sub.astype(np.int16)
    chroma = s.max(axis=2) - s.min(axis=2)
    lum = (0.299 * s[..., 0] + 0.587 * s[..., 1] + 0.114 * s[..., 2])
    ring = np.ones(sub.shape[:2], dtype=bool)
    ring[y0 - Y0 : y1 - Y0, x0 - X0 : x1 - X0] = False
    shadow = (chroma <= SHADOW_MAX_CHROMA) & (lum >= SHADOW_MIN_LUMA)
    sub[ring & (shadow | _blend_of_bg_and_white(s, region.bg))] = 255
    return out


def _blend_of_bg_and_white(px: np.ndarray, bg: RGB, max_residual: float = 30.0) -> np.ndarray:
    """Pixels on the line from the region colour to white: the anti-aliased
    rim of the coloured block, which lies just outside the grown box."""
    white = np.array([255.0, 255.0, 255.0])
    d = np.array(bg, dtype=np.float32) - white
    dd = float(d @ d)
    if dd < 1:
        return np.zeros(px.shape[:2], dtype=bool)
    p = px.astype(np.float32) - white
    t = np.clip((p @ d) / dd, 0.0, 1.0)
    residual = np.linalg.norm(p - t[..., None] * d, axis=2)
    return residual <= max_residual


METHOD_UNMIX = "unmix"
METHOD_OCR_TEXT = "ocr_text"


def clean_image(img: np.ndarray, regions: list[Region], method: str) -> np.ndarray:
    """All given regions cleaned with one method, plus their shadow rings.
    Colour blocks have no ink to keep and are masked."""
    out = img
    for r in regions:
        if not r.is_text:
            out = clean_mask(out, r)
        elif method == METHOD_OCR_TEXT:
            out = clean_blank(out, r)
        else:
            out = clean_unmix(out, r)
    for r in regions:
        out = whiten_shadow(out, r)
    return out
