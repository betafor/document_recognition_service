"""Офисный контроллер (docx/xlsx -> ExtractedDocument) и весь пайплайн на нём.

Контрольные документы — та же накладная №2482 и тот же рахунок НФ-658086, что лежат
в tests/fixtures как PDF, только «сохранённые» в Excel/Word (собраны из XML, см.
office_builders). Строки должны совпасть с разбором PDF один в один."""
from pathlib import Path

import pytest

from app.controllers.manager import ControllerManager
from app.controllers.office import OfficeController, _format_number
from app.models import DocumentClass, DocumentKind
from app.pipeline import parse_extracted
from tests.unit.office_builders import docx_table, make_docx, make_xlsx

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_documents"

ITEMS_2482 = [
    ("1", "-", 'Простирадло в рулоні "Лайт" (0.6х100 м), бірюзовий', 130, "шт", "2009", 124.5, "-", 16185),
    ("2", "-", 'Простирадло в рулоні "Лайт" (0.6х500 м), бірюзовий', 78, "шт", "2009", 585.5, "-", 45669),
    ("3", "-", 'Простирадло в рулоні "Лайт" (0.8х100 м), бірюзовий', 52, "шт", "2009", 158.5, "-", 8242),
    ("4", "-", 'Простирадло в рулоні "Медіум" (0.6х500 м), білі', 63, "шт", "2009", 650, "-", 40950),
    ("5", "-", 'Простирадло в рулоні "Медіум" (0.6х500 м), блакитні', 3, "шт", "2009", 658, "-", 1974),
    ("6", "-", 'Простирадло в рулоні "Стандарт" (0.8х100 м), блакитні', 20, "шт", "2009", 247, "-", 4940),
    ("7", "2020126010019", "Шапочка спанбонд, біла (100 штук)", 200, "пак", "2110", 64, "-", 12800),
]
HEADER_2482 = ["№", "Артикул", "Товар", "Кіл-сть", "Од.", "Код одиниці", "Ціна без ПДВ", "Знижка", "Сума без ПДВ"]
TEXT_2482_TOP = [
    "ВИДАТКОВА НАКЛАДНА № 2482 від 31 серпня 2026 р.",
    'Постачальник : Товариство з обмеженою відповідальністю "САНГИГ"',
    'IBAN UA643510050000026003634534700, у банку ПАТ "УКРСИББАНК", м.Київ,',
    "код за ЄДРПОУ 40941033, ІПН 409410320378,",
    'Покупець : ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ "ЧІЛА"',
]
TEXT_2482_BOTTOM = ["Всього: 130 760,00", "Сума ПДВ: 26 152,00", "Всього із ПДВ: 156 912,00"]


def _lines(parsed):
    return [(l.raw_name, l.quantity, l.price, l.amount, l.unit, l.unit_code) for l in parsed.lines]


@pytest.fixture(scope="module")
def pdf_2482():
    from app.controllers.pdf_digital import PdfDigitalController
    return parse_extracted(PdfDigitalController().extract((FIXTURES / "nakladna_2482.pdf").read_bytes()))


# ------------------------------------------------------------------ xlsx

# Мелкая сетка 1С: 34 технические колонки (A..AH), настоящие колонки — объединения.
FINE_GRID = [(0, 2), (2, 4), (6, 13), (19, 3), (22, 2), (24, 2), (26, 3), (29, 2), (31, 3)]


def _xlsx_2482() -> bytes:
    rows = {}
    r = 1
    for text in TEXT_2482_TOP:                      # шапка: одна широкая ячейка на строку
        label, sep, rest = text.partition(" : ")
        rows[r] = [(0, 5, label + ":"), (5, 29, rest)] if sep else [(0, 34, text)]
        r += 1
    r += 1
    rows[r] = [(c, w, h) for (c, w), h in zip(FINE_GRID, HEADER_2482)]
    for item in ITEMS_2482:
        r += 1
        rows[r] = [(c, w, v) for (c, w), v in zip(FINE_GRID, item)]
    r += 1
    for text in TEXT_2482_BOTTOM:                   # итоги: подпись + сумма, две ячейки
        r += 1
        label, _, amount = text.partition(": ")
        rows[r] = [(24, 7, label + ":"), (31, 3, amount)]
    return make_xlsx([{"name": "TDSheet", "rows": rows}])


def test_xlsx_1c_fine_grid_gives_same_lines_as_pdf(pdf_2482):
    parsed = parse_extracted(OfficeController().extract(_xlsx_2482()))
    assert parsed.kind == DocumentKind.NAKLADNA
    assert _lines(parsed) == _lines(pdf_2482)
    assert abs(sum(l.amount for l in parsed.lines) - 130760.00) < 0.01
    assert (parsed.header.doc_number, parsed.header.doc_date) == ("2482", "2026-08-31")
    assert {i.value for i in parsed.header.recognized_identifiers} >= {"40941033", "409410320378"}


def test_xlsx_text_outside_table_becomes_text_lines_and_table_is_logical_columns():
    doc = OfficeController().extract(_xlsx_2482())
    assert doc.source.file_class == DocumentClass.OFFICE_DOCUMENT
    page = doc.pages[0]
    assert page.tables[0].rows[0] == HEADER_2482          # 9 настоящих колонок, а не 34 технические
    assert len(page.tables[0].rows) == 1 + len(ITEMS_2482)
    text = " ".join(page.text_lines)
    assert "ВИДАТКОВА" in text and "40941033" in text and "Всього:" in text
    assert "Простирадло" not in text                  # строки таблицы из текста вычтены
    assert page.words == [] and doc.source.extractor == "office-xml" and page.page_number == 1


def test_xlsx_plain_table_without_merges_and_with_empty_cells():
    """Простая таблица «руками»: без объединений, у части строк пустой артикул
    (пустой ячейки в XML нет вовсе) — колонки не должны съехать."""
    rows = {1: [(0, 1, "Видаткова накладна № 15 від 02.11.2026")],
            3: [(c, 1, h) for c, h in enumerate(["№", "Артикул", "Найменування", "Кількість", "Ціна", "Сума"])]}
    data = [(1, None, "Рукавички нітрилові", 10, 2.5, 25), (2, "A-7", "Маска медична", 3, 1.25, 3.75),
            (3, None, "Бахіли", 100, 0.4, 40)]
    for i, item in enumerate(data):
        rows[4 + i] = [(c, 1, v) for c, v in enumerate(item) if v is not None]
    parsed = parse_extracted(OfficeController().extract(make_xlsx([{"rows": rows}])))
    assert [(l.raw_name, l.quantity, l.price, l.amount) for l in parsed.lines] == [
        ("Рукавички нітрилові", 10, 2.5, 25), ("Маска медична", 3, 1.25, 3.75), ("Бахіли", 100, 0.4, 40)]


def test_xlsx_hidden_sheet_skipped_dates_and_percents_formatted():
    doc = OfficeController().extract(make_xlsx([
        {"name": "служебный", "hidden": True, "rows": {1: [(0, 1, "не читать")]}},
        {"name": "Накладна", "rows": {1: [(0, 1, "Дата:"), (1, 1, 46336), (2, 1, 0.2)]},
         "styles": {(1, 1): "date", (1, 2): "percent"}},
    ]))
    assert len(doc.pages) == 1
    assert doc.pages[0].text_lines == ["Дата: 10.11.2026 20%"]


@pytest.mark.parametrize("raw, text", [
    ("16185", "16185"), ("16185.0", "16185"), ("124.5", "124,5"), ("6.792", "6,792"),
    ("0.30000000000000004", "0,3"), ("-12.5", "-12,5"), ("1E-3", "0,001"),
])
def test_xlsx_numbers_use_decimal_comma(raw, text):
    """Точка + три цифры FloatUtils читает как тысячи («6.792» -> 6792), поэтому числа
    из Excel отдаём с десятичной запятой: «6,792» однозначно 6.792."""
    assert _format_number(raw) == text


# ------------------------------------------------------------------ docx

def test_docx_word_table_gives_same_lines_as_pdf(pdf_2482):
    blocks = TEXT_2482_TOP + [docx_table([HEADER_2482] + [list(map(_fmt, it)) for it in ITEMS_2482])] + TEXT_2482_BOTTOM
    parsed = parse_extracted(OfficeController().extract(make_docx(blocks)))
    assert parsed.kind == DocumentKind.NAKLADNA
    assert _lines(parsed) == _lines(pdf_2482)
    assert (parsed.header.doc_number, parsed.header.doc_date) == ("2482", "2026-08-31")


def _fmt(v):
    """Число как его печатает Word-форма: «16 185,00»."""
    if isinstance(v, (int, float)):
        return f"{v:,.2f}".replace(",", " ").replace(".", ",")
    return v


def test_docx_rakhunok_bank_table_first_goods_table_second_and_merged_header():
    """Счёт: первой идёт таблица реквизитов банка, товарная — второй; в шапке товаров
    объединения (вертикальные и горизонтальные) — колонки всё равно на месте."""
    bank = docx_table([["Отримувач", "Код", "Рахунок"],
                       ['ТОВ "ЧІЛА"', "38435147", "UA693052990000026002000132366"]])
    goods = docx_table([
        ["№", "Артикул", {"text": "Товари (роботи, послуги)", "span": 2}, "Кіл-сть", "Од.", "Ціна без ПДВ", "Сума без ПДВ"],
        ["1", "01873", {"text": "Простирадло спанбонд ЛАЙТ 17мкм (0,8м*100м)(БІРЮЗОВЕ)", "span": 2},
         "12", "шт", "194,17", "2 330,04"],
        ["2", "01900", {"text": "Простирадло спанбонд ЛАЙТ 17мкм (0,6м*100м)(бірюзове)", "span": 2},
         "30", "шт", "155,00", "4 650,00"],
    ])
    doc = OfficeController().extract(make_docx([
        "Зразок заповнення платіжного доручення", bank,
        "Рахунок на оплату № 658086 від 09 листопада 2026 р.",
        'Постачальник: ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ "ЧІЛА"',
        "код за ЄДРПОУ 38435147, ІПН 384351410316", goods,
        "Всього: 6 980,04", "Всього із ПДВ: 8 376,05",
    ]))
    assert doc.pages[0].tables[0].rows[0] == ["Отримувач", "Код", "Рахунок"]
    parsed = parse_extracted(doc)
    assert parsed.kind == DocumentKind.RAKHUNOK
    assert [(l.raw_name[:24], l.quantity, l.price, l.amount, l.unit) for l in parsed.lines] == [
        ("Простирадло спанбонд ЛАЙ", 12, 194.17, 2330.04, "шт"),
        ("Простирадло спанбонд ЛАЙ", 30, 155.0, 4650.0, "шт")]
    assert (parsed.header.doc_number, parsed.header.doc_date) == ("658086", "2026-11-09")


def test_docx_vertical_merge_continuation_is_empty():
    doc = OfficeController().extract(make_docx([docx_table([
        [{"text": "Група", "vmerge": "restart"}, "Товар", "Кіл-сть", "Сума"],
        [{"vmerge": "continue"}, "Бахіли", "100", "40,00"],
        [{"vmerge": "continue"}, "Маска", "3", "3,75"],
    ])]))
    assert doc.pages[0].tables[0].rows == [["Група", "Товар", "Кіл-сть", "Сума"],
                                           [None, "Бахіли", "100", "40,00"], [None, "Маска", "3", "3,75"]]


def test_docx_layout_table_with_two_columns_is_text():
    """Таблица-«вёрстка» в две колонки (подпись | значение) — это шапка, а не таблица."""
    doc = OfficeController().extract(make_docx([docx_table([
        ["Постачальник:", 'ТОВ "САНГИГ"'], ["Покупець:", 'ТОВ "ЧІЛА"']])]))
    page = doc.pages[0]
    assert page.tables == [] and " ".join(page.text_lines) == 'Постачальник: ТОВ "САНГИГ" Покупець: ТОВ "ЧІЛА"'


# ------------------------------------------------------------------ определение формата

def test_manager_detects_office_by_content_not_by_name():
    m = ControllerManager()
    assert m.detect_document_class(_xlsx_2482(), "upload.bin") == DocumentClass.OFFICE_DOCUMENT
    assert m.detect_document_class(make_docx(["x"]), "") == DocumentClass.OFFICE_DOCUMENT
    assert m.detect_document_class(b"PK-not-a-zip", "x.docx") == DocumentClass.UNKNOWN
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100        # старый двоичный .doc/.xls
    assert m.detect_document_class(ole, "old.xls") == DocumentClass.UNKNOWN
    pdf = (FIXTURES / "akt_77.pdf").read_bytes()
    assert m.detect_document_class(pdf, "no_extension") == DocumentClass.DIGITAL_PDF_INVOICE_LIKE


def test_manager_extract_routes_by_content():
    m = ControllerManager()
    assert m.extract(_xlsx_2482()).source.file_class == DocumentClass.OFFICE_DOCUMENT
    pdf = (FIXTURES / "akt_77.pdf").read_bytes()
    assert m.extract(pdf).source.file_class == DocumentClass.DIGITAL_PDF_INVOICE_LIKE


# ------------------------------------------------------------------ безопасность

def _with_part(original: bytes, name: str, data: str) -> bytes:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(original)) as src, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            if item.filename != name:                  # заменяемую часть не копируем (без дублей имён)
                dst.writestr(item.filename, src.read(item.filename))
        dst.writestr(name, data)
    return buf.getvalue()


def test_macro_enabled_files_are_rejected():
    from app.controllers.office import UnsafeOfficeFile
    macro = _with_part(make_docx(["x"]), "word/vbaProject.bin", "binary")
    assert ControllerManager().detect_document_class(macro, "a.docm") == DocumentClass.UNKNOWN
    with pytest.raises(UnsafeOfficeFile):
        OfficeController().extract(macro)


def test_xml_with_external_entity_is_not_expanded():
    from defusedxml import DefusedXmlException
    evil = _with_part(make_docx(["x"]), "word/document.xml",
                      '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
                      '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                      '<w:body><w:p><w:r><w:t>&e;</w:t></w:r></w:p></w:body></w:document>')
    with pytest.raises(DefusedXmlException):
        OfficeController().extract(evil)


def test_zip_bomb_part_is_rejected(monkeypatch):
    import app.controllers.office as office
    monkeypatch.setattr(office, "MAX_PART_BYTES", 1000)
    monkeypatch.setattr(office, "MAX_UNPACKED_BYTES", 10 ** 9)
    big = _with_part(make_docx(["x"]), "word/document.xml",
                     '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                     + "<w:p/>" * 1000 + "</w:body></w:document>")
    with pytest.raises(office.UnsafeOfficeFile):
        OfficeController().extract(big)


# ------------------------------------------------------------------ Word-выгрузка 1С (реальный образец: прибуткова накладна)

def test_docx_1c_export_empty_grid_cells_blank_rows_and_second_header_row():
    """Word-печатная форма 1С: каждая строка — десятки пустых клеток сетки, заголовок документа
    лежит В ТАБЛИЦЕ, под шапкой товаров идёт строка пустых объединённых рамок, а между строками
    товаров — пустые строки-отступы. Раньше строк не находилось вовсе (нуль строк, вид unknown)."""
    blank = [None] * 8
    title = docx_table([
        blank,
        [None, "Прибуткова накладна № 77 від 11 листопада 2026 р."] + [None] * 8,
        [None, "(Надходження від постачальника)"] + [None] * 8,
        blank,
        [None, "Постачальник:", None, None, None, 'ТОВ "Тест", ІПН 123456789012, ЄДРПОУ 12345678', None, None, None],
    ])
    goods = docx_table([
        [None, "№", "Код", "Товари", {"text": "Місць", "span": 2}, {"text": "Кількість", "span": 2}, "Ціна", "Сума"],
        [None, None, None, None, {"text": None, "span": 2}, {"text": None, "span": 2}, None, None],
        [None] * 11,
        [None, "1", "A-1", "Тестовий товар А", None, None, "10", "пак", "145,00", "1 450,00"],
        [None] * 11,
        [None, "2", "A-2", "Тестовий товар Б", None, None, "2", "шт", "72,50", "145,00"],
        [None] * 11,
    ])
    totals = docx_table([[None, "Разом: 1 595,00"] + [None] * 8, [None, "Сума ПДВ: 265,83"] + [None] * 8])
    parsed = parse_extracted(OfficeController().extract(make_docx([title, goods, totals])))
    assert parsed.kind == DocumentKind.NAKLADNA
    assert [(l.raw_name, l.quantity, l.unit, l.price, l.amount) for l in parsed.lines] == [
        ("Тестовий товар А", 10, "пак", 145.0, 1450.0), ("Тестовий товар Б", 2, "шт", 72.5, 145.0)]
    assert (parsed.header.doc_number, parsed.header.doc_date) == ("77", "2026-11-11")
    assert {i.value for i in parsed.header.recognized_identifiers} >= {"12345678"}
