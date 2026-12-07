"""TenantSettingsRepository + DOCUMENT_TYPE_CONFIGS."""
from __future__ import annotations

from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models import DocumentKind, DocumentTypeConfig, TenantSettingsORM

DOCUMENT_TYPE_CONFIGS: dict[DocumentKind, DocumentTypeConfig] = {
    DocumentKind.NAKLADNA: DocumentTypeConfig(
        kind=DocumentKind.NAKLADNA,
        expected_table_classes=["table_product", "table_totals"],
        table_header_may_repeat_on_new_page=False,
        price_and_amount_required=True,
        quantity_signal_words={"кіл-сть", "кіл-ть", "кількість"},
        fixed_column_layout=None,  # свободная форма — разный набор/порядок у разных генераторов
    ),
    DocumentKind.TTN: DocumentTypeConfig(
        kind=DocumentKind.TTN,
        expected_table_classes=["table_product"],
        table_header_may_repeat_on_new_page=True,
        price_and_amount_required=False,
        quantity_signal_words={"кількість", "місць"},
        # Додаток 7 — законодательно фиксированная форма. ТРЕТЬЯ версия
        # этой раскладки: первые две (по тексту документа без координат)
        # были неверны. Проверено НАПРЯМУЮ по x0-координатам цифр легенды
        # относительно границ ячеек заголовка (не через интерпретацию
        # текста, а через реальную геометрию символов):
        #   - "№ з/п" ПОЛУЧАЕТ номер 1 (вопреки более раннему предположению)
        #   - "Температурний режим" НЕ ИМЕЕТ номера вообще — легенда
        #     пропускает эту колонку (видимо, необязательная/добавочная
        #     колонка сверх официально пронумерованных 11)
        #   - остальные колонки сдвинуты соответственно
        fixed_column_layout={
            1: "line_number",             # № з/п — таки пронумерован
            2: "cargo_name",
            3: "animal_identification",
            4: "animal_type",
            # temperature_regime: БЕЗ номера в легенде — колонка существует
            # физически (5-я по порядку слева направо), но не входит в
            # официальную нумерацию 1-11. Идентифицируется по позиции
            # между колонкой 4 и колонкой 5, а не по номеру.
            5: "unit_of_measure",
            6: "quantity_places",
            7: "price_excl_vat",
            8: "total_amount_incl_vat",
            9: "packaging_type",
            10: "accompanying_documents",
            11: "mass_brutto",
        },
    ),
}

DEFAULT_CONFIG = DocumentTypeConfig(
    kind=DocumentKind.UNKNOWN,
    expected_table_classes=["table_product"],
    table_header_may_repeat_on_new_page=True,
    price_and_amount_required=False,
    quantity_signal_words={"кіл-сть", "кіл-ть", "кількість"},
    fixed_column_layout=None,
)


async def get_tenant_settings(database_id: str) -> TenantSettingsORM:
    raise NotImplementedError  # TODO: Этап "tenants" — кэш с TTL


def resolve_table_patterns(kind: DocumentKind) -> dict:
    """
    Единственное место, где "слепота" TableClassifier/DocumentKindClassifier
    заканчивается — кто-то должен связать DocumentKind с нужными
    паттернами. Возвращает то, что нужно передать в
    TableClassifier.find_header_row()/find_footer_boundary().
    """
    from app.patterns.table_patterns import (
        DEFAULT_FOOTER_KEYWORDS,
        DEFAULT_HEADER_KEYWORDS,
        FOOTER_KEYWORDS_BY_KIND,
        HEADER_KEYWORDS_BY_KIND,
        MIN_HEADER_SCORE,
        TABLE_START_MARKER_BY_KIND,
    )

    return {
        # Вид документа неизвестен (UNKNOWN) -> универсальный набор; у видов
        # со своим маркером начала таблицы (ТТН) общий скоринг не нужен.
        "header_keywords": HEADER_KEYWORDS_BY_KIND.get(
            kind, None if kind in TABLE_START_MARKER_BY_KIND else DEFAULT_HEADER_KEYWORDS
        ),
        "footer_keywords": FOOTER_KEYWORDS_BY_KIND.get(kind, DEFAULT_FOOTER_KEYWORDS),
        "table_start_marker": TABLE_START_MARKER_BY_KIND.get(kind),
        "min_score": MIN_HEADER_SCORE,
    }


def resolve_column_patterns() -> dict:
    """Аналогично resolve_table_patterns, но для ColumnMeaningAssigner.
    Пока один общий набор для всех видов документа — разделение по
    видам добавим, если реальные данные покажут в этом необходимость
    (см. дисциплину: не городить заранее)."""
    from app.patterns.column_patterns import MIN_ROLE_SCORE, ROLE_KEYWORDS

    return {"role_keywords": ROLE_KEYWORDS, "min_score": MIN_ROLE_SCORE}


def resolve_header_patterns(kind: DocumentKind):
    """Связывает вид документа с шаблонами шапки (см. app/patterns/header_patterns.py)."""
    from app.header import HeaderPatterns
    from app.patterns import header_patterns as hp

    return HeaderPatterns(
        number_and_date=hp.NUMBER_AND_DATE,
        months=hp.MONTHS,
        identifiers=hp.IDENTIFIER_PATTERNS,
        seller_markers=hp.SELLER_MARKERS_BY_KIND.get(kind, hp.DEFAULT_SELLER_MARKERS),
        basis_markers=hp.BASIS_LINE_MARKERS,
        buyer_markers=hp.BUYER_MARKERS_BY_KIND.get(kind, hp.DEFAULT_BUYER_MARKERS),
        party_line_markers=hp.PARTY_LINE_MARKERS_BY_KIND.get(kind, ()),
        unlabeled_code=hp.UNLABELED_CODE,
        name_terminator=hp.NAME_TERMINATOR,
    )
