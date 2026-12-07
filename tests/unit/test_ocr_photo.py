"""Фото под углом: выпрямление по таблице, чистка ячеек, исправление количества, номер/дата после OCR."""
import cv2
import numpy as np

from app.controllers.ocr_image import clean_cell_text, find_grid_tables
from app.header import HeaderExtractor
from app.imaging import preprocess_page
from app.imaging.preprocess import rectify_by_table
from app.models import ParsedLine
from app.ocr_repair import repair_lines
from app.tenants import resolve_header_patterns
from app.models import DocumentKind


def _table_photo(skew: bool) -> np.ndarray:
    img = np.full((900, 1200, 3), 255, np.uint8)
    x0, y0, x1, y1 = 150, 300, 1050, 620
    for i in range(8):                                  # 7 строк
        y = y0 + i * (y1 - y0) // 7
        cv2.line(img, (x0, y), (x1, y), (0, 0, 0), 3)
    for x in (x0, 260, 420, 800, 900, 980, x1):         # 6 колонок
        cv2.line(img, (x, y0), (x, y1), (0, 0, 0), 3)
    cv2.line(img, (150, 120), (1050, 120), (0, 0, 0), 3)   # подчёркивание заголовка
    # текст, чтобы кадр не приняли за повёрнутый на бок (линии без текста не дают ориентации)
    for i in range(6):
        cv2.putText(img, "Pokryttya 120x80 sm 1 sht 31,29910 3129,91", (275, y0 + 30 + i * 46 + 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 1, cv2.LINE_AA)
    cv2.putText(img, "Vydatkova nakladna No 3705 vid 04 grudnya 2026", (150, 100), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                (0, 0, 0), 2, cv2.LINE_AA)
    cv2.putText(img, "Postachalnyk: PP VKF NEMAN, Kyiv, Viskozna 7", (150, 180), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                (0, 0, 0), 1, cv2.LINE_AA)
    cv2.putText(img, "Pokupets: TOV CHILA, Irpin, Soborna 68-A", (150, 220), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                (0, 0, 0), 1, cv2.LINE_AA)
    if skew:                                            # снято под углом: верх уже низа, правый край уходит
        src = np.float32([[0, 0], [1200, 0], [1200, 900], [0, 900]])
        dst = np.float32([[90, 40], [1130, 0], [1200, 900], [0, 880]])
        img = cv2.warpPerspective(img, cv2.getPerspectiveTransform(src, dst), (1200, 900), borderValue=(255, 255, 255))
    return img


def _vertical_lines(img: np.ndarray) -> int:
    pre = preprocess_page(img)
    tables, _ = find_grid_tables(pre.binary)
    return max((len(t.col_lines) for t in tables), default=0)


def test_table_perspective_is_rectified_and_columns_found():
    img = _table_photo(skew=True)
    assert rectify_by_table(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))[1] is True
    assert _vertical_lines(img) == 7


def test_straight_table_is_left_alone():
    assert rectify_by_table(cv2.cvtColor(_table_photo(skew=False), cv2.COLOR_BGR2GRAY))[1] is False


def test_clean_cell_text():
    assert clean_cell_text("—\n6") == "6"
    assert clean_cell_text("| 0000010271") == "0000010271"
    assert clean_cell_text("4239 7 242,99") == "7 242,99"
    assert clean_cell_text("7 242,99") == "7 242,99"
    assert clean_cell_text("2 500") == "2 500"
    assert clean_cell_text("100 200") == "100 200"      # две «группы» не тысячи: без догадок не трогаем


def _line(q, p, a):
    return ParsedLine(line_number=1, raw_name="x", quantity=q, price=p, amount=a)


def test_lost_leading_digit_of_quantity_is_restored():
    ln = _line(500.0, 2.8972, 7242.99)                  # «2 500», цифру закрыла галочка
    assert repair_lines([ln]) == 1 and ln.quantity == 2500.0


def test_quantity_not_changed_without_proof():
    ok = _line(100.0, 31.2991, 3129.91)
    assert repair_lines([ok]) == 0 and ok.quantity == 100.0
    other = _line(500.0, 3.0, 9999.0)                   # частное не целое и не оканчивается на 500
    assert repair_lines([other]) == 0 and other.quantity == 500.0


def test_ocr_sign_variants_give_number_and_date():
    p = resolve_header_patterns(DocumentKind.NAKLADNA)
    h = HeaderExtractor().extract(["сю Видаткова на кладна Ne 3705 в ‘д д 04 04 грудня 2026 р.",
                                   "Договір: Ме 3 від 01.01.2023"], p)
    assert (h.doc_number, h.doc_date) == ("3705", "2026-12-04")


def test_contract_line_is_not_taken_as_document_number():
    p = resolve_header_patterns(DocumentKind.NAKLADNA)
    h = HeaderExtractor().extract(["Договір: Ме 3 від 01.01.2023"], p)
    assert h.doc_number is None


def test_ocr_number_with_letter_prefix_and_date_on_next_line():
    p = resolve_header_patterns(DocumentKind.NAKLADNA)
    h = HeaderExtractor().extract(["Рахунок-фактура", "№ СФ-0011631 від 03.12.26",
                                   "Видаткова накладна Ме РН-0010331", "від 4 Грудня 2026 р."], p)
    assert (h.doc_number, h.doc_date) == ("РН-0010331", "2026-12-04")


def test_edrpou_with_parenthetical_label_and_latin_ipn_label():
    p = resolve_header_patterns(DocumentKind.NAKLADNA)
    h = HeaderExtractor().extract(['ЄДРПОУ 37135507, тел. 044451-77-24', 'ІПН 371355010280, номер свідоцтва',
                                   'Платник ЄДРПОУ (ДРФО) 38435147, обл. тел. 0442289513',
                                   'INH 371355010280 в AT "КРЕДОБАНК"'], p)
    values = {(i.type, i.value) for i in h.recognized_identifiers}
    assert {("EDRPOU", "37135507"), ("EDRPOU", "38435147"), ("IPN", "371355010280")} <= values
