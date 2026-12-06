"""Предобработка изображений страниц (сканы, фото) ДО распознавания текста.
Здесь нет OCR: модуль только приводит картинку к ровному чистому листу и оценивает качество."""
from app.imaging.preprocess import PreprocessReport, PreprocessResult, preprocess_page

__all__ = ["PreprocessReport", "PreprocessResult", "preprocess_page"]
