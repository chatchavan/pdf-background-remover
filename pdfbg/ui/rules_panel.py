"""Right-hand panel: the removal rules, picked colours, legend and Save."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from pdfbg.engine.classify import Rules
from pdfbg.engine.colour import RGB
from pdfbg.raster.clean import METHOD_OCR_TEXT, METHOD_UNMIX

IMAGE_METHODS = [
    (METHOD_UNMIX, "Redraw ink on white", "Keeps the original lettering; adds invisible OCR text so the page stays searchable"),
    (METHOD_OCR_TEXT, "Replace with OCR text", "Draws the recognised text in Helvetica; OCR errors show"),
]


def colour_hex(c: RGB) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(round(v * 255) for v in c))


def swatch_icon(c: RGB, size: int = 14) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(QColor(colour_hex(c)))
    return QIcon(pix)


class RulesPanel(QWidget):
    rules_changed = Signal()
    show_marks_changed = Signal(bool)
    pick_mode_changed = Signal(bool)
    reset_page_requested = Signal()
    reset_all_requested = Signal()
    save_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(300)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # The rule groups scroll on short screens; summary and Save stay put.
        groups = QWidget()
        layout = QVBoxLayout(groups)
        scroll = QScrollArea()
        scroll.setWidget(groups)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)

        remove_box = QGroupBox("Remove")
        rb = QVBoxLayout(remove_box)
        self.under_content = QCheckBox("Fills with content on top")
        self.under_content.setToolTip("Filled shapes that text, lines or images are drawn over")
        self.near_white = QCheckBox("Include white and near-white fills")
        self.shadings = QCheckBox("Gradients and shadings")
        self.images = QCheckBox("Images behind content")
        for cb in (self.under_content, self.near_white, self.shadings, self.images):
            rb.addWidget(cb)
        layout.addWidget(remove_box)

        colour_box = QGroupBox("Colours to remove everywhere")
        cl = QVBoxLayout(colour_box)
        self.colour_list = QListWidget()
        self.colour_list.setMaximumHeight(110)
        cl.addWidget(self.colour_list)
        row = QHBoxLayout()
        self.pick_btn = QPushButton("Pick from page")
        self.pick_btn.setCheckable(True)
        self.pick_btn.setToolTip("Then click a shape: every fill of its colour is removed")
        self.unpick_btn = QPushButton("Remove colour")
        row.addWidget(self.pick_btn)
        row.addWidget(self.unpick_btn)
        cl.addLayout(row)
        layout.addWidget(colour_box)

        text_box = QGroupBox("Text")
        tl = QVBoxLayout(text_box)
        self.darken = QCheckBox("Darken light text to black")
        tl.addWidget(self.darken)
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Lighter than"))
        self.threshold = QSlider(Qt.Orientation.Horizontal)
        self.threshold.setRange(30, 95)
        self.threshold_label = QLabel()
        self.threshold_label.setMinimumWidth(36)
        srow.addWidget(self.threshold, 1)
        srow.addWidget(self.threshold_label)
        tl.addLayout(srow)
        layout.addWidget(text_box)

        image_box = QGroupBox("Text in images")
        il = QVBoxLayout(image_box)
        self.clean_images = QCheckBox("Clean text in images (OCR)")
        self.clean_images.setToolTip(
            "Whitens the coloured background behind text inside raster images,\n"
            "and flat colour blocks. Reads the text with OCR, which takes a moment per image."
        )
        il.addWidget(self.clean_images)
        self.image_method = QComboBox()
        for key, label, tip in IMAGE_METHODS:
            self.image_method.addItem(label, key)
            self.image_method.setItemData(self.image_method.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
        il.addWidget(self.image_method)
        layout.addWidget(image_box)

        hand_box = QGroupBox("Hand edits")
        hl = QVBoxLayout(hand_box)
        self.hand_label = QLabel("Click a shape or image region in “Before” to toggle it.")
        self.hand_label.setWordWrap(True)
        hl.addWidget(self.hand_label)
        hrow = QHBoxLayout()
        self.reset_page_btn = QPushButton("Reset page")
        self.reset_all_btn = QPushButton("Reset all")
        hrow.addWidget(self.reset_page_btn)
        hrow.addWidget(self.reset_all_btn)
        hl.addLayout(hrow)
        layout.addWidget(hand_box)

        preview_box = QGroupBox("Preview")
        pl = QVBoxLayout(preview_box)
        self.show_marks = QCheckBox("Show marks")
        self.show_marks.setChecked(True)
        pl.addWidget(self.show_marks)
        legend = QLabel(
            "<span style='color:#dc2828'>┅┅</span> removed by rule<br>"
            "<span style='color:#dc2828'>━━</span> removed by hand<br>"
            "<span style='color:#1e963c'>┅┅</span> kept by hand<br>"
            "<span style='color:#1e64e6'>┅┅</span> image region cleaned by rule<br>"
            "<span style='color:#1e64e6'>━━</span> image region cleaned by hand<br>"
            "<span style='color:#777'>┄┄</span> other shapes (on hover)"
        )
        legend.setContentsMargins(22, 0, 0, 0)  # under the checkbox text
        pl.addWidget(legend)
        layout.addWidget(preview_box)

        layout.addStretch(1)
        bottom = QVBoxLayout()
        bottom.setContentsMargins(9, 0, 9, 9)
        outer.addLayout(bottom)
        layout = bottom
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.save_btn = QPushButton("Save copy…")
        self.save_btn.setDefault(True)
        self.save_btn.setEnabled(False)
        layout.addWidget(self.save_btn)
        self.save_target = QLabel()
        self.save_target.setWordWrap(True)
        self.save_target.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(self.save_target)

        for cb in (self.under_content, self.near_white, self.shadings, self.images, self.darken, self.clean_images):
            cb.toggled.connect(self.rules_changed)
        self.clean_images.toggled.connect(self.image_method.setEnabled)
        self.image_method.currentIndexChanged.connect(self.rules_changed)
        self.show_marks.toggled.connect(self.show_marks_changed)
        self.darken.toggled.connect(self.threshold.setEnabled)
        self.threshold.valueChanged.connect(self._threshold_moved)
        self.pick_btn.toggled.connect(self.pick_mode_changed)
        self.unpick_btn.clicked.connect(self._unpick)
        self.reset_page_btn.clicked.connect(self.reset_page_requested)
        self.reset_all_btn.clicked.connect(self.reset_all_requested)
        self.save_btn.clicked.connect(self.save_requested)
        self._picked: list[RGB] = []

    # ---- rules <-> widgets ------------------------------------------

    def set_rules(self, rules: Rules) -> None:
        widgets = (self.under_content, self.near_white, self.shadings, self.images, self.darken, self.threshold,
                   self.clean_images, self.image_method)
        for w in widgets:
            w.blockSignals(True)
        self.under_content.setChecked(rules.under_content)
        self.near_white.setChecked(rules.near_white)
        self.shadings.setChecked(rules.shadings)
        self.images.setChecked(rules.images)
        self.darken.setChecked(rules.darken_text)
        self.threshold.setValue(round(rules.darken_threshold * 100))
        self.clean_images.setChecked(rules.clean_images)
        self.image_method.setCurrentIndex(max(0, self.image_method.findData(rules.image_method)))
        self.image_method.setEnabled(rules.clean_images)
        for w in widgets:
            w.blockSignals(False)
        self._picked = list(rules.picked_colours)
        self._refresh_colours()
        self._threshold_moved(self.threshold.value(), emit=False)

    def rules(self) -> Rules:
        return Rules(
            under_content=self.under_content.isChecked(),
            near_white=self.near_white.isChecked(),
            shadings=self.shadings.isChecked(),
            images=self.images.isChecked(),
            darken_text=self.darken.isChecked(),
            darken_threshold=self.threshold.value() / 100,
            picked_colours=list(self._picked),
            clean_images=self.clean_images.isChecked(),
            image_method=self.image_method.currentData(),
        )

    def add_colour(self, c: RGB) -> None:
        if c not in self._picked:
            self._picked.append(c)
            self._refresh_colours()
            self.rules_changed.emit()

    def _unpick(self) -> None:
        row = self.colour_list.currentRow()
        if 0 <= row < len(self._picked):
            del self._picked[row]
            self._refresh_colours()
            self.rules_changed.emit()

    def _refresh_colours(self) -> None:
        self.colour_list.clear()
        for c in self._picked:
            self.colour_list.addItem(QListWidgetItem(swatch_icon(c), colour_hex(c)))
        self.unpick_btn.setEnabled(bool(self._picked))

    def _threshold_moved(self, value: int, emit: bool = True) -> None:
        self.threshold_label.setText(f"{value}%")
        self.threshold.setEnabled(self.darken.isChecked())
        if emit:
            self.rules_changed.emit()
