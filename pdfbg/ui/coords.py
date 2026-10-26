"""Engine geometry (PDF user space) to the rendered page's top-left points."""

from __future__ import annotations

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainterPath

from pdfbg.engine.classify import Shape
from pdfbg.engine.geometry import Box


def pdf_to_view(page: pymupdf.Page, crop: Box) -> pymupdf.Matrix:
    """PDF user space -> the coordinates of `page.get_pixmap()` at 72 dpi:
    flip about the CropBox, then apply /Rotate. (`page.transformation_matrix`
    is wrong for rotated pages with a CropBox offset; checked against
    rendered pixels in tests/test_ui.py.)"""
    return pymupdf.Matrix(1, 0, 0, -1, -crop.x0, crop.y1) * page.rotation_matrix


def shape_path(shape: Shape, m: pymupdf.Matrix) -> QPainterPath:
    qp = QPainterPath()
    item = shape.item
    if item.kind == "fill" or (item.kind == "shading" and item.path):
        for op, pts in item.path:
            if op == "m":
                qp.moveTo(*_pt(pts, m))
            elif op == "l":
                qp.lineTo(*_pt(pts, m))
            elif op == "c":
                qp.cubicTo(*_pt(pts[0:2], m), *_pt(pts[2:4], m), *_pt(pts[4:6], m))
            elif op == "h":
                qp.closeSubpath()
        qp.setFillRule(Qt.FillRule.OddEvenFill if item.even_odd else Qt.FillRule.WindingFill)
        # The path may run beyond the clip; the visible part is the bbox.
        if not qp.isEmpty():
            return qp.intersected(_box_path(shape, m)) if _clipped(qp, shape, m) else qp
    return _box_path(shape, m)


def _pt(xy, m: pymupdf.Matrix) -> tuple[float, float]:
    p = pymupdf.Point(xy[0], xy[1]) * m
    return p.x, p.y


def _box_path(shape: Shape, m: pymupdf.Matrix) -> QPainterPath:
    return box_path(shape.item.bbox, m)


def box_path(b: Box, m: pymupdf.Matrix) -> QPainterPath:
    r = pymupdf.Rect(b.x0, b.y0, b.x1, b.y1) * m
    qp = QPainterPath()
    qp.addRect(r.x0, r.y0, r.width, r.height)
    return qp


def _clipped(qp: QPainterPath, shape: Shape, m: pymupdf.Matrix) -> bool:
    box = _box_path(shape, m).boundingRect()
    return not box.adjusted(-0.5, -0.5, 0.5, 0.5).contains(qp.boundingRect())
