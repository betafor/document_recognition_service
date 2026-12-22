"""Этап 3: классификаторы и сборка строк. Все классы "слепые": не хранят
ни ключевых слов, ни языковых наборов, ни специфики видов документа —
данные приходят параметром из app/patterns/*.py."""
from __future__ import annotations

import re

from app.models import ColumnRole, DocumentKind, ParsedLine, Word
from app.patterns.column_patterns import HANDWRITTEN_QUANTITY_MARKERS, VAT_EXCLUDED_MARKERS, VAT_INCLUDED_MARKERS
from app.utils.float_utils import FloatUtils


class DocumentKindClassifier:
    """Слепой: сравнивает переданный текст с переданными наборами слов."""

    def classify(
        self,
        leftover_words: list[Word],
        kind_markers: dict[DocumentKind, set[str]],
        min_matches: int,
        page_count: int = 1,
        table_count: int = 1,
    ) -> DocumentKind:
        text_lower = " ".join(w.text.lower() for w in leftover_words)
        best_kind, best_score = DocumentKind.UNKNOWN, 0
        for kind, markers in kind_markers.items():
            score = sum(1 for m in markers if m in text_lower)
            if score > best_score:
                best_kind, best_score = kind, score
        # TODO: page_count/table_count как усиливающий сигнал (ТТН даёт
        # несколько find_tables() на странице) — ждём больше образцов.
        return best_kind if best_score >= min_matches else DocumentKind.UNKNOWN


class TableClassifier:
    """Слепой: только алгоритм скоринга/поиска маркера."""

    def find_header_row(
        self,
        lines: list[list[Word]],
        header_keywords: set[str] | None = None,
        table_start_marker: tuple[str, ...] | None = None,
        min_score: int = 2,
    ) -> int | None:
        """По строкам из слов (текст ВНЕ таблицы или страница без таблицы).
        table_start_marker — все слова маркера на одной строке (ТТН);
        header_keywords — keyword-скоринг. Ничего не задано -> None."""
        if table_start_marker is not None:
            for idx, line in enumerate(lines):
                text = " ".join(w.text.lower() for w in line)
                if all(marker in text for marker in table_start_marker):
                    return idx
            return None

        if not header_keywords:
            return None

        best_idx, best_score = None, 0
        for idx, line in enumerate(lines):
            text = " ".join(w.text.lower() for w in line)
            score = sum(1 for kw in header_keywords if kw in text)
            if score > best_score:
                best_idx, best_score = idx, score
        return best_idx if best_score >= min_score else None

    def find_header_row_in_cells(
        self,
        rows: list[list[str | None]],
        header_keywords: set[str] | None,
        min_score: int = 2,
        max_rows_to_scan: int = 5,
    ) -> int | None:
        """То же, но по строкам таблицы, уже разложенным на ячейки."""
        if not header_keywords:
            return None
        best_idx, best_score = None, 0
        for idx, row in enumerate(rows[:max_rows_to_scan]):
            text = " ".join(str(cell).lower() for cell in row if cell)
            score = sum(1 for kw in header_keywords if kw in text)
            if score > best_score:
                best_idx, best_score = idx, score
        return best_idx if best_score >= min_score else None

    def find_footer_boundary(
        self,
        lines: list[list[Word]],
        header_idx: int,
        footer_keywords: set[str],
    ) -> int:
        for idx in range(header_idx + 1, len(lines)):
            text = " ".join(w.text.lower() for w in lines[idx])
            if any(kw in text for kw in footer_keywords):
                return idx
        return len(lines)


class OrphanRowDetector:
    """Нужен только для МЕЖСТРАНИЧНОГО случая: перенос ячейки внутри
    страницы pdfplumber уже схлопывает сам."""

    def merge_orphans(self, lines: list[ParsedLine]) -> list[ParsedLine]:
        raise NotImplementedError  # TODO: следующий этап


def clean_table_cell(raw_cell: str | None) -> str | None:
    """Ячейка -> одна строка (переносы склеены). ВСЕГДА строка или None:
    числа отсюда НЕ выходят, потому что коды и штрихкоды ('00226',
    '2018042100226') обязаны остаться строками; число берётся отдельно,
    только в числовых колонках (parse_numeric_cell)."""
    if raw_cell is None:
        return None
    joined = " ".join(raw_cell.split()).strip()
    return joined or None


def clean_table_rows(raw_rows: list[list[str | None]]) -> list[list[str | None]]:
    return [[clean_table_cell(cell) for cell in row] for row in raw_rows]


def parse_quantity_cell(value: str | None) -> float | None:
    """Количество; если в ячейке есть рукописная правка («360 від руки: 280»), берётся число после метки."""
    if value:
        low = value.lower()
        for marker in HANDWRITTEN_QUANTITY_MARKERS:
            pos = low.find(marker)
            if pos >= 0:
                tail = value[pos + len(marker):].lstrip(" :\t")
                number = parse_numeric_cell(tail)
                if number is not None:
                    return number
    return parse_numeric_cell(value)


def parse_numeric_cell(value: str | None) -> float | None:
    if value is None:
        return None
    parsed = FloatUtils.parse_float_str(value)
    if parsed is None:
        return None
    try:
        return float(parsed)
    except ValueError:
        return None


class ColumnMeaningAssigner:
    """Слепой: роль колонки по тексту заголовка (побеждает самое ДЛИННОЕ
    совпавшее ключевое слово, а не первое в словаре), а если заголовок
    ничего не дал — по данным: заметное количество настоящего текста
    (длиннее 3 символов и не число) похоже на номенклатуру. Остальные
    роли без заголовка не различить — остаются UNKNOWN, это честнее,
    чем угадывать."""

    def assign(
        self,
        header_row: list[str | None],
        data_rows: list[list[str | None]],
        role_keywords: dict[ColumnRole, set[str]],
        min_score: int = 1,
    ) -> dict[int, ColumnRole]:
        roles: dict[int, ColumnRole] = {}
        guessed_by_data: set[int] = set()

        for col_idx in range(len(header_row)):
            header_text = " ".join(str(header_row[col_idx] or "").lower().split())   # переносы строк в заголовке -> пробел
            header_text = re.sub(r"(?<=\w)-\s+(?=\w)", "-", header_text)            # «Кіл-\nть» -> «кіл-ть» (перенос по слогу)

            best_role, best_score = ColumnRole.UNKNOWN, 0
            for role, keywords in role_keywords.items():
                score = max((len(kw) for kw in keywords if kw in header_text), default=0)
                if score > best_score:
                    best_role, best_score = role, score

            if best_score < min_score:
                values = [r[col_idx] for r in data_rows if col_idx < len(r) and r[col_idx]]
                numeric_count = sum(1 for v in values if FloatUtils.is_float(v))
                meaningful_text = [v for v in values if len(v) > 3 and not FloatUtils.is_float(v)]
                if meaningful_text and len(meaningful_text) >= numeric_count:
                    best_role = ColumnRole.NOMENCLATURE
                    guessed_by_data.add(col_idx)

            roles[col_idx] = best_role

        # Наименование по данным - запасной путь только для таблицы, где заголовок «Товари/Найменування» не нашёлся.
        # Если колонка названия определена по заголовку, текстовые «Серія», «Термін», «Виробник» не должны её вытеснить.
        if any(role == ColumnRole.NOMENCLATURE and idx not in guessed_by_data for idx, role in roles.items()):
            for idx in guessed_by_data:
                roles[idx] = ColumnRole.UNKNOWN

        # Несколько колонок с «товар» в заголовке («Код товару», «Найменування товару», «Номер товару»):
        # наименование - та, где в ячейках буквы; колонки из одних цифр и знаков (коды, штрихкоды) - не наименование.
        named = [idx for idx, role in roles.items() if role == ColumnRole.NOMENCLATURE and idx not in guessed_by_data]
        if len(named) > 1:
            def letter_share(idx: int) -> float:
                values = [str(r[idx]) for r in data_rows if idx < len(r) and r[idx]]
                if not values:
                    return 0.0
                return sum(1 for v in values if len(re.findall(r"[^\W\d_]", v)) >= 3) / len(values)

            best = max(named, key=lambda idx: (letter_share(idx), -idx))
            for idx in named:
                if idx != best:
                    roles[idx] = ColumnRole.UNKNOWN

        return roles

    def find_nomenclature_column(self, roles: dict[int, ColumnRole]) -> int | None:
        for col_idx, role in roles.items():
            if role == ColumnRole.NOMENCLATURE:
                return col_idx
        return None


def vat_mode_of_header(header_text: str | None) -> bool | None:
    """Колонка цены/суммы напечатана с налогом (True), без налога (False) или не сказано (None)."""
    text = " ".join(str(header_text or "").lower().split())
    if any(m in text for m in VAT_EXCLUDED_MARKERS):
        return False
    if any(m in text for m in VAT_INCLUDED_MARKERS):
        return True
    return None


def resolve_price_columns(
    roles: dict[int, ColumnRole], header: list[str | None],
) -> tuple[dict[int, ColumnRole], bool | None]:
    """Если в таблице есть и «Ціна з ПДВ», и «Ціна без ПДВ» (то же для суммы), берём ОДНУ пару:
    цена — первая слева, сумма — первая с тем же режимом налога (иначе количество × цена не сойдётся
    с суммой). Остальные такие колонки получают UNKNOWN. Возвращает новые роли и режим цены
    (True — цена с налогом, False — без, None — заголовок не сказал)."""
    def mode(i: int) -> bool | None:
        return vat_mode_of_header(header[i] if i < len(header) else None)

    price_cols = [i for i, r in sorted(roles.items()) if r == ColumnRole.PRICE]
    amount_cols = [i for i, r in sorted(roles.items()) if r == ColumnRole.AMOUNT]
    if not price_cols:
        return roles, None
    price_idx = price_cols[0]
    price_mode = mode(price_idx)

    keep = {price_idx}
    if amount_cols:
        same = [i for i in amount_cols if price_mode is not None and mode(i) == price_mode]
        keep.add(same[0] if same else amount_cols[0])

    resolved = {i: (ColumnRole.UNKNOWN if r in (ColumnRole.PRICE, ColumnRole.AMOUNT) and i not in keep else r)
                for i, r in roles.items()}
    return resolved, price_mode


def assemble_parsed_lines(
    rows: list[list[str | None]],
    header_idx: int,
    roles: dict[int, ColumnRole],
) -> list[ParsedLine]:
    """Строки данных (после шапки) + роли колонок -> ParsedLine.
    Число разбирается ТОЛЬКО в числовых ролях; строка без названия
    (пустая, итоговая) пропускается. Слепая: не знает вида документа."""
    first_col: dict[ColumnRole, int] = {}
    for col_idx, role in roles.items():
        first_col.setdefault(role, col_idx)

    if ColumnRole.NOMENCLATURE not in first_col:
        return []

    def pick(cells: list[str | None], role: ColumnRole) -> str | None:
        idx = first_col.get(role)
        return cells[idx] if idx is not None and idx < len(cells) else None

    lines: list[ParsedLine] = []
    for raw_row in rows[header_idx + 1:]:
        cells = [clean_table_cell(c) for c in raw_row]
        name = pick(cells, ColumnRole.NOMENCLATURE)
        if not name:
            continue
        number = parse_numeric_cell(pick(cells, ColumnRole.LINE_NUMBER))
        lines.append(ParsedLine(
            line_number=int(number) if number is not None else len(lines) + 1,
            raw_name=name,
            article=pick(cells, ColumnRole.ARTICLE_CODE),
            unit_code=pick(cells, ColumnRole.UNIT_CODE),
            unit=pick(cells, ColumnRole.UNIT),
            vat_rate=pick(cells, ColumnRole.VAT_RATE),
            quantity=parse_quantity_cell(pick(cells, ColumnRole.QUANTITY)),
            price=parse_numeric_cell(pick(cells, ColumnRole.PRICE)),
            amount=parse_numeric_cell(pick(cells, ColumnRole.AMOUNT)),
        ))
    return lines


def merge_pages_and_assemble(
    pages_rows: list[list[list[str | None]]],
    header_idx_on_first_page: int,
    roles: dict[int, ColumnRole],
) -> list[ParsedLine]:
    """
    Продолжение таблицы на следующих страницах: шапка ищется только на
    ПЕРВОЙ странице, остальные страницы дают только данные (см. НФ-727 —
    заголовок на стр.1 не повторяется вообще). Склеиваем сырые строки
    всех страниц в одну последовательность и один раз прогоняем через
    assemble_parsed_lines с уже готовыми ролями.
    """
    combined = pages_rows[0][header_idx_on_first_page:]
    for page_rows in pages_rows[1:]:
        combined += page_rows
    lines = assemble_parsed_lines(combined, 0, roles)
    return dedupe_duplicate_lines(lines)


def dedupe_duplicate_lines(lines: list[ParsedLine]) -> list[ParsedLine]:
    """
    НФ-727 показал ОБА сценария сразу на одной границе страниц:
      1. Невидимый (в потоке PDF есть, на рендере нет) полный дубль
         последней строки предыдущей страницы — те же line_number/
         quantity/price/amount. Оставляем одну копию с более длинным
         raw_name, числа не суммируем.
      2. Настоящая "сирота" из исходного ТЗ: хвост названия без номера
         и без чисел (все None) — дописываем текст в raw_name ПРЕДЫДУЩЕЙ
         строки, саму строку-сироту не сохраняем как отдельную позицию.
    """
    result: list[ParsedLine] = []
    for line in lines:
        is_orphan_fragment = (
            line.quantity is None and line.price is None and line.amount is None
        )
        if result and is_orphan_fragment:
            prev = result[-1]
            result[-1] = ParsedLine(
                line_number=prev.line_number,
                raw_name=f"{prev.raw_name} {line.raw_name}",
                article=prev.article,
                unit_code=prev.unit_code,
                unit=prev.unit,
                vat_rate=prev.vat_rate,
                quantity=prev.quantity,
                price=prev.price,
                amount=prev.amount,
            )
            continue
        if result and result[-1].line_number == line.line_number:
            if len(line.raw_name) > len(result[-1].raw_name):
                result[-1] = line
            continue
        result.append(line)
    return result


# ---------------------------------------------------------------------------
# Форма с фиксированной раскладкой колонок (ТТН, Додаток 7).
# Колонки НЕ имеют имён, они имеют номера — строка-легенда "1 2 3 ... 11"
# под шапкой. Роли берутся по номеру из легенды, а не по тексту шапки.
# Физическая колонка без номера в легенде (например, "Температурний
# режим") получает UNKNOWN. Слепая: раскладка и роли приходят параметрами.
# ---------------------------------------------------------------------------

def _legend_numbers(cells: list[str | None]) -> dict[int, int]:
    """{физический индекс колонки: номер из легенды}; None, если строка не легенда."""
    numbers: dict[int, int] = {}
    for idx, cell in enumerate(cells):
        text = (cell or "").strip()
        if not text:
            continue
        if not text.isdigit():
            return {}
        numbers[idx] = int(text)
    return numbers


def is_legend_row(cells: list[str | None], min_columns: int) -> bool:
    """Легенда: все непустые ячейки — целые, строго возрастающие, не меньше
    min_columns штук. От строки данных отличается тем, что в данных
    есть текст (название, единица) или числа не идут подряд."""
    numbers = _legend_numbers(cells)
    values = [numbers[i] for i in sorted(numbers)]
    return (
        len(values) >= min_columns
        and values == sorted(set(values))
        and values[0] == 1
    )


def roles_from_legend(
    legend_cells: list[str | None],
    layout: dict[int, str],
    layout_name_to_role: dict[str, ColumnRole],
) -> dict[int, ColumnRole]:
    roles: dict[int, ColumnRole] = {}
    for idx, number in _legend_numbers(legend_cells).items():
        name = layout.get(number)
        roles[idx] = layout_name_to_role.get(name, ColumnRole.UNKNOWN) if name else ColumnRole.UNKNOWN
    return roles


def assemble_fixed_layout_document(
    pages_rows: list[list[list[str | None]]],
    layout: dict[int, str],
    layout_name_to_role: dict[str, ColumnRole],
) -> list[ParsedLine]:
    """
    Таблица начинается на первой странице, где нашлась легенда; всё, что
    было до неё (например, таблица транспортного средства на стр.0),
    игнорируется. С этой страницы берутся ВСЕ строки следующих страниц:
    повторные легенды и пустые строки отбрасываются, шапка не нужна.
    """
    min_columns = max(2, len(layout) - 1)
    roles: dict[int, ColumnRole] | None = None
    data_rows: list[list[str | None]] = []

    for page_rows in pages_rows:
        for row in page_rows:
            if is_legend_row(row, min_columns):
                if roles is None:
                    roles = roles_from_legend(row, layout, layout_name_to_role)
                continue
            if roles is not None:
                data_rows.append(row)

    if roles is None:
        return []

    # Шапка и легенда уже отброшены: данные начинаются с индекса 0,
    # поэтому header_idx = -1 (assemble берёт rows[header_idx + 1:]).
    lines = assemble_parsed_lines(data_rows, -1, roles)
    return dedupe_duplicate_lines(lines)
