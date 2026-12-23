"""ControllerManager: определяет DocumentClass по СОДЕРЖИМОМУ файла и роутит к контроллеру.
Имя файла не используется: воркер имени не знает, а клиент может прислать что угодно
(«upload.bin», без расширения)."""
from __future__ import annotations

import io

import cv2
import numpy as np
import pdfplumber

from app.config import settings
from app.controllers.ocr_image import OcrImageController, decode_image, is_image
from app.controllers.office import (OfficeController, has_macros, has_xls_macros, is_docx, is_xls, is_xlsx)
from app.controllers.pdf_digital import PdfDigitalController
from app.models import DocumentClass, ExtractedDocument, RawMatrixDocument

_DECLARATION_MARKERS = {"декларація", "мд-2", "митний орган", "укт зед"}

PDF_RENDER_DPI = 200
SCAN_PAGE_IMAGE_RATIO = 0.4      # картинка занимает не меньше этой доли страницы -> страница «со снимком»


def _page_image_ratio(page) -> float:
    """Доля площади страницы, закрытая картинками (по самой большой картинке)."""
    area = float(page.width) * float(page.height)
    if area <= 0 or not page.images:
        return 0.0
    return max(max(0.0, min(i["x1"], page.width) - max(i["x0"], 0)) * max(0.0, min(i["bottom"], page.height) - max(i["top"], 0))
               for i in page.images) / area


def _render_page(page, dpi: int = PDF_RENDER_DPI) -> np.ndarray:
    return cv2.cvtColor(np.array(page.to_image(resolution=dpi).original.convert("RGB")), cv2.COLOR_RGB2BGR)


class ControllerManager:
    def detect_document_class(self, file_bytes: bytes, filename: str = "") -> DocumentClass:
        """PDF -> по тексту первой страницы; docx/xlsx/xls без макросов -> OFFICE_DOCUMENT;
        всё остальное (старые .doc, битые архивы, макросы, мусор) -> UNKNOWN."""
        if is_image(file_bytes):
            return DocumentClass.SCANNED_IMAGE
        if b"%PDF" in file_bytes[:1024]:
            return self._detect_pdf(file_bytes)
        if file_bytes.startswith(b"PK") and (is_docx(file_bytes) or is_xlsx(file_bytes)):
            return DocumentClass.UNKNOWN if has_macros(file_bytes) else DocumentClass.OFFICE_DOCUMENT
        if is_xls(file_bytes):
            return DocumentClass.UNKNOWN if has_xls_macros(file_bytes) else DocumentClass.OFFICE_DOCUMENT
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
            doc = PdfDigitalController().extract(file_bytes)
            return self._ocr_picture_pages(file_bytes, doc) if settings.OCR_ENABLED else doc
        if document_class == DocumentClass.SCANNED_IMAGE:
            if is_image(file_bytes):
                return OcrImageController().extract(file_bytes)
            return self._extract_scanned_pdf(file_bytes)
        if document_class == DocumentClass.OFFICE_DOCUMENT:
            return OfficeController().extract(file_bytes)
        raise ValueError(f"Unsupported document class: {document_class.value}")

    @staticmethod
    def _extract_scanned_pdf(file_bytes: bytes) -> ExtractedDocument:
        """PDF без текстового слоя: каждая страница отрисовывается в картинку и идёт тем же путём, что фото."""
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            images = [_render_page(page) for page in pdf.pages]
        return OcrImageController().extract_images(images)

    @staticmethod
    def _ocr_picture_pages(file_bytes: bytes, doc: ExtractedDocument) -> ExtractedDocument:
        """PDF со снимком и комментарием: у страницы есть текстовый слой (комментарий), но товарной таблицы в нём нет,
        а картинка занимает большую часть листа. Такую страницу читаем как снимок; комментарий из текстового слоя
        остаётся в строках текста страницы (он идёт первым)."""
        todo = [p.page_number for p in doc.pages if not any(t.rows for t in p.tables)]
        if not todo:
            return doc
        ocr = OcrImageController()
        replaced = False
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for number in todo:
                page = pdf.pages[number - 1]
                if _page_image_ratio(page) < SCAN_PAGE_IMAGE_RATIO:
                    continue
                digital = doc.pages[number - 1]
                scanned, _ = ocr.extract_image(_render_page(page), number)
                doc.pages[number - 1] = scanned.model_copy(update={
                    "text_lines": [*digital.text_lines, *[ln for ln in scanned.text_lines if ln not in digital.text_lines]],
                    "words": [*digital.words, *scanned.words]})
                replaced = True
        if replaced:
            doc.source.extractor = "pdfplumber+tesseract"
        return doc

    async def dispatch(self, file_bytes: bytes, document_class: DocumentClass) -> RawMatrixDocument | None:
        raise NotImplementedError  # TODO: маршрутизация к контроллерам — Этап "controllers", шаг 2
