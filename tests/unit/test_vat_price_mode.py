"""Цена и сумма «з ПДВ» / «без ПДВ»: сервис выбирает согласованную пару колонок и сообщает режим налога.
Синтетика без реальных данных."""
from app.models import DocumentClass, DocumentKind, ExtractedDocument, ExtractedPage, ExtractedTable
from app.pipeline import _assemble_by_header, parse_extracted
from app.semantics import vat_mode_of_header


def _lines(rows):
    return _assemble_by_header([rows], DocumentKind.NAKLADNA)


def test_mode_of_header():
    assert vat_mode_of_header("Ціна без ПДВ") is False
    assert vat_mode_of_header("Ціна\nз ПДВ") is True
    assert vat_mode_of_header("Цена с НДС") is True
    assert vat_mode_of_header("Цена без НДС, грн") is False
    assert vat_mode_of_header("Cena brutto") is True
    assert vat_mode_of_header("Ціна") is None
    assert vat_mode_of_header(None) is None


def test_both_columns_take_first_price_and_matching_amount():
    rows = [["№", "Товар", "Кількість", "Ціна без ПДВ", "Ціна з ПДВ", "Сума з ПДВ", "Сума без ПДВ"],
            ["1", "Тестовий товар", "10", "100,00", "120,00", "1 200,00", "1 000,00"]]
    lines = _lines(rows)
    assert [(l.price, l.amount, l.price_includes_vat) for l in lines] == [(100.0, 1000.0, False)]


def test_only_vat_included_columns():
    rows = [["№", "Товар", "Кількість", "Ціна з ПДВ", "Сума з ПДВ"],
            ["1", "Тестовий товар", "10", "120,00", "1 200,00"]]
    lines = _lines(rows)
    assert [(l.price, l.amount, l.price_includes_vat) for l in lines] == [(120.0, 1200.0, True)]


def test_vat_included_first_then_excluded_keeps_pair_consistent():
    rows = [["№", "Товар", "Кількість", "Ціна з ПДВ", "Ціна без ПДВ", "Сума без ПДВ", "Сума з ПДВ"],
            ["1", "Тестовий товар", "10", "120,00", "100,00", "1 000,00", "1 200,00"]]
    lines = _lines(rows)
    assert [(l.price, l.amount, l.price_includes_vat) for l in lines] == [(120.0, 1200.0, True)]


def test_plain_header_gives_unknown_mode():
    rows = [["№", "Товар", "Кількість", "Ціна", "Сума"],
            ["1", "Тестовий товар", "10", "100,00", "1 000,00"]]
    lines = _lines(rows)
    assert [(l.price, l.amount, l.price_includes_vat) for l in lines] == [(100.0, 1000.0, None)]


def test_vat_amount_column_is_not_row_amount():
    rows = [["№", "Товар", "Кількість", "Ціна без ПДВ", "Сума ПДВ", "Сума з ПДВ"],
            ["1", "Тестовий товар", "10", "100,00", "200,00", "1 200,00"]]
    lines = _lines(rows)
    assert [(l.price, l.amount) for l in lines] == [(100.0, 1200.0)]


def test_parse_result_and_contract_carry_mode():
    rows = [["№", "Товар", "Кількість", "Ціна з ПДВ", "Сума з ПДВ"],
            ["1", "Тестовий товар", "10", "120,00", "1 200,00"]]
    doc = ExtractedDocument.build(DocumentClass.DIGITAL_PDF_INVOICE_LIKE,
                                  [ExtractedPage(page_number=1, tables=[ExtractedTable(rows=rows)])])
    assert parse_extracted(doc).prices_include_vat is True
