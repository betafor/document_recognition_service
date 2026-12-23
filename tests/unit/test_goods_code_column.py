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


def test_among_several_goods_columns_the_one_with_letters_is_the_name():
    """Заголовок кода не из списка известных: «Номер товару» содержит «товар», но ячейки - только цифры."""
    header = ["№", "Номер товару", "Найменування товару", "Кільк (од.)", "Ціна без ПДВ", "Сума без ПДВ"]
    rows = [["1", "80878721", "GALA Авт СМЗ порошк. 405г", "24", "40,33", "967,92"],
            ["2", "83928209", "LENOR Кондиц. для білизни", "12", "89,56", "1 074,72"]]
    roles = ColumnMeaningAssigner().assign(header, rows, ROLE_KEYWORDS)
    assert roles[2] == ColumnRole.NOMENCLATURE
    assert roles[1] != ColumnRole.NOMENCLATURE


def test_barcode_column_stays_barcode_and_article_is_the_goods_code():
    """«Штрих-код товару» содержит «код товару», но это штрихкод, а не артикул."""
    header = ["№", "Штрих-код\nтовару", "Код\nтовару", "Найменування товару", "Кільк\n(од.)", "Ціна без\nПДВ"]
    rows = [["1", "8006530178297", "80878721", "GALA Авт СМЗ порошк. 405г", "24", "40,33"]]
    roles = ColumnMeaningAssigner().assign(header, rows, ROLE_KEYWORDS)
    assert roles[1] == ColumnRole.BARCODE
    assert roles[2] == ColumnRole.ARTICLE_CODE
