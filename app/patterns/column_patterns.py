"""Наборы ключевых слов для присвоения смысла колонке (ColumnRole) —
отдельно от алгоритма (ColumnMeaningAssigner в semantics.py).

Побеждает САМОЕ ДЛИННОЕ совпавшее ключевое слово, а не первое в словаре:
"Код одиниці" содержит и "код" (артикул), и "одиниц" (единица) — верный
ответ UNIT_CODE даёт только более конкретная фраза "код одиниці"."""
from app.models import ColumnRole

ROLE_KEYWORDS: dict[ColumnRole, set[str]] = {
    ColumnRole.LINE_NUMBER: {"№", "no", "nr", "lp"},
    ColumnRole.NOMENCLATURE: {
        "товар", "найменування", "номенклатура", "послуга", "послуги",
        "услуга", "товари", "наименование",
        "nazwa", "towar", "usługi", "uslugi",                 # pl
    },
    ColumnRole.QUANTITY: {"кіл-сть", "кіл-ть", "кількість", "количество", "кол-во", "ilość", "ilosc"},
    ColumnRole.UNIT: {"од.", "одиниц", "ед."},
    ColumnRole.UNIT_CODE: {"код одиниці", "код одиницы", "код од"},
    ColumnRole.PRICE: {"ціна", "цена", "cena"},
    # pl: «Wartość VAT» — сумма налога, а не сумма строки; роли у неё нет, но она длиннее
    # «vat» и «wartość», поэтому побеждает и не попадает ни в сумму, ни в ставку.
    ColumnRole.AMOUNT: {"сума", "сумма", "wartość brutto", "wartosc brutto", "wartość netto", "wartosc netto"},
    ColumnRole.VAT_RATE: {"пдв", "ндс", "ставка", "vat", "stawka"},
    ColumnRole.ARTICLE_CODE: {"артикул", "код", "art."},
    ColumnRole.BARCODE: {"штрихкод", "штрих-код"},
    # Колонки, которые НЕ являются итоговой суммой строки, хотя содержат «сумма»: побеждают
    # по длине совпадения. «Сумма без скидки» (печатная форма со скидкой, 1С УНФ) стоит ПЕРЕД
    # скидкой и итоговой «Сумма»; без этой записи сумма строки читалась бы до скидки.
    # «Сума ПДВ» — сумма налога, а не сумма строки: без этой записи побеждало бы «сума».
    ColumnRole.UNKNOWN: {"wartość vat", "wartosc vat",
                         "сумма без скидки", "сума без знижки", "сума без знижок",
                         "сума пдв", "сумма ндс", "сума податку", "сумма налога"},
}

# Как напечатана цена/сумма в заголовке колонки: с налогом или без. Проверяется ТОЛЬКО на
# колонках цены и суммы; «без» важнее «з», потому что «без ПДВ» содержит «ПДВ» в обоих случаях.
VAT_EXCLUDED_MARKERS: set[str] = {"без пдв", "без ндс", "без податку", "bez vat", "netto", "excl"}
VAT_INCLUDED_MARKERS: set[str] = {"з пдв", "із пдв", "с ндс", "з урахуванням пдв", "с учетом ндс", "с учётом ндс",
                                  "у т.ч. пдв", "в т.ч. ндс", "brutto", "incl"}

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
