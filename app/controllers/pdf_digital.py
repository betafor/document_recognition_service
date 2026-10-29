"""Единственный "живой" контроллер Итерации 1 — цифровой PDF.
Собирает Raw Matrix Document из уже протестированных функций geometry.py."""
from __future__ import annotations

import io

import pdfplumber

from app.geometry import cluster_words_into_lines, extract_words_normalized
from app.models import DocumentClass, RawMatrixDocument, Word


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
