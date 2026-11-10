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


def _assemble_by_header(pages_rows: list[list[list[str | None]]], kind: DocumentKind) -> list[ParsedLine]:
    """Шапка ищется на первой странице, где она есть; страницы до неё
    игнорируются, страницы после — продолжение таблицы без шапки."""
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
        return merge_pages_and_assemble(pages_rows[first:], header_idx, roles)
    return []
