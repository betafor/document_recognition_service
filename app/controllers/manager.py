"""ControllerManager: определяет DocumentClass, роутит к нужному контроллеру."""
from __future__ import annotations

import pdfplumber

from app.models import DocumentClass, RawMatrixDocument


class ControllerManager:
    def detect_document_class(self, file_bytes: bytes, filename: str) -> DocumentClass:
        if not filename.lower().endswith(".pdf"):
            return DocumentClass.OFFICE_DOCUMENT

        import io
        try:
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                first_page = pdf.pages[0]
                words = first_page.extract_words()
                if not words:
                    return DocumentClass.SCANNED_IMAGE  # нет текстового слоя -> скан

                text_sample = " ".join(w["text"].lower() for w in words[:50])
                DECLARATION_MARKERS = {"декларація", "мд-2", "митний орган", "укт зед"}
                if sum(1 for m in DECLARATION_MARKERS if m in text_sample) >= 2:
                    return DocumentClass.CUSTOMS_DECLARATION

                return DocumentClass.DIGITAL_PDF_INVOICE_LIKE
        except Exception:
            return DocumentClass.UNKNOWN

    async def dispatch(self, file_bytes: bytes, document_class: DocumentClass) -> RawMatrixDocument | None:
        raise NotImplementedError  # TODO: маршрутизация к контроллерам — Этап "controllers", шаг 2
