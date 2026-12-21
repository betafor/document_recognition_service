"""Номер и дата накладной не берутся из ссылки на договор или заказ (синтетические строки)."""
from app.header import HeaderExtractor
from app.models import DocumentKind
from app.tenants import resolve_header_patterns


def _extract(lines):
    return HeaderExtractor().extract(lines, resolve_header_patterns(DocumentKind.NAKLADNA))


def test_title_split_in_two_lines_beats_contract_reference():
    h = _extract([
        "Замовлення ЗаявкаПокупателей №Т\\ДМ-000022091 від 18.12.26",
        "Видаткова накладна № ДМ-0002070",
        "від 18 грудня 2026 р.",
        "Згідно договору №1995 від 11 лютого 2013 р.",
    ])
    assert (h.doc_number, h.doc_date) == ("ДМ-0002070", "2026-12-18")


def test_title_in_one_line_still_wins():
    h = _extract(["Видаткова накладна № 10910 від 03 грудня 2026 р.", "Договір поставки: № 105/АТ від 21.10.2020"])
    assert (h.doc_number, h.doc_date) == ("10910", "2026-12-03")


def test_contract_only_gives_nothing():
    h = _extract(["Згідно договору №1995 від 11 лютого 2013 р."])
    assert (h.doc_number, h.doc_date) == (None, None)
