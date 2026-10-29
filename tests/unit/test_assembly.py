"""Сборка ParsedLine на реальных документах. Проверяем не просто "строк N",
а контрольные суммы самого документа: сумма собранных amount == напечатанный
итог, а quantity * price == amount в каждой строке."""
from pathlib import Path

import pdfplumber

from app.geometry import extract_table_and_header_words
from app.models import ColumnRole, DocumentKind
from app.semantics import (
    ColumnMeaningAssigner,
    TableClassifier,
    assemble_parsed_lines,
    clean_table_rows,
)
from app.tenants import resolve_column_patterns, resolve_table_patterns

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_documents"


def _parse(filename: str, kind: DocumentKind, page_idx: int = 0):
    with pdfplumber.open(FIXTURES / filename) as pdf:
        rows, _ = extract_table_and_header_words(pdf.pages[page_idx], page_idx)
    tp = resolve_table_patterns(kind)
    header_idx = TableClassifier().find_header_row_in_cells(
        rows, tp["header_keywords"], tp["min_score"]
    )
    assert header_idx is not None, "шапка таблицы не найдена"
    cleaned = clean_table_rows(rows)
    cp = resolve_column_patterns()
    roles = ColumnMeaningAssigner().assign(
        cleaned[header_idx], cleaned[header_idx + 1:], cp["role_keywords"], cp["min_score"]
    )
    return cleaned[header_idx], roles, assemble_parsed_lines(rows, header_idx, roles)


def _assert_rows_consistent(lines):
    for ln in lines:
        assert abs(ln.quantity * ln.price - ln.amount) < 0.01, ln


def test_nakladna_2482_lines_match_document_total():
    _, _, lines = _parse("nakladna_2482.pdf", DocumentKind.NAKLADNA)
    assert len(lines) == 7
    _assert_rows_consistent(lines)
    assert abs(sum(l.amount for l in lines) - 130760.00) < 0.01  # "Всього: 130 760,00"

    first = lines[0]
    assert first.line_number == 1
    assert first.raw_name == 'Простирадло в рулоні "Лайт" (0.6х100 м), бірюзовий'
    assert (first.quantity, first.price, first.amount) == (130.0, 124.5, 16185.0)
    assert lines[-1].raw_name == "Шапочка спанбонд, біла (100 штук)"


def test_nakladna_2482_names_and_codes_stay_strings():
    """РЕГРЕССИЯ: название с цифрами становилось 6100.0, код единицы
    становился 2009.0, штрихкоды/артикулы теряли нули."""
    _, _, lines = _parse("nakladna_2482.pdf", DocumentKind.NAKLADNA)
    for ln in lines:
        assert isinstance(ln.raw_name, str)
        assert "Простирадло" in ln.raw_name or "Шапочка" in ln.raw_name
    assert lines[0].unit_code == "2009"
    assert lines[-1].unit_code == "2110"


def test_unit_code_column_not_confused_with_unit():
    """РЕГРЕССИЯ: 'Код одиниці' содержит и 'код', и 'одиниц'; при ничьей
    побеждал первый ключ в словаре и колонка становилась UNIT."""
    header, roles, _ = _parse("nakladna_2482.pdf", DocumentKind.NAKLADNA)
    assert roles[header.index("Код одиниці")] == ColumnRole.UNIT_CODE
    assert roles[header.index("Од.")] == ColumnRole.UNIT
    assert roles[header.index("Артикул")] == ColumnRole.ARTICLE_CODE


def test_akt_77_single_service_line():
    _, _, lines = _parse("akt_77.pdf", DocumentKind.ACT)
    assert len(lines) == 1
    assert (lines[0].quantity, lines[0].price, lines[0].amount) == (1.0, 27575.0, 27575.0)
    assert lines[0].unit_code == "799"


def test_nf_727_page0_lines_match_partial_total():
    """Страница 0 несёт позиции 1-14 (сумма 10 847,00); позиции 15-18
    (10 250,00) на странице 1 — вместе 21 097,00, как в итоге документа."""
    _, _, lines = _parse("nf_727.pdf", DocumentKind.NAKLADNA)
    assert len(lines) == 14
    _assert_rows_consistent(lines)
    assert abs(sum(l.amount for l in lines) - 10847.00) < 0.01
    assert lines[0].raw_name.startswith("Халат СТЕРИЛЬНИЙ")
    assert lines[0].vat_rate == "Без ПДВ"


def test_nf_727_full_document_merges_pages_without_duplicate():
    """
    РЕГРЕССИЯ: строка 14 физически (невидимо) продублирована на границе
    страниц 0/1 — без дедупликации сумма всех строк была бы на 1310,00
    больше напечатанного итога 21 097,00, и позиций было бы 19, а не 18.
    """
    from app.semantics import merge_pages_and_assemble

    with pdfplumber.open(FIXTURES / "nf_727.pdf") as pdf:
        rows0, _ = extract_table_and_header_words(pdf.pages[0], 0)
        rows1, _ = extract_table_and_header_words(pdf.pages[1], 1)

    tp = resolve_table_patterns(DocumentKind.NAKLADNA)
    header_idx = TableClassifier().find_header_row_in_cells(rows0, tp["header_keywords"], tp["min_score"])
    cleaned0 = clean_table_rows(rows0)
    cp = resolve_column_patterns()
    roles = ColumnMeaningAssigner().assign(
        cleaned0[header_idx], cleaned0[header_idx + 1:], cp["role_keywords"], cp["min_score"]
    )

    lines = merge_pages_and_assemble([rows0, rows1], header_idx, roles)

    assert len(lines) == 18, f"ожидали 18 позиций, получили {len(lines)}"
    _assert_rows_consistent(lines)
    assert abs(sum(l.amount for l in lines) - 21097.00) < 0.01

    line14 = [l for l in lines if l.line_number == 14]
    assert len(line14) == 1, "строка 14 должна остаться ОДНА после дедупликации"
    assert "21G" in line14[0].raw_name or "LOCK(10мл.)" in line14[0].raw_name
