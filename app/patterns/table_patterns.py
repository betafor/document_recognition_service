"""
Наборы данных для TableClassifier — по видам документа (замечание:
раньше HEADER_KEYWORDS/FOOTER_KEYWORDS были ОДНИ на всех, без учёта
вида документа — это и привело к ложным срабатываниям на ТТН, где
универсальные "код"/"найменування" совпали с юридическим примечанием).

Для видов с fixed_column_layout (см. DocumentTypeConfig, например ТТН)
generic-паттерны здесь не нужны вообще — используется свой специфичный
маркер (table_start_marker), а не общий keyword-скоринг.
"""
from app.models import DocumentKind

# Для документов БЕЗ fixed_column_layout (свободная коммерческая форма) —
# универсальный keyword-скоринг заголовка/футера, но набор слов всё
# равно можно переопределить на уровне вида документа при необходимости.
DEFAULT_HEADER_KEYWORDS = {
    "кіл-сть", "кіл-ть", "кількість", "од.", "ціна", "сума", "товар", "найменування",
    "штрихкод", "код",
    "кол-во", "количество", "цена", "сумма", "наименование",      # ru (счёт на оплату, расходная)
    "ilość", "ilosc", "cena", "nazwa", "wartość", "wartosc",      # pl
}
DEFAULT_FOOTER_KEYWORDS = {"всього", "усього", "разом", "итого", "всего", "razem", "w tym"}
# "пдв"/"vat" сюда НЕ включаем — см. регрессионный тест
# test_nakladna_2482_footer_not_triggered_by_pdv_in_wrapped_header

HEADER_KEYWORDS_BY_KIND: dict[DocumentKind, set[str]] = {
    DocumentKind.NAKLADNA: DEFAULT_HEADER_KEYWORDS,
    DocumentKind.ACT: DEFAULT_HEADER_KEYWORDS,
    DocumentKind.RAKHUNOK: DEFAULT_HEADER_KEYWORDS,
}
FOOTER_KEYWORDS_BY_KIND: dict[DocumentKind, set[str]] = {
    DocumentKind.NAKLADNA: DEFAULT_FOOTER_KEYWORDS,
    DocumentKind.ACT: DEFAULT_FOOTER_KEYWORDS,
    DocumentKind.RAKHUNOK: DEFAULT_FOOTER_KEYWORDS,
}

# Для видов С fixed_column_layout — свой специфичный маркер НАЧАЛА
# таблицы (оба слова на одной строке), а не generic keyword-скоринг.
# См. находку: одного "відомості" мало — совпадает с "Відомості про
# транспортний засіб" (другая секция того же документа).
TABLE_START_MARKER_BY_KIND: dict[DocumentKind, tuple[str, ...]] = {
    DocumentKind.TTN: ("відомості", "вантаж"),
}

MIN_HEADER_SCORE = 2
