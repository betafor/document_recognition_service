"""
Регрессионный набор для TableClassifier/DocumentKindClassifier.
Обновлено под "слепые" сигнатуры — паттерны теперь передаются явно,
а не хранятся внутри классов.
"""
import asyncio
from pathlib import Path

from app.controllers.pdf_digital import PdfDigitalController
from app.geometry import cluster_words_into_lines, extract_table_text
from app.semantics import DocumentKindClassifier, TableClassifier
from app.models import DocumentKind
from app.patterns.document_kind_patterns import KIND_MARKERS, MIN_MATCHES
from app.tenants import DOCUMENT_TYPE_CONFIGS, resolve_table_patterns

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_documents"


async def _load_lines(filename: str, page_idx: int = 0):
    controller = PdfDigitalController()
    with open(FIXTURES / filename, "rb") as f:
        raw_doc = await controller.process(f.read())
    return raw_doc, cluster_words_into_lines(raw_doc.pages[page_idx])


def _classify_kind(raw_doc) -> DocumentKind:
    all_words = [w for page in raw_doc.pages for w in page]
    return DocumentKindClassifier().classify(all_words, KIND_MARKERS, MIN_MATCHES)


def test_nakladna_2482_kind_classified_correctly():
    raw_doc, _ = asyncio.run(_load_lines("nakladna_2482.pdf"))
    assert _classify_kind(raw_doc) == DocumentKind.NAKLADNA


def test_nakladna_2482_footer_not_triggered_by_pdv_in_wrapped_header():
    _, lines = asyncio.run(_load_lines("nakladna_2482.pdf"))
    tc = TableClassifier()
    patterns = resolve_table_patterns(DocumentKind.NAKLADNA)

    header_idx = tc.find_header_row(
        lines,
        header_keywords=patterns["header_keywords"],
        min_score=patterns["min_score"],
    )
    footer_idx = tc.find_footer_boundary(lines, header_idx, patterns["footer_keywords"])

    assert header_idx is not None
    assert footer_idx - header_idx > 5, (
        f"footer_idx={footer_idx} слишком близко к header_idx={header_idx} — "
        f"похоже на регрессию бага с ложным футером по слову 'ПДВ'"
    )


def test_ttn_284_kind_classified_correctly():
    raw_doc, _ = asyncio.run(_load_lines("ttn_284.pdf"))
    assert _classify_kind(raw_doc) == DocumentKind.TTN


def test_ttn_284_has_fixed_column_layout():
    config = DOCUMENT_TYPE_CONFIGS[DocumentKind.TTN]
    assert config.fixed_column_layout is not None
    assert len(config.fixed_column_layout) == 11
    assert config.fixed_column_layout[1] == "line_number"
    assert config.fixed_column_layout[11] == "mass_brutto"


def test_ttn_284_page0_has_no_table():
    _, lines_page0 = asyncio.run(_load_lines("ttn_284.pdf", page_idx=0))
    tc = TableClassifier()
    patterns = resolve_table_patterns(DocumentKind.TTN)

    header_idx = tc.find_header_row(
        lines_page0,
        table_start_marker=patterns["table_start_marker"],
    )
    assert header_idx is None, (
        f"На странице 0 ТТН таблицы нет, но найден header_idx={header_idx} — "
        f"похоже на регрессию ложного срабатывания на юридическом примечании"
    )


def test_ttn_284_page1_finds_real_table_start():
    _, lines_page1 = asyncio.run(_load_lines("ttn_284.pdf", page_idx=1))
    tc = TableClassifier()
    patterns = resolve_table_patterns(DocumentKind.TTN)

    header_idx = tc.find_header_row(
        lines_page1,
        table_start_marker=patterns["table_start_marker"],
    )
    assert header_idx == 0
    text = " ".join(w.text for w in lines_page1[header_idx])
    assert "ВАНТАЖ" in text


def test_akt_77_kind_classified_correctly():
    raw_doc, _ = asyncio.run(_load_lines("akt_77.pdf"))
    assert _classify_kind(raw_doc) == DocumentKind.ACT


def test_extract_table_text_does_not_merge_words_without_spaces():
    """
    РЕГРЕССИЯ: table.extract() БЕЗ x_tolerance склеивает слова внутри
    ячейки без пробелов ("Простирадловрулоні" вместо "Простирадло в
    рулоні") — тот же баг, что был найден в САМОМ начале проекта для
    extract_words(), но заново воспроизведённый отдельно для
    table.extract(), у которого свои настройки текста.
    """
    import pdfplumber

    with pdfplumber.open(FIXTURES / "nakladna_2482.pdf") as pdf:
        table = pdf.pages[0].find_tables()[0]
        raw = extract_table_text(table)

    first_item_name = raw[1][2]  # колонка "Товар", первая позиция
    assert " " in first_item_name, (
        f"Слова в ячейке склеены без пробелов: {first_item_name!r} — "
        f"похоже на регрессию бага с x_tolerance в table.extract()"
    )
    assert first_item_name == 'Простирадло в рулоні "Лайт" (0.6х100 м), бірюзовий'


def test_blind_classifier_returns_unknown_without_patterns():
    """НОВЫЙ тест на саму "слепоту": без переданных паттернов
    классификатор не должен ничего находить сам по себе."""
    _, lines = asyncio.run(_load_lines("nakladna_2482.pdf"))
    tc = TableClassifier()
    assert tc.find_header_row(lines) is None


def test_nakladna_2482_column_meaning_finds_nomenclature():
    """Блок C: колонка 'Товар' (индекс 2) должна определяться как
    NOMENCLATURE — это именно та колонка, которую отдаём в vector_search."""
    import pdfplumber
    from app.models import ColumnRole
    from app.semantics import ColumnMeaningAssigner, clean_table_rows
    from app.tenants import resolve_column_patterns

    with pdfplumber.open(FIXTURES / "nakladna_2482.pdf") as pdf:
        table = pdf.pages[0].find_tables()[0]
        raw = extract_table_text(table)

    cleaned = clean_table_rows(raw)
    header_row, data_rows = cleaned[0], cleaned[1:]

    patterns = resolve_column_patterns()
    assigner = ColumnMeaningAssigner()
    roles = assigner.assign(header_row, data_rows, patterns["role_keywords"], patterns["min_score"])

    assert assigner.find_nomenclature_column(roles) == 2
    assert roles[2] == ColumnRole.NOMENCLATURE


def test_nakladna_2482_discount_column_not_misclassified_as_nomenclature():
    """
    РЕГРЕССИЯ: колонка "Знижка" содержит только прочерки "-" — раньше
    ошибочно определялась как NOMENCLATURE, потому что прочерк formально
    тоже "текст". Прочерк короче 4 символов и не должен считаться
    "настоящим текстом" для этой эвристики.
    """
    import pdfplumber
    from app.models import ColumnRole
    from app.semantics import ColumnMeaningAssigner, clean_table_rows
    from app.tenants import resolve_column_patterns

    with pdfplumber.open(FIXTURES / "nakladna_2482.pdf") as pdf:
        table = pdf.pages[0].find_tables()[0]
        raw = extract_table_text(table)

    cleaned = clean_table_rows(raw)
    header_row, data_rows = cleaned[0], cleaned[1:]

    patterns = resolve_column_patterns()
    roles = ColumnMeaningAssigner().assign(
        header_row, data_rows, patterns["role_keywords"], patterns["min_score"]
    )

    discount_col_idx = header_row.index("Знижка")
    assert roles[discount_col_idx] != ColumnRole.NOMENCLATURE
