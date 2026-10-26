"""Main window: toolbar, before/after page views and the rules panel."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pdfbg.engine.classify import Rules, Shape, rule_removes
from pdfbg.engine.document import Document, Overrides, PagePlan, output_path
from pdfbg.ui.coords import pdf_to_view, shape_path
from pdfbg.ui.page_view import ZOOM_STEP, PageView, ShapeState
from pdfbg.ui.rules_panel import RulesPanel, colour_hex

PREVIEW_DPI = 144


def to_qpixmap(pix: pymupdf.Pixmap) -> QPixmap:
    fmt = QImage.Format.Format_RGB888 if pix.n == 3 else QImage.Format.Format_RGBA8888
    return QPixmap.fromImage(QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PDF Background Remover")
        self.resize(1400, 900)
        self.setAcceptDrops(True)

        self.doc: Document | None = None
        self.render_doc: pymupdf.Document | None = None
        self.pno = 0
        # (page, shape id) -> True to remove / False to keep, beating the rules
        self.overrides: Overrides = {}
        self.pick_mode = False

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)
        root.addLayout(self._build_toolbar())

        body = QHBoxLayout()
        self.stack = QStackedWidget()
        self.drop_hint = QLabel("Drop a PDF here\n\nor press ⌘O")
        self.drop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_hint.setStyleSheet(
            "color: gray; font-size: 18px; border: 2px dashed gray; border-radius: 12px; margin: 40px;"
        )
        self.before = PageView(interactive=True)
        self.after = PageView(interactive=False)
        self.splitter = QSplitter()
        for title, view in (("Before — click shapes to toggle", self.before), ("After", self.after)):
            box = QWidget()
            bl = QVBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            label = QLabel(title)
            label.setStyleSheet("font-weight: 600;")
            bl.addWidget(label)
            bl.addWidget(view, 1)
            self.splitter.addWidget(box)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.stack.addWidget(self.drop_hint)
        self.stack.addWidget(self.splitter)
        body.addWidget(self.stack, 1)

        self.panel = RulesPanel()
        self.panel.set_rules(Rules())
        body.addWidget(self.panel)
        root.addLayout(body, 1)
        self.setCentralWidget(central)

        self.before.shape_clicked.connect(self._shape_clicked)
        self._sync_views(self.before, self.after)
        self._sync_views(self.after, self.before)
        self.before.zoom_changed.connect(self._zoom_label_update)
        self.panel.rules_changed.connect(self._refresh)
        self.panel.show_marks_changed.connect(self._restyle_overlays)
        self.panel.pick_mode_changed.connect(self._set_pick_mode)
        self.panel.reset_page_requested.connect(self._reset_page)
        self.panel.reset_all_requested.connect(self._reset_all)
        self.panel.save_requested.connect(self._save)

        open_action = QAction("Open…", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._open_dialog)
        self.addAction(open_action)
        save_action = QAction("Save copy", self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self._save)
        self.addAction(save_action)
        self._set_loaded(False)

    # ---- layout ------------------------------------------------------

    def _build_toolbar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self.open_btn = QPushButton("Open…")
        self.open_btn.clicked.connect(self._open_dialog)
        self.file_label = QLabel()
        self.file_label.setStyleSheet("font-weight: 600;")
        bar.addWidget(self.open_btn)
        bar.addWidget(self.file_label, 1)

        self.prev_btn = QPushButton("◀︎")
        self.next_btn = QPushButton("▶︎")
        self.page_label = QLabel()
        self.page_label.setMinimumWidth(80)
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.prev_btn.clicked.connect(lambda: self._go(self.pno - 1))
        self.next_btn.clicked.connect(lambda: self._go(self.pno + 1))
        for w in (self.prev_btn, self.page_label, self.next_btn):
            bar.addWidget(w)
        bar.addSpacing(24)

        self.mode_group = QButtonGroup(self)
        for i, name in enumerate(("Side by side", "Before", "After")):
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setChecked(i == 0)
            self.mode_group.addButton(btn, i)
            bar.addWidget(btn)
        self.mode_group.idClicked.connect(self._set_view_mode)
        bar.addSpacing(24)

        self.zoom_out_btn = QPushButton("−")
        self.zoom_fit_btn = QPushButton("Fit")
        self.zoom_in_btn = QPushButton("+")
        self.zoom_label = QLabel()
        self.zoom_label.setMinimumWidth(45)
        self.zoom_out_btn.clicked.connect(lambda: self._zoom_target().zoom_by(1 / ZOOM_STEP))
        self.zoom_in_btn.clicked.connect(lambda: self._zoom_target().zoom_by(ZOOM_STEP))
        self.zoom_fit_btn.clicked.connect(lambda: self._zoom_target().zoom_to_fit())
        for w in (self.zoom_out_btn, self.zoom_fit_btn, self.zoom_in_btn, self.zoom_label):
            bar.addWidget(w)

        self.toolbar_widgets = [
            self.prev_btn, self.next_btn, self.zoom_out_btn, self.zoom_fit_btn,
            self.zoom_in_btn, *self.mode_group.buttons(),
        ]
        return bar

    def _sync_views(self, src: PageView, dst: PageView) -> None:
        src.zoom_changed.connect(lambda z: dst.set_zoom(z) if abs(dst.zoom - z) > 1e-6 else None)
        for a, b in ((src.horizontalScrollBar(), dst.horizontalScrollBar()),
                     (src.verticalScrollBar(), dst.verticalScrollBar())):
            a.valueChanged.connect(b.setValue)

    def _set_loaded(self, loaded: bool) -> None:
        self.stack.setCurrentIndex(1 if loaded else 0)
        for w in self.toolbar_widgets:
            w.setEnabled(loaded)
        self.panel.save_btn.setEnabled(loaded)
        if not loaded:
            self.file_label.setText("")
            self.page_label.setText("")
            self.zoom_label.setText("")

    def _set_view_mode(self, mode: int) -> None:
        self.splitter.widget(0).setVisible(mode in (0, 1))
        self.splitter.widget(1).setVisible(mode in (0, 2))

    def _zoom_target(self) -> PageView:
        # The zoom buttons drive a visible view; the other one follows.
        return self.after if self.mode_group.checkedId() == 2 else self.before

    def _zoom_label_update(self, zoom: float) -> None:
        self.zoom_label.setText(f"{zoom * 72 / self.logicalDpiX() * 100:.0f}%")

    # ---- files -------------------------------------------------------

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt override
        if any(u.toLocalFile().lower().endswith(".pdf") for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt override
        for url in event.mimeData().urls():
            if url.toLocalFile().lower().endswith(".pdf"):
                self.open_file(url.toLocalFile())
                break

    def _open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", "", "PDF files (*.pdf)")
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> None:
        try:
            doc = Document(path)
            render_doc = pymupdf.open(path)
        except Exception as exc:  # noqa: BLE001 - show any open failure to the user
            QMessageBox.warning(self, "Cannot open", f"{path}\n\n{exc}")
            return
        self.doc, self.render_doc, self.pno, self.overrides = doc, render_doc, 0, {}
        self.panel.pick_btn.setChecked(False)
        self.file_label.setText(Path(path).name)
        self.panel.save_target.setText(f"→ {output_path(path).name}")
        self._set_loaded(True)
        self._show_page(fit=True)

    def _save(self) -> None:
        if self.doc is None:
            return
        dest = output_path(self.doc.path)
        if dest.exists():
            answer = QMessageBox.question(
                self, "Replace?", f"“{dest.name}” already exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.doc.save(dest, self.panel.rules(), self.overrides)
        except Exception as exc:  # noqa: BLE001 - show any save failure to the user
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Cannot save", f"{dest}\n\n{exc}")
            return
        QGuiApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"Saved {dest}", 8000)

    # ---- pages and shapes -------------------------------------------

    def _go(self, pno: int) -> None:
        if self.doc and 0 <= pno < self.doc.page_count:
            self.pno = pno
            self._show_page(fit=False)

    def _shapes(self) -> list[Shape]:
        assert self.doc is not None
        return self.doc.analyse(self.pno).shapes

    def _state(self, shape: Shape, rules: Rules) -> ShapeState:
        by_rule = rule_removes(shape, rules)
        hand = self.overrides.get((self.pno, shape.id))
        if hand is None or hand == by_rule:
            return ShapeState.REMOVED_BY_RULE if by_rule else ShapeState.KEPT
        return ShapeState.REMOVED_BY_HAND if hand else ShapeState.KEPT_BY_HAND

    def _show_page(self, fit: bool) -> None:
        assert self.doc is not None and self.render_doc is not None
        page = self.render_doc[self.pno]
        w, h = page.rect.width, page.rect.height
        self.before.set_page(to_qpixmap(page.get_pixmap(dpi=PREVIEW_DPI, alpha=False)), w, h)
        m = pdf_to_view(page, self.doc.analyse(self.pno).crop)
        self.before.set_overlays([(s.id, shape_path(s, m), self._tooltip(s, m)) for s in self._shapes()])
        self.page_label.setText(f"{self.pno + 1} / {self.doc.page_count}")
        self.prev_btn.setEnabled(self.pno > 0)
        self.next_btn.setEnabled(self.pno < self.doc.page_count - 1)
        self._refresh()
        if fit:
            half = self.splitter.width() // 2
            self.splitter.setSizes([half, half])
            self.before.zoom_to_fit()

    @staticmethod
    def _tooltip(s: Shape, m: pymupdf.Matrix) -> str:
        what = {"fill": "Filled shape", "shading": "Gradient / shading", "image": "Image"}[s.kind]
        if s.colour is not None:
            what += f", {colour_hex(s.colour)}"
        b = s.item.bbox
        r = pymupdf.Rect(b.x0, b.y0, b.x1, b.y1) * m
        lines = [what, f"{r.width:.0f} × {r.height:.0f} pt", "content on top" if s.under_content else "nothing on top"]
        if s.near_white:
            lines.append("near-white")
        return "\n".join(lines)

    def _plan(self) -> PagePlan:
        assert self.doc is not None
        return self.doc.plan(self.pno, self.panel.rules(), self.overrides)

    def _refresh(self) -> None:
        if self.doc is None:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            rules = self.panel.rules()
            plan = self._plan()
            preview = pymupdf.open(stream=self.doc.preview_bytes(self.pno, rules, self.overrides))
            page = preview[0]
            self.after.set_page(
                to_qpixmap(page.get_pixmap(dpi=PREVIEW_DPI, alpha=False)), page.rect.width, page.rect.height
            )
        finally:
            QApplication.restoreOverrideCursor()
        self._restyle_overlays()
        by_hand = sum(1 for (p, _i) in self.overrides if p == self.pno)
        self.panel.hand_label.setText(
            f"{by_hand} on this page, {len(self.overrides)} in total.\n"
            "Click a shape in “Before” to remove or keep it."
        )
        summary = f"This page: {len(plan.removed)} of {len(self._shapes())} shapes removed"
        if plan.darkened:
            summary += f", {len(plan.darkened)} text runs darkened"
        self.panel.summary.setText(summary + ".")

    def _restyle_overlays(self) -> None:
        if self.doc is None:
            return
        rules = self.panel.rules()
        by_id = {s.id: s for s in self._shapes()}
        show = self.panel.show_marks.isChecked()
        for overlay in self.before.overlays:
            overlay.set_state(self._state(by_id[overlay.index], rules), show)

    def _shape_clicked(self, shape_id: int) -> None:
        assert self.doc is not None
        shape = self.doc.analyse(self.pno).shape(shape_id)
        if self.pick_mode:
            self.panel.pick_btn.setChecked(False)
            if shape.colour is None or shape.kind != "fill":
                self.statusBar().showMessage("Only solid fills have a colour to pick.", 5000)
            else:
                self.panel.add_colour(shape.colour)
            return
        rules = self.panel.rules()
        key = (self.pno, shape_id)
        now_removed = self.overrides.get(key, rule_removes(shape, rules))
        if (not now_removed) == rule_removes(shape, rules):
            self.overrides.pop(key, None)  # back to what the rules say
        else:
            self.overrides[key] = not now_removed
        self._refresh()

    def _set_pick_mode(self, on: bool) -> None:
        self.pick_mode = on
        self.before.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.OpenHandCursor)

    def _reset_page(self) -> None:
        self.overrides = {k: v for k, v in self.overrides.items() if k[0] != self.pno}
        self._refresh()

    def _reset_all(self) -> None:
        self.overrides.clear()
        self._refresh()
