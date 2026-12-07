"""
printer.py - Multi-paper 2D Shelf Bin-Packing & 1:1 Physical Hardware Printing Engine.
Lays photos out at exact physical size on any supported paper (A4, Letter, 4x6, ...),
spills onto additional pages as needed, and prints without driver auto-scaling.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

from PIL import Image, ImageDraw
from PySide6.QtPrintSupport import QPrinter, QPrintDialog
from PySide6.QtGui import QPainter, QPageSize, QPageLayout, QImage
from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtWidgets import QMessageBox

DPI = 300
PX_PER_MM = DPI / 25.4  # ~11.8110236

# Tolerance (mm) when comparing the printer's selected paper to the layout paper.
PAPER_MATCH_TOLERANCE_MM = 1.0


@dataclass(frozen=True)
class PaperSize:
    """A printable paper definition. Dimensions are always stored in portrait orientation."""
    key: str
    label: str
    width_mm: float
    height_mm: float
    default_margin_mm: float
    qt_id: Optional[QPageSize.PageSizeId] = None


PAPER_SIZES: List[PaperSize] = [
    PaperSize("a4", "A4 (210 × 297 mm)", 210.0, 297.0, 10.0, QPageSize.A4),
    PaperSize("a5", "A5 (148 × 210 mm)", 148.0, 210.0, 8.0, QPageSize.A5),
    PaperSize("letter", "US Letter (8.5 × 11 in)", 215.9, 279.4, 10.0, QPageSize.Letter),
    PaperSize("legal", "US Legal (8.5 × 14 in)", 215.9, 355.6, 10.0, QPageSize.Legal),
    PaperSize("photo_4x6", "4 × 6 in Photo", 101.6, 152.4, 3.0),
    PaperSize("photo_5x7", "5 × 7 in Photo", 127.0, 177.8, 3.0),
    PaperSize("photo_3_5x5", "3.5 × 5 in Photo", 88.9, 127.0, 3.0),
    PaperSize("photo_8x10", "8 × 10 in Photo", 203.2, 254.0, 5.0),
]
DEFAULT_PAPER_KEY = "a4"

_PAPER_BY_KEY: Dict[str, PaperSize] = {p.key: p for p in PAPER_SIZES}


def get_paper(key: str) -> PaperSize:
    """Returns the PaperSize for key, falling back to the default paper."""
    return _PAPER_BY_KEY.get(key, _PAPER_BY_KEY[DEFAULT_PAPER_KEY])


def paper_size_mm(paper: PaperSize, landscape: bool = False) -> Tuple[float, float]:
    """Returns (width_mm, height_mm) of the paper in the requested orientation."""
    if landscape:
        return paper.height_mm, paper.width_mm
    return paper.width_mm, paper.height_mm


def mm_to_px(mm: float) -> int:
    """Converts millimeters to pixels at the engine DPI."""
    return round(mm * PX_PER_MM)


def sheet_size_px(paper: PaperSize, landscape: bool = False) -> Tuple[int, int]:
    """Returns the 300-DPI sheet pixel dimensions for the paper and orientation."""
    w_mm, h_mm = paper_size_mm(paper, landscape)
    return mm_to_px(w_mm), mm_to_px(h_mm)


def qpage_size(paper: PaperSize) -> QPageSize:
    """Returns a QPageSize for the paper (standard Qt id when available, else custom mm size)."""
    if paper.qt_id is not None:
        return QPageSize(paper.qt_id)
    return QPageSize(QSizeF(paper.width_mm, paper.height_mm), QPageSize.Millimeter, paper.label)


def pil_to_qimage(pil_img: Image.Image) -> QImage:
    """Converts a PIL Image to a PySide6 QImage safely."""
    rgb = pil_img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format_RGB888)
    return qimg.copy()


def _resized_item_image(item: Dict[str, Any], w_px: int, h_px: int) -> Image.Image:
    """Returns the item's image resized to (w_px, h_px), cached on the item to avoid re-resizing."""
    cached = item.get("_resized")
    if cached is not None and cached[0] == (w_px, h_px):
        return cached[1]
    resized = item["image"].convert("RGB").resize((w_px, h_px), Image.LANCZOS)
    item["_resized"] = ((w_px, h_px), resized)
    return resized


def generate_sheets(
    queue_items: List[Dict[str, Any]],
    paper: PaperSize,
    landscape: bool = False,
    margin_mm: float = 10.0,
    gap_mm: float = 2.0,
    draw_cut_lines: bool = True,
) -> Tuple[List[Image.Image], int, int]:
    """
    Arranges photos on one or more 300-DPI sheets of the given paper using 2D shelf bin-packing.
    When a page fills up, packing continues on a new page.

    Each item in queue_items:
    {
        "image": PIL.Image,
        "width_mm": float,
        "height_mm": float,
        "copies": int,
        "label": str (optional)
    }

    Returns:
    (pages, placed_count, too_large_count) — pages always holds at least one sheet;
    too_large_count counts copies whose size exceeds the printable area of an empty page.
    """
    page_w, page_h = sheet_size_px(paper, landscape)
    margin_px = mm_to_px(margin_mm)
    gap_px = mm_to_px(gap_mm)
    printable_w = page_w - 2 * margin_px
    printable_h = page_h - 2 * margin_px

    pages: List[Image.Image] = []
    canvas: Optional[Image.Image] = None
    draw: Optional[ImageDraw.ImageDraw] = None
    cursor_x = cursor_y = margin_px
    shelf_height = 0

    def new_page() -> None:
        nonlocal canvas, draw, cursor_x, cursor_y, shelf_height
        canvas = Image.new("RGB", (page_w, page_h), (255, 255, 255))
        draw = ImageDraw.Draw(canvas)
        pages.append(canvas)
        cursor_x = cursor_y = margin_px
        shelf_height = 0

    new_page()
    placed_count = 0
    too_large_count = 0

    for item in queue_items:
        w_mm = float(item.get("width_mm", 35.0))
        h_mm = float(item.get("height_mm", 45.0))
        copies = int(item.get("copies", 1))

        w_px = max(10, mm_to_px(w_mm))
        h_px = max(10, mm_to_px(h_mm))

        if w_px > printable_w or h_px > printable_h:
            # Cannot fit on any page with the current margins.
            too_large_count += copies
            continue

        resized_item = _resized_item_image(item, w_px, h_px)

        for _ in range(copies):
            # Wrap to the next shelf only if this row already holds something.
            if cursor_x > margin_px and cursor_x + w_px > page_w - margin_px:
                cursor_x = margin_px
                cursor_y += shelf_height + gap_px
                shelf_height = 0

            # Spill onto a new page when the shelf runs past the bottom margin.
            if cursor_y + h_px > page_h - margin_px:
                new_page()

            canvas.paste(resized_item, (cursor_x, cursor_y))
            if draw_cut_lines:
                draw.rectangle(
                    [cursor_x, cursor_y, cursor_x + w_px - 1, cursor_y + h_px - 1],
                    outline=(200, 200, 200),
                    width=1,
                )

            placed_count += 1
            cursor_x += w_px + gap_px
            shelf_height = max(shelf_height, h_px)

    return pages, placed_count, too_large_count


def page_matches(actual_mm: Tuple[float, float], expected_mm: Tuple[float, float],
                 tolerance_mm: float = PAPER_MATCH_TOLERANCE_MM) -> bool:
    """True if two (width, height) mm sizes match within tolerance."""
    return (abs(actual_mm[0] - expected_mm[0]) <= tolerance_mm
            and abs(actual_mm[1] - expected_mm[1]) <= tolerance_mm)


def print_sheets(parent_widget, pages: List[Image.Image], paper: PaperSize, landscape: bool = False) -> bool:
    """
    Sends the 300-DPI sheets to a hardware printer via QPrinter, one sheet per printed page.
    Uses a full-page 0 mm margin layout and draws each sheet at its exact physical size
    so the driver never rescales photos.
    """
    if not pages:
        return False

    printer = QPrinter(QPrinter.HighResolution)
    printer.setPageSize(qpage_size(paper))
    printer.setPageOrientation(QPageLayout.Landscape if landscape else QPageLayout.Portrait)
    printer.setFullPage(True)
    printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Millimeter)

    dialog = QPrintDialog(printer, parent_widget)
    if dialog.exec() != QPrintDialog.Accepted:
        return False

    expected_mm = paper_size_mm(paper, landscape)
    full_rect = printer.pageLayout().fullRect(QPageLayout.Millimeter)
    actual_mm = (full_rect.width(), full_rect.height())
    if not page_matches(actual_mm, expected_mm):
        answer = QMessageBox.warning(
            parent_widget,
            "Paper Size Mismatch",
            (
                f"The printer is set to {actual_mm[0]:.1f} × {actual_mm[1]:.1f} mm paper, "
                f"but the layout is {expected_mm[0]:.1f} × {expected_mm[1]:.1f} mm "
                f"({paper.label}, {'landscape' if landscape else 'portrait'}).\n\n"
                "Photos will still print at their true size, but may be cut off or misplaced.\n"
                "Print anyway?"
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False

    device_dpi = printer.resolution()
    painter = QPainter(printer)
    try:
        for idx, page in enumerate(pages):
            if idx > 0:
                printer.newPage()
            qimg = pil_to_qimage(page)
            target = QRectF(0, 0, page.width / DPI * device_dpi, page.height / DPI * device_dpi)
            painter.drawImage(target, qimg, QRectF(qimg.rect()))
    finally:
        painter.end()
    return True


def export_png(pages: List[Image.Image], filepath: str) -> List[str]:
    """
    Exports sheets as 300-DPI PNGs. A single page is saved to filepath; multiple pages are
    saved as <stem>_p1.png, <stem>_p2.png, ... Returns the list of written paths.
    """
    if not pages:
        return []
    if len(pages) == 1:
        pages[0].save(filepath, "PNG", dpi=(DPI, DPI))
        return [filepath]

    base = Path(filepath)
    suffix = base.suffix or ".png"
    written = []
    for idx, page in enumerate(pages, start=1):
        out = str(base.with_name(f"{base.stem}_p{idx}{suffix}"))
        page.save(out, "PNG", dpi=(DPI, DPI))
        written.append(out)
    return written


def export_pdf(pages: List[Image.Image], filepath: str) -> None:
    """Exports all sheets to a single multi-page PDF at 300 DPI (page size follows each sheet)."""
    if not pages:
        return
    pages[0].save(
        filepath,
        "PDF",
        resolution=float(DPI),
        save_all=True,
        append_images=pages[1:],
    )
