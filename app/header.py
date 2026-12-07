"""Шапка документа: номер, дата, продавец, идентификаторы.
Класс "слепой": ни слов, ни языков, ни видов документа внутри нет —
всё приходит параметром из app/patterns/header_patterns.py."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.models import DocumentHeader, RecognizedIdentifier


@dataclass
class HeaderPatterns:
    number_and_date: re.Pattern
    months: dict[str, int]
    identifiers: dict[str, list[re.Pattern]]
    seller_markers: tuple[str, ...]
    party_line_markers: tuple[str, ...]
    unlabeled_code: re.Pattern
    name_terminator: re.Pattern
    buyer_markers: tuple[str, ...] = ()
    basis_markers: tuple[str, ...] = ()
    context_before: int = 50   # символов контекста слева от кода
    context_after: int = 25    # и справа (двухколонные формы: две стороны на одной строке)


class HeaderExtractor:
    def extract(self, lines: list[str], p: HeaderPatterns) -> DocumentHeader:
        number, doc_date = self._number_and_date(lines, p)
        return DocumentHeader(
            doc_number=number,
            doc_date=doc_date,
            raw_seller_name=self._party_name(lines, p, p.seller_markers),
            raw_buyer_name=self._party_name(lines, p, p.buyer_markers),
            recognized_identifiers=self._identifiers(lines, p),
        )

    # номер и дата: первое подходящее совпадение = заголовок документа
    def _number_and_date(self, lines: list[str], p: HeaderPatterns) -> tuple[str | None, str | None]:
        lines = [ln for ln in lines if not ln.lower().lstrip().startswith(p.basis_markers)] if p.basis_markers else lines
        for line in lines:
            for m in p.number_and_date.finditer(line):
                parsed = self._to_iso(m, p.months)
                if parsed:
                    return (m.group("num") or m.group("num_pl")).strip(), parsed
        # Запасной путь: номер и дата в соседних строках (pl: «Faktura numer …» / «Data wystawienia: …»).
        # Ищем по склейке нескольких подряд идущих строк; только если в одной строке ничего не нашлось.
        for i in range(len(lines)):
            window = " ".join(lines[i:i + 3])
            for m in p.number_and_date.finditer(window):
                parsed = self._to_iso(m, p.months)
                if parsed:
                    return (m.group("num") or m.group("num_pl")).strip(), parsed
        return self._number_and_date_ocr(lines, p)

    # Запасной путь для текста после OCR: знак «№» часто читается как «Ne», «No», «Ме», номер бывает с буквенным
    # префиксом («РН-0010331»), а дата переносится на следующую строку («від 4 Грудня 2026 р.»).
    # Берём только строку, где знак стоит после названия документа («Видаткова накладна Ме …»): строка, которая
    # начинается со знака («№ СФ-0011631 від 03.12.26» - счёт или заказ), и строки договора и основания - не документа.
    _SIGN_OCR = re.compile(r"(?<!\w)(?:№|N[eoоº°еє]|Ме)\.?\s*(?P<num>[^\s]*\d[^\s]*)", re.IGNORECASE)
    _DATE_TEXT = re.compile(r"(?<!\d)(?P<d>\d{1,2})\s+(?P<m>[а-яіїєґё]+)\s+(?P<y>\d{4})", re.IGNORECASE)
    _DATE_DOTS = re.compile(r"(?<!\d)(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>\d{4})")
    # строки-ссылки на другие документы («Розр. док.: Рахунок на оплату покупцю № 2878 …»): их номер - не документа
    _REFERENCE_MARKERS = ("рахунок", "замовлен", "розр", "расчёт", "заказ")
    _DATE_LEAD = re.compile(r"^\W*(?:від|от)?\W*", re.IGNORECASE)

    def _date_in(self, text: str, p: HeaderPatterns) -> str | None:
        try:
            m = self._DATE_TEXT.search(text)
            if m and p.months.get(m.group("m").lower()):
                return date(int(m.group("y")), p.months[m.group("m").lower()], int(m.group("d"))).isoformat()
            m = self._DATE_DOTS.search(text)
            if m:
                return date(int(m.group("y")), int(m.group("m")), int(m.group("d"))).isoformat()
        except ValueError:
            return None
        return None

    def _number_and_date_ocr(self, lines: list[str], p: HeaderPatterns) -> tuple[str | None, str | None]:
        skip = tuple(p.basis_markers or ())
        for i, line in enumerate(lines):
            low = line.lower()
            if (skip and any(mk in low for mk in skip)) or any(mk in low for mk in self._REFERENCE_MARKERS):
                continue
            sign = self._SIGN_OCR.search(line)
            if not sign or sum(ch.isalpha() for ch in line[:sign.start()]) < 6:
                continue
            found = self._date_in(line[sign.end():], p)
            if not found and i + 1 < len(lines):
                nxt = lines[i + 1]                       # дата на следующей строке: «від 4 Грудня 2026 р.»
                if not (skip and any(mk in nxt.lower() for mk in skip)):
                    found = self._date_in(self._DATE_LEAD.sub("", nxt, count=1)[:40], p)
            if found:
                return sign.group("num").strip(".,;"), found
        return None, None

    @staticmethod
    def _to_iso(m: re.Match, months: dict[str, int]) -> str | None:
        try:
            if m.group("y3"):                                   # pl: уже ISO (гггг-мм-дд)
                return date(int(m.group("y3")), int(m.group("m3")), int(m.group("d3"))).isoformat()
            if m.group("d"):
                month = months.get(m.group("m").lower())
                if month is None:
                    return None
                return date(int(m.group("y")), month, int(m.group("d"))).isoformat()
            return date(int(m.group("y2")), int(m.group("m2")), int(m.group("d2"))).isoformat()
        except ValueError:      # 31.02.2026 и подобное
            return None

    # сторона (продавец/покупатель): текст после первого найденного слова-маркера, до терминатора
    def _party_name(self, lines: list[str], p: HeaderPatterns, markers: tuple[str, ...]) -> str | None:
        for marker in markers:
            rx = re.compile(rf"(?<!\w){re.escape(marker)}(?!\w)\s*:?\s*(.+)", re.IGNORECASE)
            for line in lines:
                m = rx.search(line)
                if not m:
                    continue
                tail = m.group(1)
                cut = p.name_terminator.search(tail)
                name = (tail[:cut.start()] if cut else tail).strip(" ,:;*-–—|")
                if sum(ch.isalpha() for ch in name) >= 3:   # "-" и пустые поля не берём
                    return name
        return None

    # идентификаторы по всему тексту, в порядке появления, без повторов
    def _identifiers(self, lines: list[str], p: HeaderPatterns) -> list[RecognizedIdentifier]:
        found: list[tuple[int, int, RecognizedIdentifier]] = []
        seen: set[tuple[str, str]] = set()

        def add(line_idx: int, m: re.Match, id_type: str, line: str) -> None:
            value = m.group(1)
            if (id_type, value) in seen:
                return
            seen.add((id_type, value))
            start, end = m.start(1), m.end(1)
            context = " ".join(line[max(0, start - p.context_before): end + p.context_after].split())
            found.append((line_idx, start, RecognizedIdentifier(type=id_type, value=value, context=context)))

        for idx, line in enumerate(lines):
            for id_type, patterns in p.identifiers.items():
                for rx in patterns:
                    for m in rx.finditer(line):
                        add(idx, m, id_type, line)
            if idx + 1 < len(lines):
                joined = line + " " + lines[idx + 1]
                for id_type, patterns in p.identifiers.items():
                    for rx in patterns:
                        for m in rx.finditer(joined):
                            if m.start(1) > len(line):        # число уже в следующей строке; остальное нашли выше
                                add(idx, m, id_type, joined)
            if any(line.lower().lstrip().startswith(mk) for mk in p.party_line_markers):
                for m in p.unlabeled_code.finditer(line):
                    add(idx, m, "EDRPOU" if len(m.group(1)) == 8 else "DRFO", line)

        found.sort(key=lambda t: (t[0], t[1]))
        return [item for _, _, item in found]
