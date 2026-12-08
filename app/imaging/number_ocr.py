"""Числа с фото второй моделью (RapidOCR, модели PP-OCR, работает локально на CPU).

Tesseract читает кириллицу, но цифры на фото портит: 12 -> 42, лишние и потерянные знаки. Модель PP-OCR на цифрах
заметно точнее (на тестовых фото суммы совпали в 101 из 118 строк против 40 у Tesseract), зато кириллицу читает плохо.
Поэтому названия берём у Tesseract, а числа - отсюда: каждое число этой модели заменяет слова Tesseract в том же месте.
Модуль необязательный: нет пакета или выключен OCR_NUMBER_ENGINE=0 - сервис работает на одном Tesseract."""
from __future__ import annotations

import os
import re

import numpy as np

from app.models import Word

ENABLED = os.environ.get("OCR_NUMBER_ENGINE", "1") == "1"
MIN_CONF = 0.45
_engine = None
_NUMBER = re.compile(r"\d[\d.,']*\d|\d")
_STANDALONE = re.compile(r"^[^\d\s]{0,2}\s?(?P<num>\d[\d\s.,']*)\s?[^\d\s]{0,4}$")   # [галочка] число [шт]: «V396», «24UT»


def available() -> bool:
    if not ENABLED:
        return False
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _get():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def number_words(gray: np.ndarray, page_number: int, scale: float) -> list[Word]:
    """Числа страницы как слова с рамками (пункты страницы, как у Tesseract). Рамка числа в строке - по доле символов."""
    result, _ = _get()(gray)
    words: list[Word] = []
    for box, text, conf in result or []:
        conf = float(conf)
        if conf < MIN_CONF:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, x1, top, bottom = min(xs), max(xs), min(ys), max(ys)
        m = _STANDALONE.match(text.strip())
        if not m:
            continue                                   # в сегменте есть слова (название с размерами 0.6x100) - это не колонка чисел
        body, start = m.group("num"), m.start("num")
        n = max(len(text.strip()), 1)
        for t in _NUMBER.finditer(body):
            a, e = start + t.start(), start + t.end()
            words.append(Word(text=t.group(0).replace("'", ""),
                              x0=(x0 + (x1 - x0) * a / n) * scale, x1=(x0 + (x1 - x0) * e / n) * scale,
                              top=top * scale, bottom=bottom * scale, page_number=page_number, confidence=conf))
    return words


def merge_numbers(words: list[Word], numbers: list[Word]) -> list[Word]:
    """Слова Tesseract, в которых есть цифры и которые пересекаются с числом модели, заменяем числами модели."""
    def overlaps(a: Word, b: Word) -> bool:
        ix = min(a.x1, b.x1) - max(a.x0, b.x0)
        iy = min(a.bottom, b.bottom) - max(a.top, b.top)
        return ix > 0.3 * min(a.x1 - a.x0, b.x1 - b.x0) and iy > 0.4 * min(a.bottom - a.top, b.bottom - b.top)

    kept = [w for w in words if not (any(ch.isdigit() for ch in w.text) and any(overlaps(w, n) for n in numbers))]
    return kept + numbers
