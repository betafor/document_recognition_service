"""Оркестрация разбора: ExtractedDocument -> вид документа + строки.
Не знает ни формата файла, ни БД: на входе контейнер, на выходе ParsedLine.
Вся "слепая" логика — в app/semantics.py, данные — в app/patterns/*."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.header import HeaderExtractor
from app.ocr_repair import repair_lines, snap_header_cell
from app.models import ColumnRole, DocumentClass, DocumentHeader, DocumentKind, ExtractedDocument, ParsedLine, Word
from app.patterns.column_patterns import LAYOUT_NAME_TO_ROLE
from app.patterns.document_kind_patterns import KIND_MARKERS, MIN_MATCHES
from app.semantics import (
    ColumnMeaningAssigner,
    DocumentKindClassifier,
    TableClassifier,
    assemble_fixed_layout_document,
    clean_table_rows,
    merge_pages_and_assemble,
    resolve_price_columns,
)
from app.tenants import (
    DEFAULT_CONFIG,
    DOCUMENT_TYPE_CONFIGS,
    resolve_column_patterns,
    resolve_header_patterns,
    resolve_table_patterns,
)
from app.totals import DocumentTotals, extract_totals, infer_prices_include_vat


@dataclass
class ParseResult:
    kind: DocumentKind
    lines: list[ParsedLine]
    header: DocumentHeader
    page_count: int
    table_count: int
    prices_include_vat: bool | None = None   # по заголовку колонки цены, иначе по итогам; None — не сказано
    totals: DocumentTotals = field(default_factory=DocumentTotals)   # итоги из текста вне таблицы


def classify_kind(doc: ExtractedDocument) -> DocumentKind:
    """Шаг 5: вид по "куче" слов вне таблиц (+ число страниц и таблиц)."""
    heap = [w for page in doc.pages for w in page.words]
    if not heap:       # формат без координат (Excel/Word): только строки текста
        heap = [Word(text=line, x0=0, top=0, x1=0, bottom=0, page_number=p.page_number)
                for p in doc.pages for line in p.text_lines]
    table_count = sum(1 for p in doc.pages if any(t.rows for t in p.tables))
    return DocumentKindClassifier().classify(
        heap, KIND_MARKERS, MIN_MATCHES, page_count=len(doc.pages), table_count=table_count
    )


def parse_extracted(doc: ExtractedDocument) -> ParseResult:
    kind = classify_kind(doc)
    config = DOCUMENT_TYPE_CONFIGS.get(kind, DEFAULT_CONFIG)
    pages_rows = [_first_table(p) for p in doc.pages]
    table_count = sum(1 for rows in pages_rows if rows)

    if config.fixed_column_layout:
        lines = assemble_fixed_layout_document(
            pages_rows, config.fixed_column_layout, LAYOUT_NAME_TO_ROLE
        )
    else:
        from_ocr = doc.source.file_class == DocumentClass.SCANNED_IMAGE
        lines = _assemble_by_header(_pick_goods_tables(doc, kind), kind, from_ocr=from_ocr)
        if from_ocr:
            repair_lines(lines)

    header = HeaderExtractor().extract(_text_lines(doc), resolve_header_patterns(kind))
    modes = [ln.price_includes_vat for ln in lines if ln.price_includes_vat is not None]
    totals = extract_totals(_text_lines(doc))
    mode = modes[0] if modes else infer_prices_include_vat([ln.amount for ln in lines if ln.amount is not None], totals)
    return ParseResult(kind=kind, lines=lines, header=header, page_count=len(doc.pages), table_count=table_count,
                       prices_include_vat=mode, totals=totals)


def _pick_goods_tables(doc: ExtractedDocument, kind: DocumentKind) -> list[list[list[str | None]]]:
    """Для каждой страницы — первая таблица, в которой находится шапка товарной таблицы.
    Если первая таблица страницы подходит (так у всех накладных и актов), ничего не меняется;
    иначе перебираем остальные (счёт на оплату: сначала таблица банковских реквизитов).
    Не нашлась нигде — остаётся первая, как раньше."""
    tp = resolve_table_patterns(kind)
    classifier = TableClassifier()
    picked = []
    for page in doc.pages:
        chosen = _first_table(page)
        for table in page.tables:
            rows = table.rows
            if rows and classifier.find_header_row_in_cells(rows, tp["header_keywords"], tp["min_score"]) is not None:
                chosen = rows
                break
        picked.append(chosen)
    return picked


def _first_table(page) -> list[list[str | None]]:
    return page.tables[0].rows if page.tables else []


def _text_lines(doc: ExtractedDocument) -> list[str]:
    """Весь текст вне таблиц, строками, страница за страницей (реквизиты ищем
    по ВСЕМУ документу, в том числе после таблицы)."""
    return [line for page in doc.pages for line in page.text_lines]


_SIDE_MAX_COLUMNS = 3     # «боковая» страница — узкая: одна-две колонки (чаще всего «Сума»)
_SIDE_MIN_NUMERIC = 0.8   # доля строк, где в боковой колонке есть цифры


def _has_digit(cell: str | None) -> bool:
    return bool(cell) and any(ch.isdigit() for ch in cell)


def _is_side_continuation(prev: list[list[str | None]], rows: list[list[str | None]]) -> bool:
    """Широкая таблица, которая не влезла в страницу: правая колонка (чаще «Сума»)
    напечатана на следующей странице отдельной узкой таблицей с тем же числом строк
    (пачка поставщиков: документы 08-10). Признаки: узкая, строк столько же, сколько
    у предыдущей, а предыдущая заметно шире и в боковой колонке числа."""
    if len(rows) < 2 or len(rows) != len(prev):
        return False
    if max((len(r) for r in rows), default=0) > _SIDE_MAX_COLUMNS:
        return False
    if max((len(r) for r in prev), default=0) <= _SIDE_MAX_COLUMNS:
        return False
    body = rows[1:]
    numeric = sum(1 for r in body if any(_has_digit(c) for c in r))
    return numeric / len(body) >= _SIDE_MIN_NUMERIC


def _attach_side_pages(pages_rows: list[list[list[str | None]]]) -> list[list[list[str | None]]]:
    """Склеивает такие боковые страницы с предыдущей построчно (колонки справа)."""
    out: list[list[list[str | None]]] = []
    for rows in pages_rows:
        if out and _is_side_continuation(out[-1], rows):
            out[-1] = [list(prev) + list(side) for prev, side in zip(out[-1], rows)]
        else:
            out.append(rows)
    return out


def _cut_at_footer(rows: list[list[str | None]], footer_keywords: set[str], start: int = 0) -> list[list[str | None]]:
    """Таблица заканчивается на первой строке итогов («Razem», «W tym 8%», «Разом»):
    ячейка строки НАЧИНАЕТСЯ с слова итога. Целиком совпадение по началу ячейки, а не по
    подстроке, чтобы слово в середине названия товара или в «переносном» заголовке
    колонки итогов не вызывало."""
    for i in range(start, len(rows)):
        for cell in rows[i]:
            text = " ".join((cell or "").lower().split())
            if text and any(text == kw or text.startswith(kw + " ") or text.startswith(kw + ":") for kw in footer_keywords):
                return rows[:i]
    return rows


def _merge_split_header(cleaned: list[list[str | None]], header_idx: int, max_above: int = 2) -> list[str | None]:
    """Шапка из двух физических строк: «Ціна без» над «ПДВ», «Сума без» над «ПДВ».
    Выбранная строка шапки добирает текст из строк НАД ней, пока они без цифр
    (цифра в ячейке = уже данные) и не пустые целиком. Колонки склеиваются по номеру."""
    header = list(cleaned[header_idx])
    for j in range(header_idx - 1, max(header_idx - 1 - max_above, -1), -1):
        above = cleaned[j]
        cells = [c for c in above if c]
        if not cells or any(_has_digit(c) for c in cells):
            break
        header = [" ".join(x for x in (a, b) if x) or None
                  for a, b in zip(above + [None] * (len(header) - len(above)), header)]
    return header


def _infer_headerless_unit(roles: dict[int, ColumnRole], header: list[str | None],
                           data_rows: list[list[str | None]]) -> dict[int, ColumnRole]:
    """Единица измерения часто стоит в колонке БЕЗ заголовка сразу за количеством
    («Кількість | <пусто>» -> «10 | шт»). Если такая колонка по данным — короткий нечисловой
    текст в большинстве строк, это единица. Роль уже названной колонки не трогаем."""
    if ColumnRole.UNIT in roles.values():
        return roles
    q = next((i for i, r in sorted(roles.items()) if r == ColumnRole.QUANTITY), None)
    c = None if q is None else q + 1
    if c is None or (header[c] if c < len(header) else None) or roles.get(c, ColumnRole.UNKNOWN) != ColumnRole.UNKNOWN:
        return roles
    cells = [r[c] if c < len(r) else None for r in data_rows]
    filled = [x for x in cells if x]
    if (len(filled) >= 0.6 * max(len(cells), 1) and filled
            and all(len(x) <= 8 and not any(ch.isdigit() for ch in x) for x in filled)):
        return {**roles, c: ColumnRole.UNIT}
    return roles


def _snap_headers(rows: list[list[str | None]], header_idx: int) -> list[list[str | None]]:
    """Только для OCR: слова заголовка с ошибкой распознавания подтягиваются к известным ключевым словам колонок."""
    keywords = {kw for kws in resolve_column_patterns()["role_keywords"].values() for kw in kws}
    fixed = [list(r) for r in rows]
    fixed[header_idx] = [snap_header_cell(c, keywords) for c in fixed[header_idx]]
    return fixed


def _assemble_by_header(pages_rows: list[list[list[str | None]]], kind: DocumentKind,
                        from_ocr: bool = False) -> list[ParsedLine]:
    """Шапка ищется на первой странице, где она есть; страницы до неё
    игнорируются, страницы после — продолжение таблицы без шапки."""
    pages_rows = _attach_side_pages(pages_rows)
    tp = resolve_table_patterns(kind)
    classifier = TableClassifier()
    for first, rows in enumerate(pages_rows):
        header_idx = classifier.find_header_row_in_cells(rows, tp["header_keywords"], tp["min_score"])
        if header_idx is None:
            continue
        cleaned = clean_table_rows(rows)
        if from_ocr:
            cleaned = _snap_headers(cleaned, header_idx)
        cp = resolve_column_patterns()
        roles = ColumnMeaningAssigner().assign(
            _merge_split_header(cleaned, header_idx), cleaned[header_idx + 1:], cp["role_keywords"], cp["min_score"]
        )
        roles = _infer_headerless_unit(roles, _merge_split_header(cleaned, header_idx), cleaned[header_idx + 1:])
        roles, price_includes_vat = resolve_price_columns(roles, _merge_split_header(cleaned, header_idx))
        footer = tp["footer_keywords"]
        trimmed = [_cut_at_footer(rows, footer, header_idx + 1 if n == 0 else 0)
                   for n, rows in enumerate(pages_rows[first:])]
        lines = merge_pages_and_assemble(trimmed, header_idx, roles)
        for ln in lines:
            ln.price_includes_vat = price_includes_vat
        return lines
    return []
