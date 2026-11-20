"""Единственный "живой" контроллер Итерации 1 — цифровой PDF.
Собирает Raw Matrix Document из уже протестированных функций geometry.py."""
from __future__ import annotations

import io

import pdfplumber

from app.geometry import (
    cluster_words_into_lines,
    extract_page_tables,
    extract_words_normalized,
)
from app.models import DocumentClass, ExtractedDocument, ExtractedPage, ExtractedTable, RawMatrixDocument, Word


class PdfDigitalController:
    async def process(self, file_bytes: bytes) -> RawMatrixDocument:
        pages: list[list[Word]] = []

        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page_number, page in enumerate(pdf.pages):
                words = extract_words_normalized(page, page_number)
                pages.append(words)

        return RawMatrixDocument(
            source_document_class=DocumentClass.DIGITAL_PDF_INVOICE_LIKE,
            pages=pages,
        )

    def extract(self, file_bytes: bytes) -> ExtractedDocument:
        """Файл -> контейнер (шаги 1-4: таблицы, слова, вычитание).
        Синхронный и тяжёлый: вызывать через asyncio.to_thread."""
        pages: list[ExtractedPage] = []
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for number, page in enumerate(pdf.pages, start=1):      # страницы с 1
                tables, leftover = extract_page_tables(page, number)
                pages.append(ExtractedPage(
                    page_number=number,
                    tables=[ExtractedTable(rows=rows) for rows in tables],
                    text_lines=[" ".join(w.text for w in line) for line in cluster_words_into_lines(leftover)],
                    words=leftover,
                ))
        return ExtractedDocument.build(DocumentClass.DIGITAL_PDF_INVOICE_LIKE, pages, extractor="pdfplumber")
