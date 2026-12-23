"""Итоги накладной по тексту вне таблицы: «Разом без ПДВ», «Сума ПДВ», «Разом з ПДВ».

Нужны клиенту, чтобы понять, включают ли цены ПДВ, когда в заголовке колонки цены об этом ничего нет
(сумма строк равна «без ПДВ» - цены без ПДВ; равна «з ПДВ» - с ПДВ), и чтобы сверить итог документа.
Значение отдаём только если оно найдено явно; иначе None (ничего не угадываем).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_NUM = r"(?P<n>\d{1,3}(?:[ \u00a0]\d{3})*[.,]\d{2}|\d+[.,]\d{2})(?!\d)"
_TOTAL = r"(?:разом|всього|усього|итого|всего|загальна\s+сума|сума\s+до\s+сплати|до\s+сплати)"
_VAT = r"(?:пдв|ндс)"
_RATE = r"(?:\s*\d{1,2}(?:[.,]\d+)?\s*%)?"
_GAP = r"[^\d\n]{0,25}?"

_WITHOUT = re.compile(rf"{_TOTAL}[^\d\n]{{0,15}}?без\s*{_VAT}{_GAP}{_NUM}", re.IGNORECASE)
_WITH = re.compile(rf"{_TOTAL}[^\d\n]{{0,25}}?(?<![а-яіїєґ])(?:з|із|с)\s*{_VAT}{_GAP}{_NUM}", re.IGNORECASE)
_VAT_SUM = re.compile(rf"(?:сума\s+{_VAT}|у\s*т\.?\s*ч\.?\s*{_VAT}|в\s+том\s+числе\s+{_VAT}|{_VAT}){_RATE}{_GAP}{_NUM}", re.IGNORECASE)
_BARE = re.compile(rf"(?:^|[\s.])(?:разом|всього|усього|итого|всего)\s*:?\s*{_NUM}", re.IGNORECASE)


@dataclass
class DocumentTotals:
    without_vat: float | None = None
    vat: float | None = None
    with_vat: float | None = None

    def any(self) -> bool:
        return any(v is not None for v in (self.without_vat, self.vat, self.with_vat))


def _to_float(raw: str) -> float:
    return float(raw.replace("\u00a0", "").replace(" ", "").replace(",", "."))


def extract_totals(text_lines: list[str]) -> DocumentTotals:
    totals = DocumentTotals()
    bare: list[float] = []
    for line in text_lines:
        low = line.lower()
        if totals.without_vat is None and (m := _WITHOUT.search(low)):
            totals.without_vat = _to_float(m.group("n"))
        if totals.with_vat is None and (m := _WITH.search(low)):
            totals.with_vat = _to_float(m.group("n"))
        if totals.vat is None:
            for m in _VAT_SUM.finditer(low):
                if re.search(r"(?:^|\s)(?:без|з|із|с)\s*$", low[max(0, m.start() - 6):m.start()]):
                    continue                   # «Разом з ПДВ: …» - это итог, а не сумма налога
                totals.vat = _to_float(m.group("n"))
                break
        if "пдв" not in low and "ндс" not in low:
            bare.extend(_to_float(m.group("n")) for m in _BARE.finditer(low))
    # «Разом: 10 670,00 / Сума ПДВ: 746,90 / Усього з ПДВ: 11 416,90» - итог без слов «без ПДВ»:
    # берём «голый» итог, только если он вместе с налогом даёт итог с ПДВ.
    if totals.without_vat is None and totals.vat is not None and totals.with_vat is not None:
        for value in bare:
            if abs(value + totals.vat - totals.with_vat) <= 0.02:
                totals.without_vat = value
                break
    return totals


def infer_prices_include_vat(line_amounts: list[float], totals: DocumentTotals) -> bool | None:
    """По суммам: сумма строк совпала с «без ПДВ» - цены без ПДВ (False), с «з ПДВ» - с ПДВ (True).
    Допуск - полкопейки на строку (округление строк). Неоднозначно или нет итогов - None."""
    if not line_amounts or totals.without_vat is None or totals.with_vat is None:
        return None
    if abs(totals.with_vat - totals.without_vat) < 0.005:      # без ПДВ у продавца: суммы равны, режим не важен
        return None
    tol = 0.005 * len(line_amounts) + 0.01
    total = sum(line_amounts)
    near_without = abs(total - totals.without_vat) <= tol
    near_with = abs(total - totals.with_vat) <= tol
    if near_without and not near_with:
        return False
    if near_with and not near_without:
        return True
    return None
