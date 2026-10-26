"""Main window: toolbar, before/after page views and the rules panel."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QAction, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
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

from pdfbg.mock_engine import MockDocument, Rules, ShapeInfo, rule_removes
from pdfbg.ui.page_view import ZOOM_STEP, PageView, ShapeState
from pdfbg.ui.rules_panel import RulesPanel, colour_hex

PREVIEW_DPI = 110
SUFFIX = " (no background)"


def output_path(src: str) -> Path:
    p = Path(src)
    return p.with_name(p.stem + SUFFIX + p.suffix)


def to_qpixmap(pix) -> QPixmap:
    fmt = QImage.Format.Format_RGB888 if pix.n == 3 else QImage.Format.Format_RGBA8888
    return QPixmap.fromImage(QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PDF Background Remover")
        self.resize(1400, 900)
        self.setAcceptDrops(True)

        self.doc: MockDocument | None = None
        self.pno = 0
        # (page, shape index) -> True to remove / False to keep, beating the rules
        self.overrides: dict[tuple[int, int], bool] = {}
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
        self.panel.pick_mode_changed.connect(self._set_pick_mode)
        self.panel.reset_page_requested.connect(self._reset_page)
        self.panel.reset_all_requested.connect(self._reset_all)
        self.panel.save_requested.connect(self._save)

        open_action = QAction("Open…", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._open_dialog)
        self.addAction(open_action)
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
        bar.addSpacing(24)

        self.outlines = QCheckBox("Show marks")
        self.outlines.setChecked(True)
        self.outlines.toggled.connect(self._restyle_overlays)
        bar.addWidget(self.outlines)
        self.toolbar_widgets = [
            self.prev_btn, self.next_btn, self.zoom_out_btn, self.zoom_fit_btn,
            self.zoom_in_btn, self.outlines, *self.mode_group.buttons(),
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
            doc = MockDocument(path)
        except Exception as exc:  # noqa: BLE001 - show any open failure to the user
            QMessageBox.warning(self, "Cannot open", f"{path}\n\n{exc}")
            return
        self.doc, self.pno, self.overrides = doc, 0, {}
        self.file_label.setText(Path(path).name)
        self.panel.save_target.setText(f"→ {output_path(path).name}")
        self._set_loaded(True)
        self._show_page(fit=True)

    def _save(self) -> None:
        if self.doc is None:
            return
        QMessageBox.information(
            self, "Mock", f"This is the UI mock: nothing is written.\n\nWould save:\n{output_path(self.doc.path)}"
        )

    # ---- pages and shapes -------------------------------------------

    def _go(self, pno: int) -> None:
        if self.doc and 0 <= pno < self.doc.page_count:
            self.pno = pno
            self._show_page(fit=False)

    def _removes(self, pno: int, shape: ShapeInfo, rules: Rules) -> bool:
        return self.overrides.get((pno, shape.index), rule_removes(shape, rules))

    def _state(self, shape: ShapeInfo, rules: Rules) -> ShapeState:
        by_rule = rule_removes(shape, rules)
        hand = self.overrides.get((self.pno, shape.index))
        if hand is None or hand == by_rule:
            return ShapeState.REMOVED_BY_RULE if by_rule else ShapeState.KEPT
        return ShapeState.REMOVED_BY_HAND if hand else ShapeState.KEPT_BY_HAND

    def _show_page(self, fit: bool) -> None:
        assert self.doc is not None
        w, h = self.doc.page_size(self.pno)
        self.before.set_page(to_qpixmap(self.doc.render(self.pno, PREVIEW_DPI)), w, h)
        self.before.set_overlays([
            (s.index, QRectF(s.rect.x0, s.rect.y0, s.rect.width, s.rect.height), self._tooltip(s))
            for s in self.doc.shapes(self.pno)
        ])
        self.after.set_page(QPixmap(), w, h)
        self.page_label.setText(f"{self.pno + 1} / {self.doc.page_count}")
        self.prev_btn.setEnabled(self.pno > 0)
        self.next_btn.setEnabled(self.pno < self.doc.page_count - 1)
        self._refresh()
        if fit:
            half = self.splitter.width() // 2
            self.splitter.setSizes([half, half])
            self.before.zoom_to_fit()

    def _tooltip(self, s: ShapeInfo) -> str:
        what = {"fill": "Filled shape", "shading": "Shading", "image": "Image"}[s.kind]
        lines = [
            f"{what}, {colour_hex(s.fill)}",
            f"{s.rect.width:.0f} × {s.rect.height:.0f} pt",
            "content on top" if s.under_content else "nothing on top",
        ]
        if s.near_white:
            lines.append("near-white")
        return "\n".join(lines)

    def _refresh(self) -> None:
        if self.doc is None:
            return
        rules = self.panel.rules()
        shapes = self.doc.shapes(self.pno)
        removed = [s for s in shapes if self._removes(self.pno, s, rules)]
        w, h = self.doc.page_size(self.pno)
        self.after.set_page(to_qpixmap(self.doc.render(self.pno, PREVIEW_DPI, removed)), w, h)
        self._restyle_overlays()
        by_hand = sum(1 for (p, _i) in self.overrides if p == self.pno)
        total_hand = len(self.overrides)
        self.panel.hand_label.setText(
            f"{by_hand} on this page, {total_hand} in total.\nClick a shape in “Before” to remove or keep it."
        )
        self.panel.summary.setText(
            f"This page: {len(removed)} of {len(shapes)} shapes removed."
            + ("\nLight text is darkened (not shown in the mock)." if rules.darken_text else "")
        )

    def _restyle_overlays(self) -> None:
        if self.doc is None:
            return
        rules = self.panel.rules()
        shapes = self.doc.shapes(self.pno)
        for overlay in self.before.overlays:
            overlay.set_state(self._state(shapes[overlay.index], rules), self.outlines.isChecked())

    def _shape_clicked(self, index: int) -> None:
        assert self.doc is not None
        shape = self.doc.shapes(self.pno)[index]
        if self.pick_mode:
            self.panel.add_colour(shape.fill)
            self.panel.pick_btn.setChecked(False)
            return
        rules = self.panel.rules()
        key = (self.pno, index)
        now_removed = self._removes(self.pno, shape, rules)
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
