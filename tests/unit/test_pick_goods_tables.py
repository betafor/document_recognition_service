"""Счёт на оплату: первой на странице идёт таблица банковских реквизитов, товарная — следом.
Синтетика без реальных данных."""
from app.models import DocumentClass, DocumentKind, ExtractedDocument, ExtractedPage
from app.pipeline import _assemble_by_header, _pick_goods_tables

BANK = [["Банк получателя", "БИК", "Сч. №"], ["Тестбанк", "044525000", "30101810000000000000"]]
GOODS = [
    ["№", "Товары (работы, услуги)", "Кол-во", "Ед.", "Цена", "Сумма"],
    ["1", "Тестовый товар А", "2", "шт", "100,00", "200,00"],
    ["2", "Тестовый товар Б", "1", "шт", "50,00", "50,00"],
]


def _doc(main, alt):
    return ExtractedDocument(source_document_class=DocumentClass.DIGITAL_PDF_INVOICE_LIKE,
                             pages=[ExtractedPage(page_number=0, table_rows=main, words=[], alt_tables=alt)])


def test_bank_box_first_goods_second():
    picked = _pick_goods_tables(_doc(BANK, [GOODS]), DocumentKind.RAKHUNOK)
    assert picked == [GOODS]
    assert len(_assemble_by_header(picked, DocumentKind.RAKHUNOK)) == 2


def test_first_table_is_goods_unchanged():
    picked = _pick_goods_tables(_doc(GOODS, [BANK]), DocumentKind.RAKHUNOK)
    assert picked == [GOODS]


def test_no_header_anywhere_keeps_first():
    picked = _pick_goods_tables(_doc(BANK, [BANK]), DocumentKind.RAKHUNOK)
    assert picked == [BANK]


def test_header_split_over_two_rows():
    """«Ціна без» / «ПДВ» в двух физических строках шапки: цена и сумма не должны терять роль."""
    rows = [
        ["", "", "", "", "", "Ціна без", "Сума без"],
        ["№", "Артикул", "Товари (роботи, послуги)", "Кіл-сть", "Од.", "ПДВ", "ПДВ"],
        ["1", "01873", "Тестовий товар А", "12", "шт", "194,17", "2 330,04"],
        ["2", "01900", "Тестовий товар Б", "30", "шт", "155,00", "4 650,00"],
    ]
    lines = _assemble_by_header([rows], DocumentKind.RAKHUNOK)
    assert [(l.quantity, l.price, l.amount) for l in lines] == [(12.0, 194.17, 2330.04), (30.0, 155.0, 4650.0)]


def test_unit_is_extracted():
    lines = _assemble_by_header([GOODS], DocumentKind.RAKHUNOK)
    assert [l.unit for l in lines] == ["шт", "шт"]


def test_unit_in_headerless_column_after_quantity():
    rows = [
        ["№", "Товар", "Кількість", "", "Ціна", "Сума"],
        ["1", "Тестовий товар А", "8", "шт", "48,50", "388,00"],
        ["2", "Тестовий товар Б", "8", "шт", "48,50", "388,00"],
    ]
    lines = _assemble_by_header([rows], DocumentKind.RAKHUNOK)
    assert [(l.quantity, l.unit, l.amount) for l in lines] == [(8.0, "шт", 388.0), (8.0, "шт", 388.0)]
