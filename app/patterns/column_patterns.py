"""Наборы ключевых слов для присвоения смысла колонке (ColumnRole) —
отдельно от алгоритма (ColumnMeaningAssigner в semantics.py).

Побеждает САМОЕ ДЛИННОЕ совпавшее ключевое слово, а не первое в словаре:
"Код одиниці" содержит и "код" (артикул), и "одиниц" (единица) — верный
ответ UNIT_CODE даёт только более конкретная фраза "код одиниці"."""
from app.models import ColumnRole

ROLE_KEYWORDS: dict[ColumnRole, set[str]] = {
    ColumnRole.LINE_NUMBER: {"№", "no", "nr"},
    ColumnRole.NOMENCLATURE: {
        "товар", "найменування", "номенклатура", "послуга", "послуги",
        "услуга", "товари",
    },
    ColumnRole.QUANTITY: {"кіл-сть", "кількість", "количество"},
    ColumnRole.UNIT: {"од.", "одиниц", "ед."},
    ColumnRole.UNIT_CODE: {"код одиниці", "код одиницы", "код од"},
    ColumnRole.PRICE: {"ціна", "цена"},
    ColumnRole.AMOUNT: {"сума", "сумма"},
    ColumnRole.VAT_RATE: {"пдв", "ндс", "ставка"},
    ColumnRole.ARTICLE_CODE: {"артикул", "код"},
    ColumnRole.BARCODE: {"штрихкод", "штрих-код"},
}

MIN_ROLE_SCORE = 1  # хотя бы одно совпадение (score = длина лучшего совпадения)


# Имена колонок fixed_column_layout (см. tenants.py) -> ColumnRole.
# Только то, что нужно для сборки строк; остальные колонки формы ТТН
# (идентификация животного, пакування, документи, маса) остаются UNKNOWN.
# ВНИМАНИЕ: в ТТН "Кількість місць" — это МІСЦЯ (ящики/пакети), а не штуки,
# поэтому quantity * price != amount (цена без ПДВ за ШТУКУ, сумма З ПДВ).
# TODO (matching): количество штук нужно брать из "Вид пакування" ("ящ 20 шт.").
LAYOUT_NAME_TO_ROLE: dict[str, ColumnRole] = {
    "line_number": ColumnRole.LINE_NUMBER,
    "cargo_name": ColumnRole.NOMENCLATURE,
    "unit_of_measure": ColumnRole.UNIT,
    "quantity_places": ColumnRole.QUANTITY,
    "price_excl_vat": ColumnRole.PRICE,
    "total_amount_incl_vat": ColumnRole.AMOUNT,
}
