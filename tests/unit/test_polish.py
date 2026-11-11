"""Польские документы (faktura / paragon): вид, колонки, номер и дата в шапке.
Образцы — реальные фактуры; здесь только синтетика того же вида, без реальных данных."""
import pytest

from app.header import HeaderExtractor
from app.models import DocumentKind, Word
from app.patterns.document_kind_patterns import KIND_MARKERS, MIN_MATCHES
from app.pipeline import _assemble_by_header
from app.semantics import DocumentKindClassifier
from app.tenants import resolve_header_patterns


def _kind(text: str) -> DocumentKind:
    words = [Word(text=t, x0=i, top=0, x1=i + 1, bottom=1, page_number=0) for i, t in enumerate(text.split())]
    return DocumentKindClassifier().classify(words, KIND_MARKERS, MIN_MATCHES)


@pytest.mark.parametrize("text, expected", [
    ("Faktura numer XX24-1 Data wystawienia: Gdansk, 2024-10-31 Data sprzedaży: 2024-10-31", DocumentKind.NAKLADNA),
    ("Paragon numer YY24-2 Data wystawienia: Gdansk, 2024-10-31 Data sprzedaży: 2024-10-31", DocumentKind.NAKLADNA),
    ("Faktura proforma numer 5 Sprzedawca Nabywca", DocumentKind.RAKHUNOK),
])
def test_polish_kind(text, expected):
    assert _kind(text) == expected


def test_polish_number_and_date_on_separate_lines():
    lines = ["Faktura numer PLP24-21578", "Data wystawienia: Bydgoszcz, 2024-10-31", "Data sprzedaży: 2024-10-31"]
    header = HeaderExtractor().extract(lines, resolve_header_patterns(DocumentKind.NAKLADNA))
    assert (header.doc_number, header.doc_date) == ("PLP24-21578", "2024-10-31")


def test_polish_table_roles_quantity_with_unit_and_vat_amount_not_taken_for_line_amount():
    rows = [
        ["LP", "Nazwa towaru / usługi", "Art.№", "Ilość", "Cena brutto", "VAT %", "Wartość VAT", "Wartość\nbrutto"],
        ["1", "Alodes N - 1L", "00467", "1 szt", "25,06", "8%", "1,86", "25,06"],
        ["3", "Czepek z włókniny - 100 szt", "00279", "4 opak", "8,46", "8%", "2,50", "33,84"],
        [None, "W tym", None, None, None, "8%", "4,36", "58,90"],       # итоги по ставкам — не позиции
        [None, "Razem", None, None, None, None, "4,36", "58,90"],
    ]
    lines = _assemble_by_header([rows], DocumentKind.NAKLADNA)
    assert [(l.line_number, l.raw_name, l.quantity, l.price, l.amount, l.vat_rate) for l in lines] == [
        (1, "Alodes N - 1L", 1.0, 25.06, 25.06, "8%"),
        (3, "Czepek z włókniny - 100 szt", 4.0, 8.46, 33.84, "8%"),
    ]


def test_polish_nip_is_its_own_identifier_type_not_ipn():
    """NIP (10 цифр) не должен выдавать себя за украинский ІПН: по типу 1С опознаёт контрагента."""
    lines = ["Faktura numer A-1", "Sprzedawca Nabywca", "NIP 9671471895 NIP SE8605230254301"]
    ids = HeaderExtractor().extract(lines, resolve_header_patterns(DocumentKind.NAKLADNA)).recognized_identifiers
    assert [(i.type, i.value) for i in ids] == [("NIP", "9671471895")]
