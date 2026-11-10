"""ТТН (Додаток 7): раскладка колонок по номерам легенды, 4 страницы.
Контроль по напечатанному итогу документа: "Усього: 90 67 744,61 0,5425"."""
from pathlib import Path

import pdfplumber

from app.geometry import extract_table_and_header_words
from app.models import ColumnRole, DocumentKind
from app.patterns.column_patterns import LAYOUT_NAME_TO_ROLE
from app.semantics import assemble_fixed_layout_document, is_legend_row, roles_from_legend
from app.tenants import DOCUMENT_TYPE_CONFIGS

FIXTURES = Path(__file__).parent.parent / "fixtures" / "sample_documents"
LAYOUT = DOCUMENT_TYPE_CONFIGS[DocumentKind.TTN].fixed_column_layout


def _lines():
    with pdfplumber.open(FIXTURES / "ttn_284.pdf") as pdf:
        pages = [extract_table_and_header_words(p, i)[0] for i, p in enumerate(pdf.pages)]
    return assemble_fixed_layout_document(pages, LAYOUT, LAYOUT_NAME_TO_ROLE)


def test_ttn_284_all_pages_match_printed_totals():
    lines = _lines()
    assert [l.line_number for l in lines] == list(range(1, 43))
    assert abs(sum(l.amount for l in lines) - 67744.61) < 0.01  # "Усього"
    assert sum(l.quantity for l in lines) == 90                 # места


def test_ttn_284_no_legend_or_header_rows_leak_into_lines():
    """РЕГРЕССИЯ: легенда "1 2 3..." повторяется на стр.3 и не должна
    становиться позицией с названием "2"."""
    names = [l.raw_name for l in _lines()]
    assert "2" not in names
    assert not any(n.startswith("Найменування") for n in names)
    assert names[0] == "Басматі 5х80"


def test_legend_row_detection_and_unnumbered_column():
    legend = ["1", "2", "3", "4", "", "5", "6", "7", "8", "9", "10", "11"]
    assert is_legend_row(legend, 11)
    roles = roles_from_legend(legend, LAYOUT, LAYOUT_NAME_TO_ROLE)
    assert roles[1] == ColumnRole.NOMENCLATURE
    assert 4 not in roles                      # колонка без номера в легенде
    assert roles[6] == ColumnRole.QUANTITY     # физ. колонка 6 = номер 6
    data = ["1", "Басматі 5х80", "", "", "", "шт", "2", "71,28", "3 421,44", "ящ", "док", "0,016"]
    assert not is_legend_row(data, 11)
