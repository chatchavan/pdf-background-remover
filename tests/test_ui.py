"""Headless checks of the window and of overlay coordinates."""

from __future__ import annotations

import os
import shutil
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pikepdf  # noqa: E402
import pymupdf  # noqa: E402
import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfbg.engine.document import Document, output_path  # noqa: E402
from pdfbg.ui.coords import pdf_to_view, shape_path  # noqa: E402
from tests.helpers import make_pdf  # noqa: E402
from tests.test_engine import SAMPLE  # noqa: E402
from tests.test_raster import RASTER  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_overlay_matches_rendered_pixels_on_rotated_and_cropped_pages(tmp_path, rotate):
    src = make_pdf(tmp_path / "rot.pdf", [(b"0.2 0.5 0.8 rg 50 60 120 40 re f", {})])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        page = pdf.pages[0].obj
        page.Rotate = rotate
        page.CropBox = [20, 10, 380, 290]
        pdf.save(src)
    analysis = Document(src).analyse(0)
    page = pymupdf.open(src)[0]
    rect = shape_path(analysis.shapes[0], pdf_to_view(page, analysis.crop)).boundingRect()
    pix = page.get_pixmap(dpi=72, alpha=False)
    blue = [(x, y) for y in range(pix.height) for x in range(pix.width) if pix.pixel(x, y)[2] > 150 > pix.pixel(x, y)[0] + 50]
    expected = (min(p[0] for p in blue), min(p[1] for p in blue), max(p[0] for p in blue) + 1, max(p[1] for p in blue) + 1)
    got = (rect.left(), rect.top(), rect.right(), rect.bottom())
    assert got == pytest.approx(tuple(expected), abs=1)


def test_window_open_toggle_pick_and_save(app, tmp_path):
    from pdfbg.ui.main_window import MainWindow

    src = tmp_path / SAMPLE.name
    shutil.copy(SAMPLE, src)
    w = MainWindow()
    w.show()
    w.open_file(str(src))
    assert "4 of 9 shapes removed" in w.panel.summary.text()

    cell = min(s.id for s in w._shapes() if s.under_content)
    w._shape_clicked(cell)  # keep one cell by hand
    assert w.overrides == {(0, cell): False}
    assert "3 of 9" in w.panel.summary.text()
    w._shape_clicked(cell)  # and back to the rules
    assert w.overrides == {}

    rule = next(s for s in w._shapes() if not s.under_content)
    w.panel.pick_btn.setChecked(True)
    w._shape_clicked(rule.id)  # pick black: every rule goes
    assert not w.panel.pick_btn.isChecked()
    assert "9 of 9" in w.panel.summary.text()

    w.panel.show_marks.setChecked(False)
    w._save()
    out = pymupdf.open(output_path(src))[0]
    assert not [d for d in out.get_drawings() if d.get("fill") and d["rect"].width > 300 and "annot" not in str(d)]
    assert len(list(out.annots())) == len(list(pymupdf.open(SAMPLE)[0].annots())) > 0
    w.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision OCR is macOS only")
def test_window_cleans_image_regions(app, tmp_path):
    from pdfbg.ui.main_window import MainWindow
    from pdfbg.ui.page_view import ShapeState

    src = tmp_path / RASTER.name
    shutil.copy(RASTER, src)
    w = MainWindow()
    w.show()
    w.open_file(str(src))
    assert not [o for o in w.before.overlays if isinstance(o.key, tuple)]  # OCR only when switched on
    assert not w.panel.image_method.isEnabled()

    w.panel.clean_images.setChecked(True)
    regions = {o.key: o for o in w.before.overlays if isinstance(o.key, tuple)}
    assert len(regions) == 6
    assert "5 of 6 image regions cleaned" in w.panel.summary.text()
    states = [o.state for o in regions.values()]
    assert states.count(ShapeState.CLEANED_BY_RULE) == 5 and states.count(ShapeState.KEPT) == 1

    # A click inside a note hits its region, not the page-sized image.
    key = next(k for k, o in regions.items() if o.state is ShapeState.CLEANED_BY_RULE)
    centre = regions[key].path().boundingRect().center()
    assert w.before.shape_at(centre) == key
    w._shape_clicked(key)
    assert w.region_overrides == {(0, *key): False}
    assert regions[key].state is ShapeState.KEPT_BY_HAND
    assert "4 of 6" in w.panel.summary.text()

    w._save()
    assert pymupdf.open(output_path(src))[0].get_text().count("sticky") >= 10
    w._shape_clicked(key)
    assert w.region_overrides == {}
    w.close()
