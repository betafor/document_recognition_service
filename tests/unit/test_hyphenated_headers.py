"""Заголовки с переносом по слогу («Кіл-\\nть») и «б/ПДВ», «зПДВ» (синтетическая таблица)."""
from app.models import ColumnRole
from app.patterns.column_patterns import ROLE_KEYWORDS
from app.semantics import ColumnMeaningAssigner, vat_mode_of_header


def test_quantity_header_split_by_hyphen():
    header = ["№\nнакл", "Товар", "Од.", "Кіл-\nть", "Ціна\nб/ПДВ", "Сума без\nПДВ"]
    rows = [["1", "Бреф 50г Сила Актив Лаванда", "Шт", "30", "57,800", "1 734,00"]]
    roles = ColumnMeaningAssigner().assign(header, rows, ROLE_KEYWORDS)
    assert roles[3] == ColumnRole.QUANTITY
    assert roles[4] == ColumnRole.PRICE


def test_vat_mode_of_short_headers():
    assert vat_mode_of_header("Ціна\nб/ПДВ") is False
    assert vat_mode_of_header("Ціна\nзПДВ\n(довідк.)") is True
