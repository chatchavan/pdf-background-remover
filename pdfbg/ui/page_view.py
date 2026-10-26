"""A zoomable page image with clickable shape overlays.

An overlay's key is a shape id (int) or, for a region inside a raster
image, a tuple (image item id, region index)."""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
)

ZOOM_STEP = 1.25
CLICK_SLOP_PX = 4


class ShapeState(Enum):
    KEPT = "kept"
    REMOVED_BY_RULE = "removed by rule"
    REMOVED_BY_HAND = "removed by hand"
    KEPT_BY_HAND = "kept by hand"
    CLEANED_BY_RULE = "cleaned by rule"
    CLEANED_BY_HAND = "cleaned by hand"


RED = QColor(220, 40, 40)
GREEN = QColor(30, 150, 60)
BLUE = QColor(30, 100, 230)
MARKED = {
    ShapeState.REMOVED_BY_RULE: (RED, Qt.PenStyle.DashLine),
    ShapeState.REMOVED_BY_HAND: (RED, Qt.PenStyle.SolidLine),
    ShapeState.CLEANED_BY_RULE: (BLUE, Qt.PenStyle.DashLine),
    ShapeState.CLEANED_BY_HAND: (BLUE, Qt.PenStyle.SolidLine),
}


class ShapeOverlay(QGraphicsPathItem):
    def __init__(self, key, order: int, path: QPainterPath, tooltip: str) -> None:
        super().__init__(path)
        self.key = key
        self.order = order  # drawing order: later overlays are on top
        self.state = ShapeState.KEPT
        self._hover = False
        self._outlines = True
        self.setAcceptHoverEvents(True)
        self.setToolTip(tooltip)
        self.setZValue(1)
        self._restyle()

    def set_state(self, state: ShapeState, show_outlines: bool) -> None:
        self.state, self._outlines = state, show_outlines
        self._restyle()

    def hoverEnterEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._hover = True
        self._restyle()

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._hover = False
        self._restyle()

    def _restyle(self) -> None:
        pen = QPen(Qt.PenStyle.NoPen)
        brush = QBrush(Qt.BrushStyle.NoBrush)
        visible = self._outlines or self._hover
        if self.state in MARKED and visible:
            colour, style = MARKED[self.state]
            pen = QPen(colour, 1.5, style)
            brush = QBrush(QColor(colour.red(), colour.green(), colour.blue(), 40), Qt.BrushStyle.BDiagPattern)
        elif self.state is ShapeState.KEPT_BY_HAND and visible:
            pen = QPen(GREEN, 1.5, Qt.PenStyle.DashLine)
        elif self._hover:
            pen = QPen(QColor(90, 90, 90), 1, Qt.PenStyle.DotLine)
        if self._hover:
            pen.setWidthF(pen.widthF() + 1)
        pen.setCosmetic(True)
        self.setPen(pen)
        self.setBrush(brush)


class PageView(QGraphicsView):
    """Shows one rendered page. Coordinates in the scene are PDF points, so
    overlays stay put when the page is re-rendered at another resolution."""

    shape_clicked = Signal(object)  # overlay key
    zoom_changed = Signal(float)

    def __init__(self, interactive: bool) -> None:
        super().__init__()
        self.interactive = interactive
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setBackgroundBrush(QColor(128, 128, 128, 60))
        self._pixmap_item = QGraphicsPixmapItem()
        self._pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene().addItem(self._pixmap_item)
        self.overlays: list[ShapeOverlay] = []
        self._press_pos: QPointF | None = None
        self._zoom = 1.0

    # ---- content -----------------------------------------------------

    def set_page(self, pixmap: QPixmap, page_w: float, page_h: float) -> None:
        self._pixmap_item.setPixmap(pixmap)
        self._pixmap_item.setScale(page_w / max(1, pixmap.width()))
        self.scene().setSceneRect(QRectF(0, 0, page_w, page_h))

    def set_overlays(self, overlays: list[tuple[object, QPainterPath, str]]) -> None:
        for item in self.overlays:
            self.scene().removeItem(item)
        self.overlays = [ShapeOverlay(key, n, r, tip) for n, (key, r, tip) in enumerate(overlays)]
        for item in self.overlays:
            self.scene().addItem(item)

    # ---- zoom --------------------------------------------------------

    def zoom_to_fit(self) -> None:
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = self.transform().m11()
        self.zoom_changed.emit(self._zoom)

    def set_zoom(self, zoom: float) -> None:
        self._zoom = max(0.1, min(zoom, 12.0))
        self.resetTransform()
        self.scale(self._zoom, self._zoom)
        self.zoom_changed.emit(self._zoom)

    def zoom_by(self, factor: float) -> None:
        self.set_zoom(self._zoom * factor)

    @property
    def zoom(self) -> float:
        return self._zoom

    # ---- clicks ------------------------------------------------------

    def shape_at(self, scene_pos: QPointF):
        """The smallest shape under the point: a background is usually the
        largest, so the smallest one is the most specific choice."""
        hits = [o for o in self.overlays if o.path().contains(scene_pos)]
        if not hits:  # hairlines have no inside: accept a near miss
            near = QRectF(scene_pos.x() - 2, scene_pos.y() - 2, 4, 4)
            hits = [o for o in self.overlays if o.path().boundingRect().intersects(near)]
        if not hits:
            return None
        def key(o: ShapeOverlay) -> tuple[float, int]:
            # Smallest first; among equal sizes the topmost (drawn last),
            # since PDFs often paint the same image or box twice.
            r = o.path().boundingRect()
            return round(r.width() * r.height(), 1), -o.order

        return min(hits, key=key).key

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._press_pos = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().mouseReleaseEvent(event)
        if not self.interactive or self._press_pos is None:
            return
        moved = (event.position() - self._press_pos).manhattanLength()
        self._press_pos = None
        if moved <= CLICK_SLOP_PX and event.button() == Qt.MouseButton.LeftButton:
            key = self.shape_at(self.mapToScene(event.position().toPoint()))
            if key is not None:
                self.shape_clicked.emit(key)
