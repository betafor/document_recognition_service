"""Таблица по позициям слов, без линий сетки (для фото).

На фото линии сетки - пиксели: бледные, с перекосом, пересечённые полосами печати, и колонки по ним то не находятся
совсем, то уезжают. Слова же OCR читает хорошо и с точными координатами. Здесь таблица строится так:
  * строки - по колонке «№»: слова 1, 2, 3, ... у левого края; строка идёт от своего номера до следующего;
  * числовые колонки - по правому краю чисел: у количества, цены и суммы он повторяется почти в каждой строке;
  * текстовые колонки слева от чисел - по заголовку: границы между заголовками соседних колонок.
Возвращает строки той же формы, что и сеточная таблица: первая - заголовок, дальше записи."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import Word

_ROW_NO = re.compile(r"^[^\w]*(\d{1,3})[^\w]*$")
_NUMBER = re.compile(r"^[+-]?\d[\d.,]*$")
CLUSTER_GAP = 0.012          # расстояние между правыми краями чисел одной колонки, доля ширины таблицы
MIN_SUPPORT = 0.5            # колонка чисел: правый край повторяется минимум в половине строк
MARGIN_ZONE = 0.14           # номера строк стоят в левых 14% ширины таблицы
MIN_ROWS = 3
HEADER_LINES = 3.2           # шапка колонок - строки не выше 3,2 шага строк над первой записью


@dataclass
class _Row:
    top: float
    bottom: float
    words: list[Word]


def _row_numbers(words: list[Word], x0: float, width: float) -> list[Word]:
    """Цепочка слов-номеров строк: 1, 2, 3, ... у левого края, сверху вниз; пропуски допускаются."""
    cands = sorted((w for w in words if _ROW_NO.match(w.text) and w.x1 <= x0 + MARGIN_ZONE * width), key=lambda w: w.top)
    chain: list[Word] = []
    expected = 1
    for w in cands:
        value = int(_ROW_NO.match(w.text).group(1))
        if (not chain or w.top > chain[-1].top + 1) and value in (expected, expected + 1):
            chain.append(w)
            expected = value + 1
    return chain


def _clusters(values: list[tuple[float, int]], gap: float) -> list[list[tuple[float, int]]]:
    out: list[list[tuple[float, int]]] = []
    for v in sorted(values):
        if out and v[0] - out[-1][-1][0] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def _follow_lines(words: list[Word], text_h: float, width: float) -> list[list[Word]]:
    """Строки текста: каждое слово присоединяется к строке, чей последний слово слева и на той же высоте.
    Сравнивается высота с ближайшим соседом слева, а не со всей страницей, поэтому наклон строки не мешает."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: w.x0):
        cy = (w.top + w.bottom) / 2
        best, best_d = None, 0.55 * text_h
        for ln in lines:
            last = ln[-1]
            d = abs((last.top + last.bottom) / 2 - cy)
            if last.x1 <= w.x0 + 0.5 * text_h and w.x0 - last.x1 <= 0.45 * width and d < best_d:
                best, best_d = ln, d
        if best is None:
            lines.append([w])
        else:
            best.append(w)
    return lines


def _level_slope(words: list[Word], text_h: float) -> float:
    """Остаточный наклон строк (по y на единицу x): тот, при котором центры слов собираются в самые узкие полосы."""
    xs = [(w.x0 + w.x1) / 2 for w in words]
    ys = [(w.top + w.bottom) / 2 for w in words]
    x_mid = sum(xs) / len(xs)
    bin_h = max(text_h * 0.5, 1.0)
    best, best_score = 0.0, -1.0
    for k in range(-30, 31):
        slope = k * 0.002                                     # до +-0,06: около 3,4 градуса
        counts: dict[int, int] = {}
        for x, y in zip(xs, ys):
            b = int((y - slope * (x - x_mid)) // bin_h)
            counts[b] = counts.get(b, 0) + 1
        score = sum(c * c for c in counts.values())
        if score > best_score + 1e-9:
            best, best_score = slope, score
    return best


def build_word_table(words: list[Word], bbox: tuple[float, float, float, float]):
    """words - слова внутри области таблицы; bbox - (x0, top, x1, bottom) той же области."""
    if not words:
        return None
    hs = sorted(w.bottom - w.top for w in words)
    slope = _level_slope(words, hs[len(hs) // 2])
    if slope == 0.0:
        return _build(words, bbox)
    x_mid = sum((w.x0 + w.x1) / 2 for w in words) / len(words)
    leveled, origin = [], {}
    for w in words:
        shift = slope * ((w.x0 + w.x1) / 2 - x_mid)
        c = w.model_copy(update={"top": w.top - shift, "bottom": w.bottom - shift})
        leveled.append(c)
        origin[id(c)] = w
    built = _build(leveled, bbox)
    if built is None:
        return None
    rows, used = built
    return rows, [origin[id(w)] for w in used]


def _build(words: list[Word], bbox: tuple[float, float, float, float]):
    bx0, btop, bx1, bbottom = bbox
    width = bx1 - bx0
    if width <= 0 or not words:
        return None
    heights = sorted(w.bottom - w.top for w in words)
    text_h = heights[len(heights) // 2]
    lines = _follow_lines(words, text_h, width)
    lines.sort(key=lambda ln: sum((w.top + w.bottom) / 2 for w in ln) / len(ln))
    infos = [(ln, *_tail(ln)) for ln in lines]            # (строка, слова названия, числа)
    anchors = [i for i, (_, _, t) in enumerate(infos) if len(t) >= 2]    # строка с ценой и суммой - запись таблицы
    if len(anchors) < MIN_ROWS:
        return None
    first, last = anchors[0], anchors[-1]
    acy = [sum((w.top + w.bottom) / 2 for w in infos[i][0]) / len(infos[i][0]) for i in anchors]
    pitch = sorted(b - a for a, b in zip(acy, acy[1:]))[len(acy) // 2 - 1] if len(acy) > 1 else 2 * text_h
    # шапка таблицы - несколько строк прямо над первой строкой данных; всё, что выше (реквизиты, заголовок), - не таблица
    head_lines = [ln for ln, _, _ in infos[:first] if acy[0] - sum((w.top + w.bottom) / 2 for w in ln) / len(ln) <= HEADER_LINES * pitch]
    header = [w for ln in head_lines for w in ln]
    # Одна запись могла распасться на две строки текста (часть чисел чуть выше или ниже): склеиваем якоря ближе 0,55 шага
    cnt = [len(infos[i][2]) for i in anchors]
    n_est = max(set(cnt), key=lambda c: (cnt.count(c), c))                   # обычное число чисел в записи
    groups: list[list[int]] = []
    last_cy = None
    for idx, i in enumerate(anchors):
        # склеиваем, только если куски дополняют друг друга: вместе не больше обычного числа чисел
        if (groups and last_cy is not None and acy[idx] - last_cy < 0.55 * pitch
                and sum(len(infos[j][2]) for j in groups[-1]) + len(infos[i][2]) <= n_est):
            groups[-1].append(i)
        else:
            groups.append([i])
        last_cy = acy[idx]
    rows = []                                              # [(слова записи, числа, левое слово-номер)]
    for grp in groups:
        rows.append([[w for i in grp for w in infos[i][0]], [], None])
    # строки без чисел между якорями - продолжение названия ближайшей строки (по высоте)
    cy = lambda ln: sum((w.top + w.bottom) / 2 for w in ln) / len(ln)          # noqa: E731
    anchor_cy = [sum(cy(infos[i][0]) for i in grp) / len(grp) for grp in groups]
    in_group = {i for grp in groups for i in grp}
    for i in range(first, last + 1):
        if i in in_group:
            continue
        ln = infos[i][0]
        k = min(range(len(groups)), key=lambda j: abs(anchor_cy[j] - cy(ln)))
        if abs(anchor_cy[k] - cy(ln)) <= 1.6 * text_h:
            rows[k][0] += ln
    for r in rows:                                          # количество могло оказаться на соседней строке: хвост считаем заново
        whole = r[0] + [w for _, _, _, g in r[1] for w in g]
        rest, nums = _tail(whole)
        r[0], r[1] = rest + [w for w in whole if w not in rest and all(w not in g for _, _, _, g in nums)], nums
    counts = [len(r[1]) for r in rows]
    # число числовых колонок - наибольшее, которое есть минимум у 40% строк: часть строк теряет числа, лишних не бывает
    n_num = max((c for c in set(counts) if sum(1 for x in counts if x >= c) >= 0.4 * len(counts)), default=0)
    if n_num < 2:
        return None
    for r in rows:
        r[1] = r[1][len(r[1]) - n_num:] if len(r[1]) >= n_num else r[1]
    used_all = [w for r in rows for w in r[0]] + [w for r in rows for _, _, _, g in r[1] for w in g]
    for r in rows:
        r[0].sort(key=lambda w: ((w.top + w.bottom) / 2 // max(text_h * 0.7, 1), w.x0))
        first_w = r[0][0] if r[0] else None
        if first_w is not None and _ROW_NO.match(first_w.text) and first_w.x1 <= bx0 + MARGIN_ZONE * width:
            r[2] = first_w.text.strip(" _|.")
            r[0] = r[0][1:]
    tails = [(r[0], r[1]) for r in rows]
    nums_list = [r[1] for r in rows if len(r[1]) == n_num]
    centers = []
    for k in range(n_num):
        xs = sorted(t[k][1] for t in nums_list)
        centers.append(xs[len(xs) // 2])
    name_end = min(t[0][2] for t in nums_list)

    def head_col(w: Word) -> int:
        cx = (w.x0 + w.x1) / 2
        if cx < name_end:
            return 0
        return 1 + min(range(n_num), key=lambda k: abs(centers[k] - cx))

    header_cells: list[list[Word]] = [[] for _ in range(n_num + 1)]
    for w in header:
        header_cells[head_col(w)].append(w)

    def text(ws: list[Word]) -> str | None:
        if not ws:
            return None
        ws = sorted(ws, key=lambda w: ((w.top + w.bottom) / 2 // max(text_h * 0.7, 1), w.x0))
        return " ".join(w.text for w in ws)

    used = list(header) + used_all
    table = [[None] * (n_num - len(nums)) + [v for v, _, _, _ in nums] for _, nums in tails]
    keep_idx = [i for i, row in enumerate(table) if sum(v is not None for v in row) >= 2]      # пустые и обрывочные строки - не записи
    if len(keep_idx) < MIN_ROWS:
        return None
    tails = [tails[i] for i in keep_idx]
    rows = [rows[i] for i in keep_idx]
    table = [table[i] for i in keep_idx]
    roles = _roles(table)
    if roles is None:
        return None                                      # арифметика не сходится - это не таблица, оставляем сеточный разбор
    for row in table:
        row[roles[1]], row[roles[2]] = _fix_decimals(row[roles[0]], row[roles[1]], row[roles[2]])
    for row in table:                                    # количество не прочиталось или не сходится - берём сумма / цена, если делится нацело
        row[roles[0]] = _qty_by_sum(row[roles[0]], row[roles[1]], row[roles[2]])
    cols = [c for c in roles if c is not None]
    out: list[list[str | None]] = [["№", "Найменування", "Кількість", "Ціна", "Сума"]]
    for (name_words, _), vals, r in zip(tails, table, rows):
        cells = [_canonical(vals[k]) for k in roles]
        q, p, a = (to_float(c) for c in cells)
        holds = row_agrees(vals[roles[0]], vals[roles[1]], vals[roles[2]])
        if not holds and not name_words and r[2] is None:
            continue                                     # ни названия, ни номера, ни арифметики: это реквизиты или шапка, не запись
        out.append([r[2], text(name_words)] + cells)
    return out, used


_UNIT = re.compile(r"^[^\W\d_]{1,4}\.?$|^[|!/\\_.,:;\-]{1,2}$")
_THOUSANDS = re.compile(r"^\d{1,3}$")
_GROUP = re.compile(r"^\d{3}[.,]\d{1,2}$|^\d{3}$")


def _clean_num(t: str) -> str:
    return t.replace("'", "").replace("’", "").replace("`", "")


def _tail(words: list[Word]):
    """(слова названия, числа справа налево->слева направо). Число - (текст, x1, x0, слова)."""
    ws = sorted(words, key=lambda w: w.x0)
    nums: list[tuple[str, float, float, list[Word]]] = []
    i = len(ws) - 1
    while i >= 0:
        t = _clean_num(ws[i].text)
        if _NUMBER.match(t):
            group = [ws[i]]
            if (i > 0 and _GROUP.match(t) and _THOUSANDS.match(_clean_num(ws[i - 1].text))
                    and ws[i].x0 - ws[i - 1].x1 <= 0.6 * (ws[i].bottom - ws[i].top)):
                t = _clean_num(ws[i - 1].text) + t
                group = [ws[i - 1], ws[i]]
                i -= 1
            nums.append((t, group[-1].x1, group[0].x0, group))
        elif _UNIT.match(t) and len(t) <= 4:
            pass                                                         # единица измерения между числами (шт, пак) и мусор справа от них
        else:
            break
        i -= 1
    nums.reverse()
    used = {id(w) for _, _, _, g in nums for w in g}
    rest = [w for w in ws if id(w) not in used and (not nums or w.x0 < nums[0][2])]
    # убираем из хвоста единицы измерения, если они справа от названия
    return rest, [(v, x1, x0, g) for v, x1, x0, g in nums]


def _decimals(raw: str | None) -> int:
    """Сколько знаков после запятой напечатано в числе."""
    m = re.search(r"[.,](\d+)\s*$", _clean_num(raw or ""))
    return len(m.group(1)) if m else 0


def row_tolerance(q_raw: str | None, p_raw: str | None, a_raw: str | None, q: float, p: float, scale: float = 1.0) -> float:
    """Допустимая разница между количеством * ценой и суммой.

    Печатное число округлено до своего последнего знака, поэтому истинное лежит в пределах половины этого знака.
    В учётной системе цена или количество могут храниться точнее, чем напечатано: тогда
        |q*p - a| <= q * (полшага цены) + p * (полшага количества) + полшага суммы.
    Целое без дробной части считается точным (количество штук), у суммы шаг не меньше копейки."""
    dq = _decimals(q_raw)
    dp = _decimals(p_raw)
    da = max(_decimals(a_raw), 2)
    half_q = 0.5 * 10 ** -dq if dq else 0.0
    half_p = 0.5 * 10 ** -dp if dp else 0.0
    half_a = 0.5 * 10 ** -da / scale
    return abs(q) * half_p + abs(p) * half_q + half_a + 1e-6


def row_agrees(q_raw: str | None, p_raw: str | None, a_raw: str | None, scale: float = 1.0) -> bool:
    q, p, a = to_float(q_raw), to_float(p_raw), to_float(a_raw)
    if None in (q, p, a):
        return False
    return abs(q * p - a / scale) <= row_tolerance(q_raw, p_raw, a_raw, q, p, scale)


def to_float(v: str | None) -> float | None:
    if not v:
        return None
    t = _clean_num(v).replace(" ", "")
    if "," in t and "." in t:
        t = t.replace(",", "") if t.rfind(".") > t.rfind(",") else t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


MIN_CONSISTENT = 0.5


def _canonical(v: str | None) -> str | None:
    """Число в однозначной записи с точкой: «5000.000» и «0.600000» разбор документов иначе принимает за тысячи."""
    f = to_float(v)
    if f is None:
        return v
    return f"{f:.6f}".rstrip("0").rstrip(".")


def _qty_by_sum(qty: str | None, price: str | None, amount: str | None) -> str | None:
    q, p, a = to_float(qty), to_float(price), to_float(amount)
    if p is None or a is None or p <= 0 or a <= 0:
        return qty
    if q is not None and row_agrees(qty, price, amount):
        return qty
    ratio = a / p
    if abs(ratio - round(ratio)) <= 0.004 and round(ratio) >= 1:
        return str(int(round(ratio)))
    return qty


def _fix_decimals(qty: str | None, price: str | None, amount: str | None):
    """Модель потеряла десятичный разделитель: «803790» вместо «8037.90», «5700000» вместо «57.0000».
    Исправляем, только если арифметика строки после этого сходится."""
    q, p, a = to_float(qty), to_float(price), to_float(amount)
    if not (q and p and a) or row_agrees(qty, price, amount):
        return price, amount
    if not re.search(r"[.,]", amount or ""):
        for k in (10, 100, 1000):
            if row_agrees(qty, price, amount, scale=k):
                return price, f"{a / k:.2f}"
    if not re.search(r"[.,]", price or ""):
        cand = a / q
        for k in (10, 100, 1000, 10_000, 100_000, 1_000_000):
            if cand > 0 and abs(p / k - cand) <= 0.002 * cand:
                return f"{cand:.4f}".rstrip("0").rstrip("."), amount
    return price, amount


def _roles(table: list[list[str | None]]):
    """Какие три колонки - количество, цена и сумма: те, где количество * цена = сумма в большинстве строк."""
    n = len(table[0]) if table else 0
    if n < 2 or not table:
        return None
    vals = [[to_float(v) for v in row] for row in table]
    best, best_score = None, 0
    triples = [(i, j, k) for i in range(n) for j in range(n) for k in range(n) if len({i, j, k}) == 3 and i < k and j < k] if n >= 3 else []
    for i, j, k in triples:
        # сумма с потерянным разделителем («261682» вместо «2616.82») тоже подтверждает колонки: потом её исправит _fix_decimals
        ok = sum(1 for raw in table if any(row_agrees(raw[i], raw[j], raw[k], scale=d) for d in (1, 10, 100, 1000)))
        # количество часто не прочитано: тогда колонки проверяем по делимости суммы на цену
        div = sum(1 for r in vals if None not in (r[j], r[k]) and r[j] > 0 and abs(r[k] / r[j] - round(r[k] / r[j])) <= 0.004 and r[k] / r[j] >= 1)
        score = ok + 0.5 * div
        if score > best_score:
            best, best_score = (i, j, k), score
    if best is None or best_score < MIN_CONSISTENT * len(table):
        return None
    return best
