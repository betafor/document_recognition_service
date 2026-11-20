"""Таблица с мелкой сеткой (так печатают некоторые 1С-формы поставщиков):
в высоте шапки частые вертикальные линии (осколки заголовков), а в теле
линии только по границам настоящих колонок. Раньше фильтр плотности выбрасывал
все строки тела, и документ давал 0 строк. PDF строится на лету — реальных документов нет.
Плюс склейка «боковой» страницы (колонка «Сума» напечатана на следующей странице)."""
import io

import pytest

from app.controllers.pdf_digital import PdfDigitalController
from app.pipeline import _attach_side_pages

reportlab = pytest.importorskip("reportlab")


def _fine_grid_pdf(rows: list[tuple[str, str, str, str, str, str]]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas

    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4)
    w, h = A4
    c.setFont("Helvetica", 9)
    c.drawString(36, h - 40, "Prybutkova nakladna No 15 vid 28 zhovtnia 2026 r.")   # вид документа в тесте не проверяем
    left, right = 36, 540
    bounds = [36, 67, 115, 335, 382, 414, 477, 540]          # границы 7 логических колонок: №, артикул, товар, к-сть, од., ціна, сума
    fine = [left + i * 15.75 for i in range(33)]             # частая сетка шапки (32 технические колонки)
    top = h - 80
    head_h, row_h = 28, 16
    y_head_bottom = top - head_h

    # шапка: частые вертикали только в её высоте
    for x in fine:
        c.line(x, top, x, y_head_bottom)
    c.line(left, top, right, top)
    c.line(left, y_head_bottom, right, y_head_bottom)
    for x, title in zip(bounds, ["N", "Artykul", "Tovar", "Kilkist", "Od.", "Cina bez PDV", "Suma bez PDV"]):
        c.drawString(x + 2, top - 18, title)

    # тело: вертикали только по границам логических колонок
    y = y_head_bottom
    for r in rows:
        y2 = y - row_h
        for x in bounds:
            c.line(x, y, x, y2)
        c.line(left, y2, right, y2)
        for x, text in zip(bounds, [r[0], r[1], r[2], r[3], r[4], r[5], str(round(float(r[3]) * float(r[5]), 2))]):
            c.drawString(x + 2, y2 + 4, text)
        y = y2
    c.showPage()
    c.save()
    return buf.getvalue()


def test_fine_grid_rows_are_not_thrown_away():
    pdf = _fine_grid_pdf([("1", "A-1", "Gloves nitrile", "10", "pak", "145.00"),
                          ("2", "A-2", "Mask disposable", "100", "pak", "72.50"),
                          ("3", "A-3", "Bags sterile", "5", "pak", "1477.80")])
    doc = PdfDigitalController().extract(pdf)
    rows = doc.pages[0].tables[0].rows
    assert len(rows) == 4                                     # шапка + 3 строки тела, а не 0
    assert [c for c in rows[0] if c][:3] == ["N", "Artykul", "Tovar"]   # заголовок собран из осколков

    assert [r[2] for r in rows[1:]] == ["Gloves nitrile", "Mask disposable", "Bags sterile"]
    assert [r[3] for r in rows[1:]] == ["10", "100", "5"]
    assert [r[6] for r in rows[1:]] == ["1450.0", "7250.0", "7389.0"]


def test_single_row_under_fine_grid_header_is_kept():
    """Документ на одну услугу: одна строка данных под шапкой из осколков."""
    doc = PdfDigitalController().extract(_fine_grid_pdf([("1", "", "Logistics", "22", "sht", "2989.00")]))
    rows = doc.pages[0].tables[0].rows
    assert len(rows) == 2 and rows[1][2] == "Logistics" and rows[1][6] == "65758.0"


def test_side_page_is_glued_to_previous_rows():
    first = [["№", "Код", "Товари", "Кількість", "Ціна"],
             ["1", "01", "Фейрі", "18", "141,26"],
             ["2", "02", "Пропер", "12", "109,38"]]
    side = [["Сума"], ["2 542,68"], ["1 312,56"]]
    merged = _attach_side_pages([first, side])
    assert len(merged) == 1
    assert merged[0][0][-1] == "Сума" and merged[0][1][-1] == "2 542,68" and merged[0][2][-1] == "1 312,56"


def test_ordinary_next_page_is_not_glued():
    """Обычное продолжение таблицы (много колонок, чужое число строк) остаётся отдельной страницей."""
    first = [["№", "Код", "Товари", "Кількість", "Ціна"], ["1", "01", "A", "1", "1,00"]]
    nxt = [["2", "02", "B", "1", "2,00"], ["3", "03", "C", "1", "3,00"]]
    assert len(_attach_side_pages([first, nxt])) == 2
