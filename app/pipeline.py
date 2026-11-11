"""Оркестрация разбора: ExtractedDocument -> вид документа + строки.
Не знает ни формата файла, ни БД: на входе контейнер, на выходе ParsedLine.
Вся "слепая" логика — в app/semantics.py, данные — в app/patterns/*."""
from __future__ import annotations

from dataclasses import dataclass

from app.geometry import cluster_words_into_lines
from app.header import HeaderExtractor
from app.models import DocumentHeader, DocumentKind, ExtractedDocument, ParsedLine
from app.patterns.column_patterns import LAYOUT_NAME_TO_ROLE
from app.patterns.document_kind_patterns import KIND_MARKERS, MIN_MATCHES
from app.semantics import (
    ColumnMeaningAssigner,
    DocumentKindClassifier,
    TableClassifier,
    assemble_fixed_layout_document,
    clean_table_rows,
    merge_pages_and_assemble,
)
from app.tenants import (
    DEFAULT_CONFIG,
    DOCUMENT_TYPE_CONFIGS,
    resolve_column_patterns,
    resolve_header_patterns,
    resolve_table_patterns,
)


@dataclass
class ParseResult:
    kind: DocumentKind
    lines: list[ParsedLine]
    header: DocumentHeader
    page_count: int
    table_count: int


def classify_kind(doc: ExtractedDocument) -> DocumentKind:
    """Шаг 5: вид по "куче" слов вне таблиц (+ число страниц и таблиц)."""
    heap = [w for page in doc.pages for w in page.words]
    table_count = sum(1 for p in doc.pages if p.table_rows)
    return DocumentKindClassifier().classify(
        heap, KIND_MARKERS, MIN_MATCHES, page_count=len(doc.pages), table_count=table_count
    )


def parse_extracted(doc: ExtractedDocument) -> ParseResult:
    kind = classify_kind(doc)
    config = DOCUMENT_TYPE_CONFIGS.get(kind, DEFAULT_CONFIG)
    pages_rows = [p.table_rows for p in doc.pages]
    table_count = sum(1 for rows in pages_rows if rows)

    if config.fixed_column_layout:
        lines = assemble_fixed_layout_document(
            pages_rows, config.fixed_column_layout, LAYOUT_NAME_TO_ROLE
        )
    else:
        lines = _assemble_by_header(pages_rows, kind)

    header = HeaderExtractor().extract(_text_lines(doc), resolve_header_patterns(kind))
    return ParseResult(kind=kind, lines=lines, header=header, page_count=len(doc.pages), table_count=table_count)


def _text_lines(doc: ExtractedDocument) -> list[str]:
    """Весь текст вне таблиц, строками, страница за страницей (реквизиты ищем
    по ВСЕМУ документу, в том числе после таблицы)."""
    return [
        " ".join(w.text for w in line)
        for page in doc.pages
        for line in cluster_words_into_lines(page.words)
    ]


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


def _assemble_by_header(pages_rows: list[list[list[str | None]]], kind: DocumentKind) -> list[ParsedLine]:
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
        cp = resolve_column_patterns()
        roles = ColumnMeaningAssigner().assign(
            cleaned[header_idx], cleaned[header_idx + 1:], cp["role_keywords"], cp["min_score"]
        )
        footer = tp["footer_keywords"]
        trimmed = [_cut_at_footer(rows, footer, header_idx + 1 if n == 0 else 0)
                   for n, rows in enumerate(pages_rows[first:])]
        return merge_pages_and_assemble(trimmed, header_idx, roles)
    return []
