"""
print_studio.py - Self-Contained Print Studio Tab for Windows 11 Photo Studio.
Manages the 2D shelf bin-packing queue, paper size/orientation, millimeter page margins/gaps,
multi-page preview, 1:1 hardware printing, and 300-DPI PNG/PDF export.
"""

from typing import List, Dict, Any, Optional, Tuple
from PIL import Image

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QScrollArea, QFrame,
    QLabel, QCheckBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QFileDialog, QMessageBox, QLayout,
)

from canvas import InteractiveCanvas, pil_to_pixmap
import printer
from ui.primitives import (
    AppButton,
    AppLabel,
    FormRow,
    NoWheelComboBox,
    NoWheelDoubleSpinBox,
    NoWheelSpinBox,
    SectionBox,
    SegmentedButtonGroup,
)
from ui.theme import STUDIO_DARK_THEME, ThemeConfig, set_widget_props


class PrintStudioTab(QWidget):
    """Self-contained Print Studio tab component."""

    def __init__(
        self,
        parent=None,
        status_bar_callback=None,
        theme: ThemeConfig = STUDIO_DARK_THEME,
    ):
        super().__init__(parent)
        self.theme = theme
        self.status_bar_callback = status_bar_callback
        self.print_queue: List[Dict[str, Any]] = []
        self._pages: List[Image.Image] = []
        self._page_idx = 0
        self._last_sheet_size: Optional[Tuple[int, int]] = None

        self._setup_ui()

    def _notify(self, message: str, timeout: int = 4000):
        if self.status_bar_callback:
            self.status_bar_callback(message, timeout)

    def _setup_ui(self):
        lt = self.theme.layout
        sp = self.theme.spacing
        print_zone = self.theme.get_zone_config("print-sidebar")
        preview_zone = self.theme.get_zone_config("print-preview")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(sp.md, sp.md, sp.md, sp.md)
        layout.setSpacing(sp.md)

        # Left: Queue & Layout settings in scroll area
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setMinimumWidth(lt.print_sidebar_range[0])
        left_scroll.setMaximumWidth(lt.print_sidebar_range[1])
        left_scroll.verticalScrollBar().setSingleStep(25)

        left_panel = QWidget()
        set_widget_props(left_panel, repolish=False, zone="print-sidebar")
        left_panel.setMinimumHeight(lt.print_sidebar_min_h)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setSizeConstraint(QLayout.SetMinimumSize)
        left_layout.setContentsMargins(*print_zone.margins)
        left_layout.setSpacing(print_zone.spacing)

        # 1. Queue Table Group
        grp_queue = SectionBox(
            "📋 Print Queue",
            section_id="print_queue",
            zone_id="print-sidebar",
            theme=self.theme,
            parent=left_panel,
        )

        self.tbl_queue = QTableWidget(0, 4)
        self.tbl_queue.setHorizontalHeaderLabels(["Preview", "Size (mm)", "Copies", "Action"])
        self.tbl_queue.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl_queue.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_queue.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl_queue.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tbl_queue.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_queue.setMinimumHeight(lt.print_table_h[0])
        self.tbl_queue.setMaximumHeight(lt.print_table_h[1])
        grp_queue.add_widget(self.tbl_queue)

        self.btn_clear_queue = AppButton(
            "🗑️ Clear Entire Queue",
            variant="default",
            ui_size="md",
            parent=grp_queue,
        )
        self.btn_clear_queue.clicked.connect(self.clear_queue)
        grp_queue.add_widget(self.btn_clear_queue)
        left_layout.addWidget(grp_queue)

        # 2. Page Layout Settings
        grp_layout_settings = SectionBox(
            "📐 Page Layout",
            section_id="print_layout",
            zone_id="print-sidebar",
            theme=self.theme,
            parent=left_panel,
        )

        self.cmb_paper = NoWheelComboBox()
        for paper in printer.PAPER_SIZES:
            self.cmb_paper.addItem(paper.label, paper.key)
        self.cmb_paper.setCurrentIndex(self.cmb_paper.findData(printer.DEFAULT_PAPER_KEY))
        self.cmb_paper.currentIndexChanged.connect(self._on_paper_changed)
        grp_layout_settings.add_widget(
            FormRow("Paper Size:", self.cmb_paper, spacing=sp.md, parent=grp_layout_settings)
        )

        self.orientation_selector = SegmentedButtonGroup(
            items=[
                ("portrait", "▯ Portrait", "Tall page orientation"),
                ("landscape", "▭ Landscape", "Wide page orientation"),
            ],
            active_key="portrait",
            spacing=sp.sm,
            parent=grp_layout_settings,
        )
        self.orientation_selector.selectionChanged.connect(lambda _key: self.refresh_preview())
        grp_layout_settings.add_widget(self.orientation_selector)

        self.spin_margin = NoWheelDoubleSpinBox()
        self.spin_margin.setRange(0.0, 30.0)
        self.spin_margin.setValue(self.current_paper().default_margin_mm)
        self.spin_margin.setSingleStep(1.0)
        self.spin_margin.setSuffix(" mm")
        self.spin_margin.valueChanged.connect(self.refresh_preview)
        grp_layout_settings.add_widget(
            FormRow("Page Margin (mm):", self.spin_margin, spacing=sp.md, parent=grp_layout_settings)
        )

        self.spin_gap = NoWheelDoubleSpinBox()
        self.spin_gap.setRange(0.0, 20.0)
        self.spin_gap.setValue(2.0)
        self.spin_gap.setSingleStep(0.5)
        self.spin_gap.setSuffix(" mm")
        self.spin_gap.valueChanged.connect(self.refresh_preview)
        grp_layout_settings.add_widget(
            FormRow("Gap Between Photos (mm):", self.spin_gap, spacing=sp.md, parent=grp_layout_settings)
        )

        self.chk_cut_lines = QCheckBox("Draw Light-Grey Scissor Cut Lines")
        self.chk_cut_lines.setChecked(True)
        self.chk_cut_lines.toggled.connect(self.refresh_preview)
        grp_layout_settings.add_widget(self.chk_cut_lines)

        self.lbl_queue_status = AppLabel(
            "Placed: 0 photos on 1 page",
            role="body",
            tone="accent-bold",
            parent=grp_layout_settings,
        )
        grp_layout_settings.add_widget(self.lbl_queue_status)

        self.lbl_too_large_hint = AppLabel("", role="body", tone="danger", parent=grp_layout_settings)
        self.lbl_too_large_hint.setWordWrap(True)
        self.lbl_too_large_hint.setVisible(False)
        grp_layout_settings.add_widget(self.lbl_too_large_hint)
        left_layout.addWidget(grp_layout_settings)

        # 3. Hardware Printing & Export
        grp_output = SectionBox(
            "🖨️ Hardware Printing && Export",
            section_id="print_output",
            zone_id="print-sidebar",
            theme=self.theme,
            parent=left_panel,
        )

        self.btn_print_hw = AppButton(
            "",
            variant="success",
            ui_size="xl",
            parent=grp_output,
        )
        self.btn_print_hw.clicked.connect(self._on_print_hardware)
        grp_output.add_widget(self.btn_print_hw)

        self.btn_export_png = AppButton(
            "💾 Save 300-DPI PNG",
            variant="default",
            ui_size="md",
            parent=grp_output,
        )
        self.btn_export_png.clicked.connect(self._on_export_png)
        grp_output.add_widget(self.btn_export_png)

        self.btn_export_pdf = AppButton(
            "📄 Save 300-DPI PDF",
            variant="default",
            ui_size="md",
            parent=grp_output,
        )
        self.btn_export_pdf.clicked.connect(self._on_export_pdf)
        grp_output.add_widget(self.btn_export_pdf)

        left_layout.addWidget(grp_output)
        left_layout.addSpacing(20)
        left_layout.addStretch()

        left_scroll.setWidget(left_panel)
        layout.addWidget(left_scroll)

        # Right: Page navigator + live sheet preview viewport
        right_panel = QWidget()
        set_widget_props(right_panel, repolish=False, zone="print-preview")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(*preview_zone.margins)

        self.page_nav = QWidget(right_panel)
        nav_layout = QHBoxLayout(self.page_nav)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(sp.md)
        self.btn_prev_page = AppButton("◀", variant="icon", ui_size="sm", tooltip="Previous page", parent=self.page_nav)
        self.btn_prev_page.clicked.connect(lambda: self._show_page(self._page_idx - 1))
        self.lbl_page = AppLabel("Page 1 of 1", role="body", parent=self.page_nav)
        self.btn_next_page = AppButton("▶", variant="icon", ui_size="sm", tooltip="Next page", parent=self.page_nav)
        self.btn_next_page.clicked.connect(lambda: self._show_page(self._page_idx + 1))
        nav_layout.addStretch()
        nav_layout.addWidget(self.btn_prev_page)
        nav_layout.addWidget(self.lbl_page)
        nav_layout.addWidget(self.btn_next_page)
        nav_layout.addStretch()
        self.page_nav.setVisible(False)
        right_layout.addWidget(self.page_nav)

        self.preview_canvas = InteractiveCanvas(
            overlay_tokens=self.theme.canvas,
            badge_font_family=self.theme.typography.font_family_raw,
        )
        right_layout.addWidget(self.preview_canvas)
        layout.addWidget(right_panel, stretch=1)

        self._update_output_labels()

    # -------------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------------

    def current_paper(self) -> printer.PaperSize:
        """Returns the paper selected in the Paper Size dropdown."""
        return printer.get_paper(self.cmb_paper.currentData())

    def is_landscape(self) -> bool:
        """Returns True if landscape orientation is selected."""
        return self.orientation_selector.active_key() == "landscape"

    def page_count(self) -> int:
        """Returns the number of generated sheets."""
        return len(self._pages)

    def add_photo(self, image: Image.Image, width_mm: float, height_mm: float, copies: int = 1, label: str = ""):
        """Adds a photo to the print queue and refreshes preview."""
        entry = {
            "image": image.copy(),
            "width_mm": float(width_mm),
            "height_mm": float(height_mm),
            "copies": int(copies),
            "label": str(label),
        }
        self.print_queue.append(entry)
        self._refresh_queue_table()

    def clear_queue(self):
        """Clears all queued items."""
        self.print_queue.clear()
        self._refresh_queue_table()
        self._notify("Print queue cleared.", 3000)

    def refresh_preview(self):
        """Regenerates the shelf-packed sheets for the selected paper and refreshes the viewport."""
        pages, placed, too_large = printer.generate_sheets(
            queue_items=self.print_queue,
            paper=self.current_paper(),
            landscape=self.is_landscape(),
            margin_mm=self.spin_margin.value(),
            gap_mm=self.spin_gap.value(),
            draw_cut_lines=self.chk_cut_lines.isChecked(),
        )
        self._pages = pages

        page_word = "page" if len(pages) == 1 else "pages"
        status = f"Placed: {placed} photos on {len(pages)} {page_word}"
        if too_large:
            status += f" | Too large: {too_large}"
        self.lbl_queue_status.setText(status)
        self.lbl_queue_status.set_tone("danger" if too_large else "accent-bold")

        if too_large:
            page_w, page_h = printer.paper_size_mm(self.current_paper(), self.is_landscape())
            margin = self.spin_margin.value()
            noun = "photo is" if too_large == 1 else "photos are"
            self.lbl_too_large_hint.setText(
                f"⚠️ {too_large} {noun} larger than the printable area "
                f"({page_w - 2 * margin:.1f} × {page_h - 2 * margin:.1f} mm) and left off the page. "
                "Reduce the page margin, switch orientation, or choose a larger paper."
            )
        self.lbl_too_large_hint.setVisible(bool(too_large))

        self._show_page(min(self._page_idx, len(pages) - 1))

    # -------------------------------------------------------------------------
    # Internal Handlers
    # -------------------------------------------------------------------------

    def _show_page(self, idx: int) -> None:
        if not self._pages:
            return
        idx = max(0, min(idx, len(self._pages) - 1))
        self._page_idx = idx
        page = self._pages[idx]

        count = len(self._pages)
        self.page_nav.setVisible(count > 1)
        self.lbl_page.setText(f"Page {idx + 1} of {count}")
        self.btn_prev_page.setEnabled(idx > 0)
        self.btn_next_page.setEnabled(idx < count - 1)

        self.preview_canvas.set_pixmap(pil_to_pixmap(page), keep_roi=False)
        # Only refit when the sheet geometry changes so zoom survives spinbox edits.
        if page.size != self._last_sheet_size:
            self._last_sheet_size = page.size
            self.preview_canvas.fit_image()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # The viewport only has its real size once visible; refit after layout settles.
        QTimer.singleShot(0, self.preview_canvas.fit_image)

    def _on_paper_changed(self, _index: int) -> None:
        paper = self.current_paper()
        self.spin_margin.blockSignals(True)
        try:
            self.spin_margin.setValue(paper.default_margin_mm)
        finally:
            self.spin_margin.blockSignals(False)
        self._update_output_labels()
        self.refresh_preview()

    def _update_output_labels(self) -> None:
        short = self.current_paper().label.split(" (")[0]
        self.btn_print_hw.setText(f"🖨️ Print Directly (1:1, {short})")

    def _default_filename(self, ext: str) -> str:
        short = self.current_paper().label.split(" (")[0]
        slug = "".join(ch if ch.isalnum() else "_" for ch in short).strip("_")
        while "__" in slug:
            slug = slug.replace("__", "_")
        return f"PhotoStudio_{slug}_300DPI.{ext}"

    def _refresh_queue_table(self):
        thumb_px = self.theme.layout.print_thumb_px
        self.tbl_queue.setRowCount(0)
        for i, item in enumerate(self.print_queue):
            self.tbl_queue.insertRow(i)

            # Thumbnail
            thumb = item["image"].copy()
            thumb.thumbnail((thumb_px, thumb_px), Image.BILINEAR)
            lbl_icon = QLabel()
            lbl_icon.setPixmap(pil_to_pixmap(thumb))
            lbl_icon.setAlignment(Qt.AlignCenter)
            self.tbl_queue.setCellWidget(i, 0, lbl_icon)

            # Dimensions
            dim_str = f"{item['width_mm']:.1f} x {item['height_mm']:.1f} mm"
            dim_item = QTableWidgetItem(dim_str)
            dim_item.setTextAlignment(Qt.AlignCenter)
            self.tbl_queue.setItem(i, 1, dim_item)

            # Copies SpinBox
            spin = NoWheelSpinBox()
            spin.setRange(1, 50)
            spin.setValue(item.get("copies", 1))
            spin.valueChanged.connect(lambda val, idx=i: self._on_queue_copies_changed(idx, val))
            self.tbl_queue.setCellWidget(i, 2, spin)

            # Remove Button
            btn_del = AppButton("❌", variant="icon", ui_size="sm")
            btn_del.clicked.connect(lambda _, idx=i: self._on_remove_queue_item(idx))
            self.tbl_queue.setCellWidget(i, 3, btn_del)

        self.refresh_preview()

    def _on_queue_copies_changed(self, idx: int, copies: int):
        if 0 <= idx < len(self.print_queue):
            self.print_queue[idx]["copies"] = copies
            self.refresh_preview()

    def _on_remove_queue_item(self, idx: int):
        if 0 <= idx < len(self.print_queue):
            self.print_queue.pop(idx)
            self._refresh_queue_table()

    def _ensure_pages(self) -> bool:
        """Makes sure sheets have been generated; returns True if there is something to output."""
        if not self._pages:
            self.refresh_preview()
        return bool(self._pages)

    def _on_print_hardware(self):
        if not self._ensure_pages():
            return
        ok = printer.print_sheets(self, self._pages, self.current_paper(), self.is_landscape())
        if ok:
            n = len(self._pages)
            self._notify(f"Print job ({n} page{'s' if n != 1 else ''}) sent to hardware printer!", 5000)

    def _on_export_png(self):
        if not self._ensure_pages():
            return
        filepath, _ = QFileDialog.getSaveFileName(
            self, "Save Sheet as PNG", self._default_filename("png"),
            "PNG Image (*.png)"
        )
        if filepath:
            try:
                written = printer.export_png(self._pages, filepath)
                if len(written) == 1:
                    self._notify(f"Exported PNG: {written[0]}", 4000)
                else:
                    self._notify(f"Exported {len(written)} PNG pages next to: {filepath}", 5000)
            except Exception as e:
                QMessageBox.critical(self, "Export Error", f"Failed saving PNG:\n{e}")

    def _on_export_pdf(self):
        if not self._ensure_pages():
            return
        filepath, _ = QFileDialog.getSaveFileName(
            self, "Save Sheet as PDF", self._default_filename("pdf"),
            "PDF Document (*.pdf)"
        )
        if filepath:
            try:
                printer.export_pdf(self._pages, filepath)
                n = len(self._pages)
                self._notify(f"Exported {n}-page PDF: {filepath}", 4000)
            except Exception as e:
                QMessageBox.critical(self, "Export Error", f"Failed saving PDF:\n{e}")
