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
    """RapidOCR; если в OCR_MODELS_DIR лежат модели PP-OCRv5 для восточнославянских языков - с ними (читают кириллицу и
    сохраняют разделители тысяч и десятичные знаки), иначе с моделями, что идут в пакете."""
    global _engine
    if _engine is None:
        import pathlib

        import rapidocr_onnxruntime
        from rapidocr_onnxruntime import RapidOCR
        from rapidocr_onnxruntime.ch_ppocr_v3_rec import TextRecognizer
        from rapidocr_onnxruntime.utils import read_yaml
        models = pathlib.Path(os.environ.get("OCR_MODELS_DIR", "/opt/ocr-models"))
        rec, keys, det = models / "eslav_pp-ocrv5_mobile_rec.onnx", models / "ppocrv5_eslav_dict.txt", models / "pp-ocrv5_mobile_det.onnx"
        kwargs = {"det_model_path": str(det)} if det.exists() else {}
        engine = RapidOCR(**kwargs)
        if rec.exists() and keys.exists():
            cfg = read_yaml(str(pathlib.Path(rapidocr_onnxruntime.__file__).parent / "config.yaml"))["Rec"]
            cfg["model_path"], cfg["keys_path"] = str(rec), str(keys)
            engine.text_recognizer = TextRecognizer(cfg)
        _engine = engine
    return _engine


def number_words(gray: np.ndarray, page_number: int, scale: float) -> list[Word]:
    """Числа страницы как слова с рамками (пункты страницы, как у Tesseract). Рамка числа в строке - по доле символов."""
    result, _ = _get()(gray)
    words: list[Word] = []
    for box, text, conf in result or []:
        conf = float(conf)
        if conf < MIN_CONF:
            continue
        (tlx, tly), (trx, try_), (brx, bry), (blx, bly) = box[0], box[1], box[2], box[3]
        m = _STANDALONE.match(text.strip())
        if not m:
            continue                                   # в сегменте есть слова (название с размерами 0.6x100) - это не колонка чисел
        body, start = m.group("num"), m.start("num")
        n = max(len(text.strip()), 1)
        for t in _NUMBER.finditer(body):
            f0, f1 = (start + t.start()) / n, (start + t.end()) / n

            def at(f, ax, ay, bx, by):                      # точка на стороне рамки: рамка длинной строки наклонена
                return ax + (bx - ax) * f, ay + (by - ay) * f

            lx0, ty0 = at(f0, tlx, tly, trx, try_)
            lx1, ty1 = at(f1, tlx, tly, trx, try_)
            _, by0 = at(f0, blx, bly, brx, bry)
            _, by1 = at(f1, blx, bly, brx, bry)
            words.append(Word(text=t.group(0).replace("'", ""),
                              x0=min(lx0, lx1) * scale, x1=max(lx0, lx1) * scale,
                              top=min(ty0, ty1) * scale, bottom=max(by0, by1) * scale,
                              page_number=page_number, confidence=conf))
    return words


def merge_numbers(words: list[Word], numbers: list[Word]) -> list[Word]:
    """Слова Tesseract, в которых есть цифры и которые пересекаются с числом модели, заменяем числами модели."""
    def overlaps(a: Word, b: Word) -> bool:
        ix = min(a.x1, b.x1) - max(a.x0, b.x0)
        iy = min(a.bottom, b.bottom) - max(a.top, b.top)
        return ix > 0.3 * min(a.x1 - a.x0, b.x1 - b.x0) and iy > 0.4 * min(a.bottom - a.top, b.bottom - b.top)

    # цифровые слова Tesseract и его короткий мусор («оо» на месте «0,03») под числом модели заменяются этим числом
    kept = [w for w in words if not ((any(ch.isdigit() for ch in w.text) or len(w.text) <= 3) and any(overlaps(w, n) for n in numbers))]
    return kept + numbers
