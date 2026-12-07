"""
tests/test_print_layout.py - Headless tests for multi-paper sheet layout, paging, and export.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PIL import Image

import printer


def _item(w_mm: float, h_mm: float, copies: int = 1, color=(30, 60, 90)):
    return {
        "image": Image.new("RGB", (200, 260), color),
        "width_mm": w_mm,
        "height_mm": h_mm,
        "copies": copies,
        "label": "test",
    }


class TestPaperSizes(unittest.TestCase):
    def test_sheet_pixel_sizes(self):
        self.assertEqual(printer.sheet_size_px(printer.get_paper("a4")), (2480, 3508))
        self.assertEqual(printer.sheet_size_px(printer.get_paper("letter")), (2550, 3300))
        self.assertEqual(printer.sheet_size_px(printer.get_paper("photo_4x6")), (1200, 1800))
        self.assertEqual(printer.sheet_size_px(printer.get_paper("photo_4x6"), landscape=True), (1800, 1200))

    def test_unknown_key_falls_back_to_default(self):
        self.assertEqual(printer.get_paper("nope").key, printer.DEFAULT_PAPER_KEY)

    def test_qpage_size_dimensions(self):
        for paper in printer.PAPER_SIZES:
            size = printer.qpage_size(paper).size(printer.QPageSize.Millimeter)
            self.assertAlmostEqual(size.width(), paper.width_mm, delta=1.0, msg=paper.key)
            self.assertAlmostEqual(size.height(), paper.height_mm, delta=1.0, msg=paper.key)

    def test_page_matches(self):
        self.assertTrue(printer.page_matches((210.2, 296.8), (210.0, 297.0)))
        self.assertFalse(printer.page_matches((215.9, 279.4), (210.0, 297.0)))


class TestGenerateSheets(unittest.TestCase):
    def test_empty_queue_returns_single_blank_page(self):
        pages, placed, too_large = printer.generate_sheets([], printer.get_paper("a4"))
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].size, (2480, 3508))
        self.assertEqual((placed, too_large), (0, 0))

    def test_a4_default_layout_unchanged(self):
        pages, placed, too_large = printer.generate_sheets(
            [_item(35, 45, copies=4)], printer.get_paper("a4"), margin_mm=10, gap_mm=2
        )
        self.assertEqual(len(pages), 1)
        self.assertEqual((placed, too_large), (4, 0))

    def test_overflow_spills_onto_new_pages(self):
        paper = printer.get_paper("photo_4x6")
        pages, placed, too_large = printer.generate_sheets(
            [_item(35, 45, copies=20)], paper, margin_mm=3, gap_mm=2
        )
        # 4x6 @ 3 mm margin fits 2 columns x 3 rows = 6 per page.
        self.assertEqual((placed, too_large), (20, 0))
        self.assertEqual(len(pages), 4)
        for page in pages:
            self.assertEqual(page.size, (1200, 1800))

    def test_landscape_changes_capacity(self):
        paper = printer.get_paper("photo_4x6")
        portrait, _, _ = printer.generate_sheets([_item(35, 45, copies=6)], paper, margin_mm=3)
        landscape, _, _ = printer.generate_sheets([_item(35, 45, copies=6)], paper, landscape=True, margin_mm=3)
        self.assertEqual(len(portrait), 1)
        self.assertEqual(landscape[0].size, (1800, 1200))

    def test_too_large_item_is_skipped(self):
        pages, placed, too_large = printer.generate_sheets(
            [_item(100, 100, copies=2), _item(35, 45, copies=1)],
            printer.get_paper("photo_4x6"),
            margin_mm=3,
        )
        self.assertEqual(len(pages), 1)
        self.assertEqual((placed, too_large), (1, 2))

    def test_full_width_item_starts_at_margin_without_gap(self):
        paper = printer.get_paper("photo_4x6")
        margin_mm = 3.0
        margin_px = printer.mm_to_px(margin_mm)
        page_w, _ = printer.sheet_size_px(paper)
        width_mm = (page_w - 2 * margin_px) / printer.PX_PER_MM
        red = (255, 0, 0)
        pages, placed, _ = printer.generate_sheets(
            [_item(width_mm, 20, color=red)], paper, margin_mm=margin_mm, gap_mm=5, draw_cut_lines=False
        )
        self.assertEqual(placed, 1)
        self.assertEqual(pages[0].getpixel((margin_px, margin_px)), red)
        self.assertEqual(pages[0].getpixel((margin_px, margin_px - 1)), (255, 255, 255))

    def test_resize_is_cached_between_refreshes(self):
        items = [_item(35, 45, copies=2)]
        paper = printer.get_paper("a4")
        printer.generate_sheets(items, paper)
        first = items[0]["_resized"][1]
        printer.generate_sheets(items, paper, margin_mm=5)
        self.assertIs(items[0]["_resized"][1], first)


class TestExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pages = [Image.new("RGB", (1200, 1800), "white"), Image.new("RGB", (1200, 1800), "white")]

    def test_multi_page_pdf(self):
        path = os.path.join(self.tmp.name, "sheet.pdf")
        printer.export_pdf(self.pages, path)
        with open(path, "rb") as fh:
            data = fh.read()
        self.assertIn(b"/Count 2", data)

    def test_multi_page_png(self):
        path = os.path.join(self.tmp.name, "sheet.png")
        written = printer.export_png(self.pages, path)
        self.assertEqual([Path(p).name for p in written], ["sheet_p1.png", "sheet_p2.png"])
        for p in written:
            self.assertTrue(os.path.exists(p))

    def test_single_page_png_uses_given_path(self):
        path = os.path.join(self.tmp.name, "single.png")
        self.assertEqual(printer.export_png(self.pages[:1], path), [path])
        with Image.open(path) as img:
            self.assertEqual(round(img.info["dpi"][0]), printer.DPI)


class TestPrintStudioTab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        from print_studio import PrintStudioTab
        self.tab = PrintStudioTab()
        self.addCleanup(self.tab.deleteLater)

    def _select_paper(self, key: str):
        self.tab.cmb_paper.setCurrentIndex(self.tab.cmb_paper.findData(key))

    def test_defaults_to_a4_portrait(self):
        self.assertEqual(self.tab.current_paper().key, "a4")
        self.assertFalse(self.tab.is_landscape())
        self.assertEqual(self.tab.spin_margin.value(), 10.0)

    def test_paper_change_applies_default_margin_and_labels(self):
        self._select_paper("photo_4x6")
        self.assertEqual(self.tab.spin_margin.value(), 3.0)
        self.assertIn("4 × 6 in Photo", self.tab.btn_print_hw.text())
        self.assertEqual(self.tab._default_filename("pdf"), "PhotoStudio_4_6_in_Photo_300DPI.pdf")
        self.assertEqual(self.tab._pages[0].size, (1200, 1800))

    def test_orientation_toggle_swaps_sheet(self):
        self._select_paper("photo_4x6")
        self.tab.orientation_selector.button("landscape").click()
        self.assertTrue(self.tab.is_landscape())
        self.assertEqual(self.tab._pages[0].size, (1800, 1200))

    def test_page_navigation(self):
        self._select_paper("photo_4x6")
        self.assertTrue(self.tab.page_nav.isHidden())
        self.tab.add_photo(Image.new("RGB", (100, 130), "gray"), 35, 45, copies=10)
        self.assertEqual(self.tab.page_count(), 2)
        self.assertFalse(self.tab.page_nav.isHidden())
        self.assertIn("Placed: 10 photos on 2 pages", self.tab.lbl_queue_status.text())
        self.assertEqual(self.tab.lbl_page.text(), "Page 1 of 2")
        self.assertFalse(self.tab.btn_prev_page.isEnabled())

        self.tab.btn_next_page.click()
        self.assertEqual(self.tab.lbl_page.text(), "Page 2 of 2")
        self.assertFalse(self.tab.btn_next_page.isEnabled())

        # Dropping back to one page clamps the current page and hides the navigator.
        self.tab._on_queue_copies_changed(0, 2)
        self.assertEqual(self.tab.page_count(), 1)
        self.assertEqual(self.tab._page_idx, 0)
        self.assertTrue(self.tab.page_nav.isHidden())

    def test_too_large_reported_in_status(self):
        self._select_paper("photo_4x6")
        self.tab.add_photo(Image.new("RGB", (100, 100), "gray"), 120, 120, copies=1)
        self.assertIn("Too large: 1", self.tab.lbl_queue_status.text())
        self.assertEqual(self.tab.lbl_queue_status.property("tone"), "danger")
        self.assertFalse(self.tab.lbl_too_large_hint.isHidden())
        self.assertIn("95.6 × 146.4 mm", self.tab.lbl_too_large_hint.text())

        # Removing the oversized photo clears the warning.
        self.tab._on_remove_queue_item(0)
        self.assertEqual(self.tab.lbl_queue_status.property("tone"), "accent-bold")
        self.assertTrue(self.tab.lbl_too_large_hint.isHidden())


if __name__ == "__main__":
    unittest.main()
