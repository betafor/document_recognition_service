"""Двоичный .xls (Excel 97-2003): синтетический лист, собранный через xlwt."""
import io

import xlwt

from app.controllers.manager import ControllerManager
from app.controllers.office import has_xls_macros, is_xls
from app.models import DocumentClass
from app.pipeline import parse_extracted


def _sheet(two_line_header: bool) -> bytes:
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Накладна")
    ws.write(0, 3, "НАКЛАДНА № 310 від \"23\" грудня 2026р.")
    ws.write(1, 1, "Постачальник:")
    ws.write(1, 3, "ФОП Тестовий Постачальник")
    ws.write(2, 1, "Отримувач:")
    ws.write(2, 3, "ФОП Тестовий Покупець")
    for c, title in zip((1, 2, 6, 9, 11, 12), ("№", "Назва", "Од. вим.", "Кількість", "Ціна", "Сума,")):
        ws.write(4, c, title)
    first = 5
    if two_line_header:
        ws.write(5, 1, "п/п"); ws.write(5, 11, "грн"); ws.write(5, 12, "грн")
        first = 8                                    # две пустые строки рамки между шапкой и товарами
    rows = [("Товар А", "уп", 20, 128.0, 2560.0), ("Товар Б", "уп", 10, 150.0, 1500.0), ("Товар В", "уп", 50, 302.82, 15141.0)]
    for i, (name, unit, qty, price, amount) in enumerate(rows):
        r = first + i
        ws.write(r, 1, i + 1); ws.write(r, 2, name); ws.write(r, 6, unit)
        ws.write(r, 9, qty); ws.write(r, 11, price); ws.write(r, 12, amount)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xls_is_detected_as_office_document():
    data = _sheet(False)
    assert is_xls(data)
    assert ControllerManager().detect_document_class(data) == DocumentClass.OFFICE_DOCUMENT


def test_xls_goods_rows_and_header():
    result = parse_extracted(ControllerManager().extract(_sheet(False)))
    assert [(l.raw_name, l.quantity, l.price, l.amount) for l in result.lines] == [
        ("Товар А", 20.0, 128.0, 2560.0), ("Товар Б", 10.0, 150.0, 1500.0), ("Товар В", 50.0, 302.82, 15141.0)]
    assert result.header.doc_number == "310" and result.header.doc_date == "2026-12-23"


def test_xls_header_in_two_lines():
    result = parse_extracted(ControllerManager().extract(_sheet(True)))
    assert [l.amount for l in result.lines] == [2560.0, 1500.0, 15141.0]


def test_not_xls():
    assert not is_xls(b"%PDF-1.4 text")
    assert not is_xls(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100)     # OLE-заголовок без книги
    assert has_xls_macros("_VBA_PROJECT".encode("utf-16-le"))
    assert not has_xls_macros(_sheet(False))
