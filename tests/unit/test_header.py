"""Шапка: номер, дата, продавец, идентификаторы — на 4 реальных документах
и на синтетических строках (слепой экстрактор, шаблоны передаются параметром)."""
from pathlib import Path

import pytest

from app.controllers.pdf_digital import PdfDigitalController
from app.header import HeaderExtractor
from app.models import DocumentKind
from app.pipeline import parse_extracted
from app.tenants import resolve_header_patterns

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_documents"


def _header(name: str):
    return parse_extracted(PdfDigitalController().extract((FIXTURES / f"{name}.pdf").read_bytes())).header


def _ids(header) -> set[tuple[str, str]]:
    return {(i.type, i.value) for i in header.recognized_identifiers}


def test_nakladna_2482_header():
    h = _header("nakladna_2482")
    assert (h.doc_number, h.doc_date) == ("2482", "2026-08-31")
    assert h.raw_seller_name == 'Товариство з обмеженою відповідальністю "САНГИГ"'
    assert _ids(h) == {
        ("IBAN", "UA643510050000026003634534700"), ("EDRPOU", "40941033"), ("IPN", "409410320378"),
    }


def test_akt_77_header_two_parties_on_one_line_have_distinct_context():
    h = _header("akt_77")
    assert (h.doc_number, h.doc_date) == ("77", "2026-08-31")
    assert h.raw_seller_name == "ФІЗИЧНА ОСОБА ПІДПРИЄМЕЦЬ ПАЛАНІЧ НАТАЛІЯ ІВАНІВНА"
    assert _ids(h) == {
        ("EDRPOU", "2321509985"), ("EDRPOU", "38435147"), ("IPN", "2321509985"),
        ("IBAN", "UA363220010000026000320017091"),
    }
    contexts = [i.context for i in h.recognized_identifiers if i.type == "EDRPOU"]
    assert len(set(contexts)) == 2          # раньше обе строки были одинаковыми


def test_nf_727_header():
    h = _header("nf_727")
    assert (h.doc_number, h.doc_date) == ("727", "2026-09-18")
    assert h.raw_seller_name == "ФОП Воронюк Наталя Олександрівна"
    assert _ids(h) == {
        ("DRFO", "2980103141"), ("IBAN", "UA183052990000026008020121191"), ("EDRPOU", "41303679"),
    }


def test_ttn_284_header_codes_without_labels_and_quoted_day():
    h = _header("ttn_284")
    assert (h.doc_number, h.doc_date) == ("284", "2026-09-17")      # № 284 "17" вересня 2026
    assert h.raw_seller_name == 'Дочірнє підприємство "Бест Альтернатива"'
    assert _ids(h) == {("EDRPOU", "45490149"), ("EDRPOU", "24583590"), ("EDRPOU", "40720198")}


def _extract(lines, kind=DocumentKind.UNKNOWN):
    return HeaderExtractor().extract(lines, resolve_header_patterns(kind))


def test_empty_fields_are_not_taken_for_values():
    """"№ - від -", "Постачальник : -", "ІПН - ," — пустые поля формы."""
    h = _extract(["Договір: № - від -", "Постачальник : -", "ІПН - ,", "IBAN у банку"])
    assert (h.doc_number, h.doc_date, h.raw_seller_name) == (None, None, None)
    assert h.recognized_identifiers == []


@pytest.mark.parametrize("line, number, iso", [
    ("Накладная № 15 от 3 сентября 2026 г.", "15", "2026-09-03"),      # ru
    ("Рахунок-фактура № СФ-0042 від 01.10.2026", "СФ-0042", "2026-10-01"),
    ("Акт № 7 від 31.02.2026", None, None),                              # несуществующая дата
])
def test_number_and_date_variants(line, number, iso):
    h = _extract([line])
    assert (h.doc_number, h.doc_date) == (number, iso)


def test_same_identifier_reported_once():
    h = _extract(["ЄДРПОУ 40941033", "код за ЄДРПОУ 40941033, ІПН 409410320378"])
    assert [(i.type, i.value) for i in h.recognized_identifiers].count(("EDRPOU", "40941033")) == 1
