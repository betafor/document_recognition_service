from app.models import ColumnRole
from app.patterns.column_patterns import ROLE_KEYWORDS
from app.semantics import ColumnMeaningAssigner


def test_text_columns_do_not_displace_header_named_goods_column():
    """«Серія» и «Виробник» с текстом не должны стать наименованием, если есть колонка «Товари»."""
    header = ["№", "Серія", "Товари (роботи, послуги)", "Од.", "Кількість", "Ціна без ПДВ", "Сума без ПДВ"]
    rows = [["1", "60111/00 92", "Катетер внутрішньовенний розмір 24G", "шт", "600", "6,95", "4 170,00"]]
    roles = ColumnMeaningAssigner().assign(header, rows, ROLE_KEYWORDS)
    assert roles[2] == ColumnRole.NOMENCLATURE
    assert roles[1] != ColumnRole.NOMENCLATURE


def test_data_guess_still_works_without_named_column():
    header = ["№", "Опис", "Кількість"]
    rows = [["1", "Катетер внутрішньовенний", "5"]]
    roles = ColumnMeaningAssigner().assign(header, rows, ROLE_KEYWORDS)
    assert roles[1] == ColumnRole.NOMENCLATURE
