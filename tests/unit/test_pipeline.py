"""Пайплайн целиком (файл -> контейнер -> вид -> строки) на 4 реальных
документах, с контрольными суммами из самих документов."""
from pathlib import Path

import pytest

from app.controllers.pdf_digital import PdfDigitalController
from app.models import DocumentKind
from app.pipeline import parse_extracted

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_documents"


def _parse(name: str):
    doc = PdfDigitalController().extract((FIXTURES / f"{name}.pdf").read_bytes())
    return parse_extracted(doc)


@pytest.mark.parametrize("name, kind, count, total", [
    ("nakladna_2482", DocumentKind.NAKLADNA, 7, 130760.00),
    ("akt_77", DocumentKind.ACT, 1, 27575.00),
    ("nf_727", DocumentKind.NAKLADNA, 18, 21097.00),
    ("ttn_284", DocumentKind.TTN, 42, 67744.61),
])
def test_pipeline_kind_lines_and_control_total(name, kind, count, total):
    result = _parse(name)
    assert result.kind == kind
    assert len(result.lines) == count
    assert abs(sum(l.amount for l in result.lines) - total) < 0.01


def test_container_counts_pages_and_tables():
    r = _parse("nf_727")
    assert (r.page_count, r.table_count) == (2, 2)
    assert _parse("ttn_284").page_count == 4


def test_document_without_goods_table_gives_no_lines():
    """Страница-титул ТТН без товарной таблицы: строк нет, ошибки нет
    (воркер превратит пустой результат в понятный ERROR)."""
    from app.models import DocumentClass, ExtractedDocument, ExtractedPage
    doc = ExtractedDocument(
        source_document_class=DocumentClass.DIGITAL_PDF_INVOICE_LIKE,
        pages=[ExtractedPage(page_number=0)],
    )
    assert parse_extracted(doc).lines == []
