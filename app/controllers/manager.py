"""ControllerManager: определяет DocumentClass по СОДЕРЖИМОМУ файла и роутит к контроллеру.
Имя файла не используется: воркер имени не знает, а клиент может прислать что угодно
(«upload.bin», без расширения)."""
from __future__ import annotations

import io

import pdfplumber

from app.controllers.office import OfficeController, has_macros, is_docx, is_xlsx
from app.controllers.pdf_digital import PdfDigitalController
from app.models import DocumentClass, ExtractedDocument, RawMatrixDocument

_DECLARATION_MARKERS = {"декларація", "мд-2", "митний орган", "укт зед"}


class ControllerManager:
    def detect_document_class(self, file_bytes: bytes, filename: str = "") -> DocumentClass:
        """PDF -> по тексту первой страницы; docx/xlsx без макросов -> OFFICE_DOCUMENT;
        всё остальное (старые .doc/.xls, битые архивы, макросы, мусор) -> UNKNOWN."""
        if b"%PDF" in file_bytes[:1024]:
            return self._detect_pdf(file_bytes)
        if file_bytes.startswith(b"PK") and (is_docx(file_bytes) or is_xlsx(file_bytes)):
            return DocumentClass.UNKNOWN if has_macros(file_bytes) else DocumentClass.OFFICE_DOCUMENT
        return DocumentClass.UNKNOWN

    @staticmethod
    def _detect_pdf(file_bytes: bytes) -> DocumentClass:
        try:
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                words = pdf.pages[0].extract_words()
                if not words:
                    return DocumentClass.SCANNED_IMAGE  # нет текстового слоя -> скан
                text_sample = " ".join(w["text"].lower() for w in words[:50])
                if sum(1 for m in _DECLARATION_MARKERS if m in text_sample) >= 2:
                    return DocumentClass.CUSTOMS_DECLARATION
                return DocumentClass.DIGITAL_PDF_INVOICE_LIKE
        except Exception:
            return DocumentClass.UNKNOWN

    def extract(self, file_bytes: bytes) -> ExtractedDocument:
        """Файл -> контейнер drs.document. Синхронный и тяжёлый: вызывать через asyncio.to_thread."""
        document_class = self.detect_document_class(file_bytes)
        if document_class == DocumentClass.DIGITAL_PDF_INVOICE_LIKE:
            return PdfDigitalController().extract(file_bytes)
        if document_class == DocumentClass.OFFICE_DOCUMENT:
            return OfficeController().extract(file_bytes)
        raise ValueError(f"Unsupported document class: {document_class.value}")

    async def dispatch(self, file_bytes: bytes, document_class: DocumentClass) -> RawMatrixDocument | None:
        raise NotImplementedError  # TODO: маршрутизация к контроллерам — Этап "controllers", шаг 2
