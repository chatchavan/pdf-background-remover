"""Cleaning text backgrounds inside raster images (OCR with Apple Vision)."""

from __future__ import annotations

import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import pikepdf
import pymupdf
import pytest

from pdfbg.engine.classify import Rules
from pdfbg.engine.document import Document
from pdfbg.raster.clean import METHOD_OCR_TEXT, Region, find_colour_blocks
from pdfbg.raster.ocr import recognise
from pdfbg.raster.pdfimage import encode_jpeg, jpeg_quality
from tests.helpers import H, W, make_pdf

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision OCR is macOS only")

SAMPLES = Path(__file__).resolve().parent.parent / "sample"
RASTER = SAMPLES / "raster-background.pdf"
VECTOR = SAMPLES / "vector.pdf"
CLEAN = Rules(clean_images=True)


def image_array(path: Path, pno: int = 0) -> np.ndarray:
    """The image the page actually paints (the last one listed)."""
    doc = pymupdf.open(path)
    xref = doc[pno].get_images()[-1][0]
    pix = pymupdf.Pixmap(doc, xref)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[..., :3]


def ocr_text(img: np.ndarray, box) -> str:
    x0, y0, x1, y1 = box
    crop = np.ascontiguousarray(img[y0:y1, x0:x1])
    png = pymupdf.Pixmap(pymupdf.csRGB, crop.shape[1], crop.shape[0], crop.tobytes(), False).tobytes("png")
    return " ".join(line.text for line in recognise(png, crop.shape[1], crop.shape[0]))


def page_content(path: Path, pno: int = 0) -> bytes:
    with pikepdf.open(path) as pdf:  # keep the Pdf alive while reading
        return pdf.pages[pno].Contents.read_bytes()


def words(text: str) -> str:
    return re.sub(r"\s+", "", text)


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    doc = Document(RASTER)
    out = tmp_path_factory.mktemp("raster") / "out.pdf"
    doc.save(out, CLEAN)
    return doc, out


def test_one_region_per_sticky_note_and_near_white_kept(sample):
    doc, _ = sample
    regions = doc.image_regions(0)
    assert len(regions) == 6 and all(r.is_text for r in regions)
    plan = doc.plan(0, CLEAN)
    near_white = [r.index for r in regions if r.region.near_white]
    assert len(near_white) == 1
    assert set(plan.cleaned[regions[0].item_id]) == {r.index for r in regions} - set(near_white)
    assert len(doc.plan(0, Rules(clean_images=True, near_white=True)).cleaned[regions[0].item_id]) == 6


def test_off_by_default_and_overrides(sample):
    doc, _ = sample
    assert doc.plan(0, Rules()).cleaned == {}
    first = doc.image_regions(0)[0]
    plan = doc.plan(0, CLEAN, region_overrides={(0, first.item_id, first.index): False})
    assert first.index not in plan.cleaned[first.item_id]


def test_cleaned_notes_read_the_same_and_are_white(sample):
    doc, out = sample
    before, after = image_array(RASTER), image_array(out)
    for r in doc.image_regions(0):
        if r.region.near_white:
            continue
        reg: Region = r.region
        # Same text; cleaning may even fix a misread ("lest" → "Test").
        assert SequenceMatcher(None, words(ocr_text(after, reg.box)), words(ocr_text(before, reg.box))).ratio() >= 0.95
        x0, y0, x1, y1 = reg.box
        outside = np.ones((y1 - y0, x1 - x0), dtype=bool)
        for line in reg.lines:
            lx0, ly0, lx1, ly1 = line.box
            outside[ly0 - y0 : ly1 - y0, lx0 - x0 : lx1 - x0] = False
        white = after[y0:y1, x0:x1].min(axis=2) >= 245
        assert white[outside].mean() >= 0.95, reg.bg


def test_black_note_becomes_dark_on_white(sample):
    doc, out = sample
    after = image_array(out)
    black = next(r.region for r in doc.image_regions(0) if max(r.region.bg) < 60)
    x0, y0, x1, y1 = black.box
    crop = after[y0:y1, x0:x1].astype(int)
    assert np.median(crop) == 255
    assert crop.max(axis=2).min() < 80  # the text is now dark ink


def test_invisible_text_layer(sample):
    _, out = sample
    page = pymupdf.open(out)[0]
    assert page.get_text().count("sticky") >= 15
    assert re.search(rb"\b3 Tr", page_content(out))


def test_looks_like_cleaned_vector_reference(sample, tmp_path):
    """The cleaned raster page should look like the cleaned vector page
    (same layout, slightly different font)."""
    _, out = sample
    vec = Document(VECTOR).save(tmp_path / "vec.pdf", Rules())

    def grey(path) -> np.ndarray:
        p = pymupdf.open(path)[0]
        z = 160 / p.rect.width
        pix = p.get_pixmap(matrix=pymupdf.Matrix(z, z), colorspace=pymupdf.csGRAY)
        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width].astype(int)

    ref = grey(vec)
    raw, cleaned = grey(RASTER), grey(out)
    h = min(len(ref), len(raw))
    before = np.abs(ref[:h] - raw[:h]).mean()
    after = np.abs(ref[:h] - cleaned[:h]).mean()
    assert after < 2.5 and after < before / 2


def test_ocr_text_method_draws_visible_text(tmp_path):
    doc = Document(RASTER)
    out = doc.save(tmp_path / "ocr.pdf", Rules(clean_images=True, image_method=METHOD_OCR_TEXT))
    content = page_content(out)
    assert re.search(rb"\b0 Tr", content) and not re.search(rb"\b3 Tr", content)
    assert pymupdf.open(out)[0].get_text().count("sticky") >= 15


def text_image_pdf(path: Path) -> Path:
    """A JPEG of black text on a coloured card, drawn on two pages."""
    src = pymupdf.open()
    page = src.new_page(width=W, height=H)
    page.draw_rect(pymupdf.Rect(40, 40, 360, 260), color=None, fill=(0.95, 0.75, 0.3))
    page.insert_text((80, 140), "Quarterly report", fontsize=28)
    page.insert_text((80, 190), "Background check", fontsize=28)
    jpeg = page.get_pixmap(dpi=144).tobytes("jpeg", jpg_quality=80)
    pdf = pikepdf.new()
    img = pikepdf.Stream(pdf, b"")
    img.write(jpeg, filter=pikepdf.Name.DCTDecode)
    img.Type, img.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    img.Width, img.Height, img.BitsPerComponent = W * 2, H * 2, 8
    img.ColorSpace = pikepdf.Name.DeviceRGB
    pdf.close()
    content = f"q {W} 0 0 {H} 0 0 cm /Im1 Do Q".encode()
    tmp = make_pdf(path, [(content, {"font": False}), (content, {"font": False})])
    with pikepdf.open(tmp, allow_overwriting_input=True) as p:
        stream = pikepdf.Stream(p, b"")
        stream.write(jpeg, filter=pikepdf.Name.DCTDecode)
        for key, value in img.items():
            if key not in ("/Length", "/Filter"):
                stream[key] = value
        shared = p.make_indirect(stream)
        for pg in p.pages:
            pg.Resources.XObject = pikepdf.Dictionary(Im1=shared)
        p.save(tmp)
    return tmp


def test_shared_image_cleaned_once_and_original_quality(tmp_path):
    src = text_image_pdf(tmp_path / "card.pdf")
    doc = Document(src)
    regions = doc.image_regions(0)
    assert len(regions) == 1 and len(regions[0].region.lines) == 2
    out = doc.save(tmp_path / "out.pdf", CLEAN)
    with pikepdf.open(out) as p:
        used = [pg.Resources.XObject[n] for pg in p.pages for n in pg.Resources.XObject if "_clean" in str(n)]
        assert len(used) == 2 and used[0].objgen == used[1].objgen
        assert abs(jpeg_quality(used[0].read_raw_bytes()) - 80) <= 3
    after = image_array(out)
    x0, y0, x1, y1 = regions[0].region.box
    assert (after[y0:y1, x0:x1].min(axis=2) >= 245).mean() > 0.9
    assert "Quarterly report" in pymupdf.open(out)[1].get_text()


def test_image_removed_by_rules_is_not_cleaned(tmp_path):
    src = text_image_pdf(tmp_path / "card.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as p:
        p.pages[0].Resources.Font = pikepdf.Dictionary(F1=pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica))
        p.pages[0].Contents = p.make_stream(p.pages[0].Contents.read_bytes() + b" BT /F1 12 Tf 100 100 Td (x) Tj ET")
        p.save(src)
    doc = Document(src)
    plan = doc.plan(0, CLEAN)
    assert plan.removed and plan.cleaned == {}


def test_jpeg_quality_estimate():
    img = np.random.default_rng(1).integers(0, 255, (64, 64, 3), dtype=np.uint8)
    for q in (60, 75, 90):
        assert abs(jpeg_quality(encode_jpeg(img, q)) - q) <= 2


def test_colour_blocks_without_text():
    a = np.full((600, 800, 3), 255, np.uint8)
    a[100:300, 100:500] = (200, 60, 60)
    a[400:420, 600:700] = 0  # a thick rule, not a block
    blocks = find_colour_blocks(a, [])
    assert [b.box for b in blocks] == [(100, 100, 500, 300)]
    assert not blocks[0].is_text
