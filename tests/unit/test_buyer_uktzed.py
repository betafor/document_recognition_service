"""Покупатель в шапке, ІПН через перенос строки, колонка «Код товару згідно з УКТ ЗЕД» (синтетика, без файлов)."""
from app.header import HeaderExtractor
from app.models import ColumnRole, DocumentKind
from app.patterns.column_patterns import ROLE_KEYWORDS
from app.semantics import ColumnMeaningAssigner
from app.tenants import resolve_header_patterns


def _header(lines, kind=DocumentKind.NAKLADNA):
    return HeaderExtractor().extract(lines, resolve_header_patterns(kind))


def test_buyer_after_pokupets():
    h = _header(['Постачальник ТОВ "Ромашка", ІПН 123456789012', 'Покупець ТОВ "ЧІЛА"'])
    assert h.raw_buyer_name == 'ТОВ "ЧІЛА"'


def test_buyer_after_oderzhuvach_without_codes():
    h = _header(['Постачальник ТОВ "Ла Мед"', 'Одержувач ТОВ "ЧІЛА"', "Платник той самий"])
    assert h.raw_buyer_name == 'ТОВ "ЧІЛА"'


def test_buyer_missing_is_none():
    assert _header(['Постачальник ТОВ "Ромашка"']).raw_buyer_name is None


def test_ipn_label_and_number_on_different_lines():
    h = _header(['Постачальник ТОВ "Санорма", ІПН', '453006204625, ЄДРПОУ 45300624'])
    ids = {(i.type, i.value) for i in h.recognized_identifiers}
    assert ("IPN", "453006204625") in ids and ("EDRPOU", "45300624") in ids


def test_ipn_in_one_line_not_duplicated():
    h = _header(['Постачальник ТОВ "Х", ІПН 123456789012, ЄДРПОУ 12345678'])
    assert [i.value for i in h.recognized_identifiers if i.type == "IPN"] == ["123456789012"]


def test_uktzed_column_is_not_name_even_with_line_breaks():
    header = ["№", "Артикул", "Код товару\nзгідно з УКТ\nЗЕД", "Товар", "Од.", "Кількість", "Ціна без\nПДВ", "Сума без\nПДВ"]
    rows = [["1", "504776", "3005 90 50 00", "Бинт медичний", "шт", "20", "35,36", "707,20"]]
    roles = ColumnMeaningAssigner().assign(header, rows, ROLE_KEYWORDS)
    assert roles[2] == ColumnRole.UNKNOWN
    assert roles[3] == ColumnRole.NOMENCLATURE


def test_number_and_date_skip_basis_and_contract_lines():
    lines = ['Постачальник ТОВ "Ла Мед"', "Підстава Рахунок-фактура № ЛМ000021924 від 27.11.2026",
             "Умова продажу договір поставки № КВ-756 від 10.08.2021",
             "Видаткова накладна № ЛМ000020398", "від 30 листопада 2026 р."]
    h = _header(lines)
    assert (h.doc_number, h.doc_date) == ("ЛМ000020398", "2026-11-30")


def test_handwritten_quantity_correction_is_taken():
    from app.semantics import parse_quantity_cell
    assert parse_quantity_cell("360 від руки: 280") == 280
    assert parse_quantity_cell("360 від руки: 280,5") == 280.5
    assert parse_quantity_cell("360") == 360
    assert parse_quantity_cell(None) is None
