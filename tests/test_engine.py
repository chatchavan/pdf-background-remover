from __future__ import annotations

from pathlib import Path

import pikepdf
import pymupdf
import pytest

from pdfbg.engine.classify import Rules
from pdfbg.engine.document import Document, output_path
from tests.helpers import H, W, axial_shading, form, gray_image, make_pdf, pixel, render

SAMPLE = Path(__file__).parent.parent / "sample" / "table with background + annotations.pdf"

TEXT = b"BT /F1 24 Tf 60 140 Td (Hello background) Tj ET"


def kinds(doc: Document, pno: int = 0) -> dict[int, str]:
    return {s.id: s.kind for s in doc.analyse(pno).shapes}


def is_dark(rgb) -> bool:
    return max(rgb) < 80


def is_white(rgb) -> bool:
    return min(rgb) > 245


# ---- classification -------------------------------------------------

def test_dark_slide_background_removed_and_white_text_darkened(tmp_path):
    src = make_pdf(tmp_path / "slide.pdf", [(
        b"0.1 0.1 0.3 rg 0 0 400 300 re f 1 1 1 rg " + TEXT, {},
    )])
    doc = Document(src)
    plan = doc.plan(0, Rules())
    assert plan.removed == {0}
    assert len(plan.darkened) == 1
    pix = render(doc.save(output_path(src), Rules()))
    assert is_white(pixel(pix, 20, 20))  # background gone
    text_box = pymupdf.open(output_path(src))[0].search_for("Hello")[0]
    crop = pymupdf.open(output_path(src))[0].get_pixmap(clip=text_box, dpi=144)
    assert min(sum(crop.pixel(x, y)) for x in range(crop.width) for y in range(crop.height)) < 100


def test_light_text_on_kept_dark_fill_is_not_darkened(tmp_path):
    src = make_pdf(tmp_path / "keep.pdf", [(b"0.1 0.1 0.3 rg 0 0 400 300 re f 1 1 1 rg " + TEXT, {})])
    doc = Document(src)
    plan = doc.plan(0, Rules(under_content=False))
    assert plan.removed == set()
    assert plan.darkened == set()


def test_fills_without_content_on_top_are_kept(tmp_path):
    # Two "chart bars" and a thin rule: nothing drawn over them.
    src = make_pdf(tmp_path / "bars.pdf", [(
        b"0.8 0.2 0.2 rg 50 50 40 150 re f 0.2 0.2 0.8 rg 120 50 40 100 re f 0 g 40 49 200 1 re f", {},
    )])
    assert Document(src).plan(0, Rules()).removed == set()


def test_table_rule_over_cell_edge_does_not_make_it_background(tmp_path):
    # A cell, then a full-width rule along its top edge: the rule is not
    # mostly inside the cell, and is about the cell's width anyway.
    src = make_pdf(tmp_path / "rule.pdf", [(b"0.9 0.9 1 rg 40 100 300 100 re f 0 g 40 199.5 300 1 re f", {})])
    assert Document(src).plan(0, Rules()).removed == set()


def test_fill_and_stroke_keeps_outline(tmp_path):
    src = make_pdf(tmp_path / "box.pdf", [(
        b"0 0 1 RG 4 w 1 1 0.6 rg 40 100 320 100 re B 0 g " + TEXT, {},
    )])
    doc = Document(src)
    assert doc.plan(0, Rules()).removed == {0}
    pix = render(doc.save(output_path(src), Rules()))
    assert is_white(pixel(pix, 300, 110))  # inside: fill gone
    r, g, b = pixel(pix, 40, 150)  # left edge: blue stroke kept
    assert b > 200 and r < 60


def test_near_white_fill_follows_option(tmp_path):
    src = make_pdf(tmp_path / "white.pdf", [(b"1 1 1 rg 0 0 400 300 re f 0 g " + TEXT, {})])
    doc = Document(src)
    assert doc.plan(0, Rules()).removed == set()
    assert doc.plan(0, Rules(near_white=True)).removed == {0}


def test_picked_colour_removes_fills_without_content(tmp_path):
    src = make_pdf(tmp_path / "pick.pdf", [(b"0.8 0.2 0.2 rg 50 50 40 150 re f 0.2 0.2 0.8 rg 120 50 40 100 re f", {})])
    doc = Document(src)
    assert doc.plan(0, Rules(picked_colours=[(0.8, 0.2, 0.2)])).removed == {0}


def test_hand_overrides_beat_rules(tmp_path):
    src = make_pdf(tmp_path / "hand.pdf", [(b"0.9 0.9 1 rg 0 0 400 300 re f 0.5 g 50 50 40 40 re f 0 g " + TEXT, {})])
    doc = Document(src)
    assert doc.plan(0, Rules()).removed == {0}
    assert doc.plan(0, Rules(), {(0, 0): False, (0, 1): True}).removed == {1}


def test_shading_under_text_removed_but_not_without_content(tmp_path):
    res = {"Shading": pikepdf.Dictionary()}
    src = make_pdf(tmp_path / "sh.pdf", [
        (b"q 0 0 400 300 re W n /Sh1 sh Q 0 g " + TEXT, res),
        (b"q 0 0 100 100 re W n /Sh1 sh Q", {"Shading": pikepdf.Dictionary()}),
    ])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        sh = axial_shading(pdf)
        for p in pdf.pages:
            p.obj.Resources.Shading.Sh1 = sh
        pdf.save(src)
    doc = Document(src)
    assert kinds(doc) == {0: "shading"}
    assert doc.plan(0, Rules()).removed == {0}
    assert doc.plan(0, Rules(shadings=False)).removed == set()
    assert doc.plan(1, Rules()).removed == set()
    pix = render(doc.save(output_path(src), Rules()))
    assert is_white(pixel(pix, 10, 10))


def test_shading_pattern_fill_counts_as_shading(tmp_path):
    src = make_pdf(tmp_path / "pat.pdf", [(b"/Pattern cs /P1 scn 0 0 400 300 re f 0 g " + TEXT, {"Pattern": pikepdf.Dictionary()})])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        pdf.pages[0].obj.Resources.Pattern.P1 = pdf.make_indirect(
            pikepdf.Dictionary(PatternType=2, Shading=axial_shading(pdf))
        )
        pdf.save(src)
    doc = Document(src)
    assert kinds(doc) == {0: "shading"}
    assert doc.plan(0, Rules()).removed == {0}
    assert is_white(pixel(render(doc.preview_bytes(0, Rules())), 10, 10))


def test_background_image_and_inline_image(tmp_path):
    src = make_pdf(tmp_path / "img.pdf", [(
        b"q 400 0 0 300 0 0 cm /Im1 Do Q 0 g " + TEXT
        + b" q 30 0 0 30 350 250 cm BI /W 1 /H 1 /BPC 8 /CS /G ID \x40 EI Q"
        + b" q 100 0 0 100 10 10 cm BI /W 1 /H 1 /BPC 8 /CS /G ID \x40 EI Q 0 g BT /F1 10 Tf 20 50 Td (x) Tj ET",
        {"XObject": pikepdf.Dictionary()},
    )])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        pdf.pages[0].obj.Resources.XObject.Im1 = gray_image(pdf)
        pdf.save(src)
    doc = Document(src)
    shapes = doc.analyse(0).shapes
    assert [s.kind for s in shapes] == ["image", "image", "image"]
    removed = doc.plan(0, Rules()).removed
    # The full-page image carries text. The small inline image in the
    # corner carries nothing; the large one carries text but sits on the
    # page image, so it is an illustration on that background.
    assert removed == {shapes[0].id}
    out = doc.save(output_path(src), Rules())
    pix = render(out)
    assert is_white(pixel(pix, 200, 280))
    assert is_dark(pixel(pix, 360, 260)) or pixel(pix, 360, 260)[0] < 100
    assert doc.plan(0, Rules(images=False)).removed == set()


def test_inline_image_under_text_alone_is_background(tmp_path):
    src = make_pdf(tmp_path / "inline.pdf", [(
        b"q 400 0 0 300 0 0 cm BI /W 1 /H 1 /BPC 8 /CS /G ID \x40 EI Q 1 g " + TEXT, {},
    )])
    doc = Document(src)
    plan = doc.plan(0, Rules())
    assert len(plan.removed) == 1 and len(plan.darkened) == 1
    assert is_white(pixel(render(doc.preview_bytes(0, Rules())), 10, 10))


def test_logo_built_from_same_colour_layers_is_kept(tmp_path):
    # A red block with red lettering pieces and white counters on top.
    src = make_pdf(tmp_path / "logo.pdf", [(
        b"0.8 0 0 rg 50 50 200 60 re f 60 60 20 40 re f 100 60 20 40 re f 1 g 65 70 10 20 re f", {},
    )])
    assert Document(src).plan(0, Rules()).removed == set()


# ---- forms ----------------------------------------------------------

def test_shared_form_is_cloned_per_page_and_original_kept(tmp_path):
    bg = b"0.2 0.4 0.2 rg 0 0 400 300 re f"
    src = make_pdf(tmp_path / "form.pdf", [
        (b"/Fm1 Do 1 g " + TEXT, {"XObject": pikepdf.Dictionary()}),
        (b"/Fm1 Do", {"XObject": pikepdf.Dictionary()}),  # nothing on top here
    ])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        fm = pdf.make_indirect(form(pdf, bg))
        for p in pdf.pages:
            p.obj.Resources.XObject.Fm1 = fm
        pdf.save(src)
    doc = Document(src)
    assert doc.plan(0, Rules()).removed == {0}
    assert doc.plan(1, Rules()).removed == set()
    out = doc.save(output_path(src), Rules())
    pix0, pix1 = render(out, 0), render(out, 1)
    assert is_white(pixel(pix0, 10, 10))
    assert pixel(pix1, 10, 10)[1] > pixel(pix1, 10, 10)[0]  # page 2 still green
    with pikepdf.open(out) as pdf:
        names = list(pdf.pages[0].obj.Resources.XObject.keys())
        assert "/Fm1_nobg1" in names


def test_nested_form_used_twice_on_one_page(tmp_path):
    inner = b"0.9 0.8 0.6 rg 0 0 200 100 re f"
    src = make_pdf(tmp_path / "nested.pdf", [(
        b"q 1 0 0 1 0 0 cm /Outer Do Q 0 g BT /F1 20 Tf 20 40 Td (A) Tj ET"
        b" q 1 0 0 1 200 150 cm /Outer Do Q",
        {"XObject": pikepdf.Dictionary()},
    )])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        inner_form = pdf.make_indirect(form(pdf, inner))
        outer = pdf.make_indirect(form(pdf, b"/In Do", pikepdf.Dictionary(XObject=pikepdf.Dictionary(In=inner_form))))
        pdf.pages[0].obj.Resources.XObject.Outer = outer
        pdf.save(src)
    doc = Document(src)
    shapes = doc.analyse(0).shapes
    assert len(shapes) == 2
    first, second = shapes
    assert doc.plan(0, Rules()).removed == {first.id}
    pix = render(doc.save(output_path(src), Rules()))
    assert is_white(pixel(pix, 150, 80))  # first placement: removed
    assert not is_white(pixel(pix, 350, 230))  # second placement: kept


# ---- text colour restore -------------------------------------------

def test_darkening_restores_colour_for_following_paint(tmp_path):
    # Light text on a removed dark background, then (same colour state) a
    # light fill drawn with `sc` in DeviceRGB: after the text the colour
    # must be the original again.
    src = make_pdf(tmp_path / "restore.pdf", [(
        b"0.1 g 0 0 400 300 re f 0.95 0.9 0.5 rg " + TEXT + b" 0.9 0.6 0.6 sc 300 20 50 50 re f", {},
    )])
    doc = Document(src)
    assert len(doc.plan(0, Rules()).darkened) == 1
    pix = render(doc.save(output_path(src), Rules()))
    r, g, b = pixel(pix, 320, 40)
    assert r > 200 and 120 < g < 190 and 120 < b < 190


def test_light_text_already_on_white_is_left_alone(tmp_path):
    src = make_pdf(tmp_path / "grey.pdf", [(b"0.7 g " + TEXT, {})])
    assert Document(src).plan(0, Rules()).darkened == set()


def test_darken_option_off(tmp_path):
    src = make_pdf(tmp_path / "off.pdf", [(b"0.1 g 0 0 400 300 re f 1 g " + TEXT, {})])
    assert Document(src).plan(0, Rules(darken_text=False)).darkened == set()


# ---- the user's sample ---------------------------------------------

def test_sample_removes_only_table_cells_and_keeps_annotations(tmp_path):
    doc = Document(SAMPLE)
    a = doc.analyse(0)
    removed = doc.plan(0, Rules()).removed
    removed_shapes = [a.shape(i) for i in removed]
    assert len(removed_shapes) == 4
    assert all(abs(s.colour[2] - 0.969) < 0.01 for s in removed_shapes)  # the light-blue cells
    out = doc.save(tmp_path / "sample out.pdf", Rules())
    before, after = pymupdf.open(SAMPLE)[0], pymupdf.open(out)[0]
    assert len(list(after.annots())) == len(list(before.annots()))
    assert after.get_text() == before.get_text()


def test_sample_pixels_outside_removed_cells_unchanged(tmp_path):
    doc = Document(SAMPLE)
    out = doc.save(tmp_path / "sample out.pdf", Rules())
    a = doc.analyse(0)
    cells = [a.shape(i).item.bbox for i in doc.plan(0, Rules()).removed]
    p0 = pymupdf.open(SAMPLE)[0].get_pixmap(dpi=72, alpha=False)
    p1 = pymupdf.open(out)[0].get_pixmap(dpi=72, alpha=False)
    page_h = a.box.y1
    diffs = 0
    for y in range(0, p0.height, 2):
        for x in range(0, p0.width, 2):
            if any(c.x0 - 1 <= x <= c.x1 + 1 and c.y0 - 1 <= page_h - y <= c.y1 + 1 for c in cells):
                continue
            if p0.pixel(x, y) != p1.pixel(x, y):
                diffs += 1
    assert diffs == 0


def test_save_refuses_to_overwrite_source(tmp_path):
    src = make_pdf(tmp_path / "x.pdf", [(TEXT, {})])
    with pytest.raises(ValueError):
        Document(src).save(src, Rules())


def test_inherited_resources_preview(tmp_path):
    src = make_pdf(tmp_path / "inh.pdf", [(b"0.1 g 0 0 400 300 re f 1 g " + TEXT, {})])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        page = pdf.pages[0].obj
        pdf.Root.Pages.Resources = page.Resources
        del page["/Resources"]
        pdf.save(src)
    doc = Document(src)
    assert doc.plan(0, Rules()).removed == {0}
    pix = render(doc.preview_bytes(0, Rules()))
    assert is_white(pixel(pix, 10, 10))
    assert W == 400 and H == 300


# ---- drop shadows ---------------------------------------------------

VECTOR = Path(__file__).parent.parent / "sample" / "vector.pdf"


def test_drop_shadow_images_go_with_their_fill():
    doc = Document(VECTOR)
    shapes = doc.analyse(0).shapes
    shadows = [s for s in shapes if s.kind == "image"]
    assert len(shadows) == 6 and all(s.shadow_of is not None for s in shadows)
    removed = doc.plan(0, Rules()).removed
    # Every shadow follows its note; the near-white note (kept by default)
    # keeps its shadow.
    assert all((s.id in removed) == (s.shadow_of in removed) for s in shadows)
    assert sum(s.id in removed for s in shadows) == 5
    # Keeping a note by hand keeps its shadow too; a shadow can be kept alone.
    note = shadows[0].shadow_of
    assert shadows[0].id not in doc.plan(0, Rules(), {(0, note): False}).removed
    assert shadows[1].id not in doc.plan(0, Rules(), {(0, shadows[1].id): False}).removed


def test_drop_shadow_page_ends_white_around_notes(tmp_path):
    doc = Document(VECTOR)
    out = doc.save(tmp_path / "v.pdf", Rules())
    page = pymupdf.open(out)[0]
    pix = page.get_pixmap(dpi=72, alpha=False)
    # Just below the first note, where its shadow was.
    note = pymupdf.open(VECTOR)[0].get_drawings()[2]["rect"]
    x, y = int((note.x0 + note.x1) / 2), int(note.y1 + 2)
    assert min(pix.pixel(x, y)) > 245
