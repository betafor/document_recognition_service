"""«Код товару» не становится наименованием, «Кільк (од.)» - количеством (синтетическая таблица)."""
from app.models import ColumnRole
from app.patterns.column_patterns import ROLE_KEYWORDS
from app.semantics import ColumnMeaningAssigner


def test_goods_code_is_not_name_and_short_quantity_header_is_quantity():
    header = ["№\nп/п", "Штрих-код\nтовару", "Код\nтовару", "Найменування товару", "Од.\nвим", "Кільк\n(од.)",
              "Ціна без\nПДВ", "Сума без\nПДВ"]
    rows = [["1", "8006530178297", "80878721", "GALA Авт СМЗ порошк. 405г", "шт", "24", "40,33", "967,92"]]
    roles = ColumnMeaningAssigner().assign(header, rows, ROLE_KEYWORDS)
    assert roles[2] == ColumnRole.ARTICLE_CODE
    assert roles[3] == ColumnRole.NOMENCLATURE
    assert roles[5] == ColumnRole.QUANTITY
