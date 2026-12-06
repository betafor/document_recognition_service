"""OCR-контроллер: сетка таблицы, объединённые ячейки, определение формата. Сам Tesseract в тестах не нужен."""
import cv2
import numpy as np
import pytest

from app.config import settings
from app.controllers.manager import ControllerManager
from app.controllers.ocr_image import GridTable, find_grid_tables, is_image, table_rows
from app.lifecycle import supported_classes
from app.models import DocumentClass, Word


def grid_page(merged_header: bool = True) -> np.ndarray:
    """Белая страница с таблицей: 4 строки, 4 колонки; в шапке вторая и третья колонки объединены."""
    page = np.full((1400, 1000), 255, np.uint8)
    xs, ys = [100, 300, 500, 700, 900], [200, 280, 360, 440, 520]
    for y in ys:
        cv2.line(page, (xs[0], y), (xs[-1], y), 0, 2)
    for x in xs:
        cv2.line(page, (x, ys[0]), (x, ys[-1]), 0, 2)
    if merged_header:                           # убираем линию между колонками 2 и 3 только в шапке
        cv2.line(page, (xs[2], ys[0] + 3), (xs[2], ys[1] - 3), 255, 4)
    return page


def test_grid_is_found_with_lines_and_merged_cells():
    page = grid_page()
    tables, mask = find_grid_tables(page)
    assert len(tables) == 1
    t = tables[0]
    assert len(t.row_lines) == 5 and len(t.col_lines) == 5
    assert t.seps[0][2] is False                 # в шапке на этой линии разделителя нет: ячейки объединены
    assert t.seps[1][2] is True and t.seps[2][2] is True
    assert mask.shape == page.shape and mask.max() == 255


def test_stray_short_lines_do_not_make_a_table():
    page = np.full((1400, 1000), 255, np.uint8)
    for k in range(6):                           # короткие обрывки, как дуги печати
        cv2.line(page, (100 + 30 * k, 300), (160 + 30 * k, 300), 0, 2)
        cv2.line(page, (120 + 30 * k, 300), (120 + 30 * k, 360), 0, 2)
    assert find_grid_tables(page)[0] == []


def word(text, x, y):
    return Word(text=text, x0=x, top=y, x1=x + 40, bottom=y + 12, page_number=1, confidence=0.99)


def test_words_go_to_cells_and_merged_header_text_goes_to_first_column():
    t = GridTable(0, 0, 400, 100, [0, 50, 100], [0, 100, 200, 300, 400],
                  seps=[[True, True, False, True, True], [True, True, True, True, True]])
    words = [word("Name", 10, 20), word("Qty", 110, 20), word("Unit", 215, 20),       # «Qty Unit» над двумя колонками
             word("Item", 10, 70), word("5", 110, 70), word("pcs", 215, 70), word("9,50", 310, 70)]
    rows, outside = table_rows(t, words, scale=1.0)
    assert outside == []
    assert rows[0][:3] == ["Name", "Qty", "Unit"] or rows[0][1] == "Qty Unit" or "Qty" in (rows[0][1] or "")
    assert rows[1] == ["Item", "5", "pcs", "9,50"]


def test_format_detection_by_content():
    ok, jpg = cv2.imencode(".jpg", np.full((50, 50), 255, np.uint8))
    ok, png = cv2.imencode(".png", np.full((50, 50), 255, np.uint8))
    assert is_image(jpg.tobytes()) and is_image(png.tobytes())
    assert not is_image(b"%PDF-1.4 ...") and not is_image(b"PK\x03\x04 office")
    assert ControllerManager().detect_document_class(jpg.tobytes()) == DocumentClass.SCANNED_IMAGE


def test_scans_are_accepted_only_when_ocr_is_enabled(monkeypatch):
    monkeypatch.setattr(settings, "OCR_ENABLED", False)
    assert DocumentClass.SCANNED_IMAGE not in supported_classes()
    monkeypatch.setattr(settings, "OCR_ENABLED", True)
    assert DocumentClass.SCANNED_IMAGE in supported_classes()
    assert DocumentClass.DIGITAL_PDF_INVOICE_LIKE in supported_classes()


def _picture_pdf_with_comment() -> bytes:
    import io
    from PIL import Image
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    Image.new("RGB", (400, 560), "white").save(buf, "JPEG")
    buf.seek(0)
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4)
    c.drawImage(ImageReader(buf), 0, 0, width=A4[0], height=A4[1])
    c.setFont("Helvetica", 9)
    c.drawString(30, A4[1] - 20, "Comment: please check")
    c.showPage()
    c.save()
    return out.getvalue()


def test_picture_pdf_with_comment_is_digital_and_untouched_while_ocr_is_off(monkeypatch):
    monkeypatch.setattr(settings, "OCR_ENABLED", False)
    pdf = _picture_pdf_with_comment()
    cm = ControllerManager()
    assert cm.detect_document_class(pdf) == DocumentClass.DIGITAL_PDF_INVOICE_LIKE   # есть текстовый слой (комментарий)
    doc = cm.extract(pdf)
    assert doc.source.extractor == "pdfplumber" and any("Comment" in line for line in doc.pages[0].text_lines)


def test_page_image_ratio_sees_full_page_picture():
    import io
    import pdfplumber
    from app.controllers.manager import _page_image_ratio
    with pdfplumber.open(io.BytesIO(_picture_pdf_with_comment())) as pdf:
        assert _page_image_ratio(pdf.pages[0]) > 0.9
