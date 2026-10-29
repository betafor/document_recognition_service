"""Заглушки: OCR/office/customs/malformed — общий предок UnsupportedFormatStub."""
from __future__ import annotations

from app.models import DocumentResultEnvelope, TaskStatus


class UnsupportedFormatStub:
    reason_code: str = "unsupported_format"

    async def process(self, file_bytes: bytes) -> DocumentResultEnvelope:
        raise NotImplementedError  # TODO: Этап "controllers"


class CustomsDeclarationStub(UnsupportedFormatStub):
    reason_code = "customs_declaration_not_supported"
