"""Исправление типичных ошибок OCR после разбора: только то, что можно ПРОВЕРИТЬ арифметикой или словарём.

* Заголовки колонок: слово, не совпавшее ни с одним известным, но очень похожее на известное
  («Юл-сть» -> «Кіл-сть»), заменяется известным. Нужно ДО назначения ролей колонок.
* Числа строки: количество × цена = сумма. Если не сходится, а пропавшая запятая в ОДНОМ целом числе (541 -> 5,41,
  14300 -> 143,00) делает равенство точным и других вариантов нет, число исправляется. Иначе строка остаётся
  как прочитана: скидки и округления законно ломают равенство, а угадывать мы не будем."""
from __future__ import annotations

import difflib

from app.models import ParsedLine

EPS = 0.011           # одна копейка с запасом на округление
MIN_PLAUSIBLE_QUANTITY = 0.1   # «1 -> 0,01 шт» запятой не объясняется: такое исправление не берём


def snap_header_cell(text: str | None, keywords: set[str]) -> str | None:
    """Если в заголовке нет ни одного известного слова, но он похож на известное — вернуть известное."""
    if not text:
        return text
    low = " ".join(text.lower().split())
    if any(kw in low for kw in keywords):
        return text
    single = [kw for kw in keywords if len(kw) >= 4]
    close = difflib.get_close_matches(low, single, n=1, cutoff=0.75)
    return close[0].capitalize() if close else text


def _fits(q: float, p: float, a: float) -> bool:
    return abs(q * p - a) <= max(EPS, 0.0005 * abs(a))


def _is_whole(x: float) -> bool:
    return abs(x - round(x)) < 1e-9


def repair_line_numbers(line: ParsedLine) -> bool:
    """True, если число исправлено.

    Типичная ошибка OCR: пропала десятичная запятая («5,41» -> «541»), число стало слишком большим и целым.
    Поэтому исправляем только так: целое число делится на 10, 100 или 1000, и тогда равенство становится точным.
    Если подходит больше одного исправления (например, делится и количество, и цена), строку не трогаем:
    какое из чисел испорчено, по арифметике не понять."""
    q, p, a = line.quantity, line.price, line.amount
    if q is None or p is None or a is None or _fits(q, p, a):
        return False
    candidates: list[tuple[str, float]] = []
    for shift in (10, 100, 1000):
        if _is_whole(q) and q / shift >= MIN_PLAUSIBLE_QUANTITY and _fits(q / shift, p, a):
            candidates.append(("quantity", q / shift))
        if _is_whole(p) and _fits(q, p / shift, a):
            candidates.append(("price", p / shift))
        if _is_whole(a) and _fits(q, p, a / shift):
            candidates.append(("amount", a / shift))
    if len({field for field, _ in candidates}) != 1 or len(candidates) != 1:
        return False
    field, value = candidates[0]
    setattr(line, field, round(value, 4))
    return True


def repair_lost_leading_digits(line: ParsedLine) -> bool:
    """Галочка или пометка от руки закрыла первую цифру количества («2 500» прочитано как «500»). Исправляем,
    только если сумма / цена даёт целое количество, которое оканчивается на прочитанное и длиннее его
    (7242,99 / 2,8972 = 2500, прочитано 500), и это единственное объяснение: количество × цена = сумма."""
    q, p, a = line.quantity, line.price, line.amount
    if q is None or p is None or a is None or p <= 0 or not _is_whole(q) or _fits(q, p, a):
        return False
    guess = a / p
    # допуск: цена и сумма округлены, поэтому частное чуть отличается от целого
    whole = round(guess)
    if whole <= q or abs(guess - whole) > max(0.01, 0.001 * whole) or not _fits(whole, p, a):
        return False
    if not str(int(whole)).endswith(str(int(q))):
        return False
    line.quantity = float(whole)
    return True


def repair_lines(lines: list[ParsedLine]) -> int:
    return sum(1 for ln in lines if repair_line_numbers(ln) or repair_lost_leading_digits(ln))
