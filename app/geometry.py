"""Этап 2 пайплайна — ПЕРЕРАБОТАНО по итогам эксперимента на НФ-727.

Порядок операций (проверен эмпирически, не выдуман заранее):
  1. Вынимаем таблицы через pdfplumber.find_tables() — НЕ извлечение
     слов вручную. Валидировано: корректно даёт правильные колонки
     на накладной №2482, акте №77, НФ-727, ТТН №284.
  2. Из таблиц вынимаем адреса (bbox) слов — НО только из "хороших"
     строк (высокая плотность непустых ячеек). НФ-727 показал: первая
     строка таблицы может быть мусорной (1 ячейка из 10, содержит ВЕСЬ
     текст шапки одним блоком) — pdfplumber создаёт её, когда над
     реальной структурой таблицы нет линий сетки. Мусорные строки
     ИСКЛЮЧАЮТСЯ из вычитания.
  3. Вынимаем слова со всего текста (extract_words, как раньше).
  4. Удаляем из слов все адреса, попавшие в ячейки хороших строк —
     оставшееся ("вне таблицы") корректно даёт текст шапки/футера,
     включая содержимое мусорной строки (Постачальник/Покупець и т.д.),
     ПРОВЕРЕНО на НФ-727: 76 слов шапки восстановлены полностью.
  5. Оставшиеся слова кластеризуются в строки (уже готовый алгоритм).
  6. Ячейки хороших строк таблицы очищаются (склейка многострочного
     текста, парсинг чисел через FloatUtils) — на Этапе "семантика".
  7. Классификация строк таблицы (заголовок/легенда/футер) — тоже
     Этап "семантика", теперь на уже правильно вычлененных ячейках,
     а не на сырых кластеризованных строках.
"""
from __future__ import annotations

import statistics
from collections import Counter

from app.models import Word

RECOMMENDED_X_TOLERANCE = 1.5
MIN_TOLERANCE = 1.0
MAX_TOLERANCE = 20.0
DEFAULT_TOLERANCE = 4.0
HEIGHT_TO_TOLERANCE_RATIO = 0.35

# Порог плотности для отличения "настоящей" строки таблицы от мусорной.
# Проверено: накладна №2482/акт №77 — 100% строк плотные с самого начала
# (эти генераторы рисуют полную рамку, включая заголовок); НФ-727 —
# первая строка 1/10 (явный мусор), остальные 8-9/10; ТТН — заголовочная
# секция 1/12 (чистая, просто короткий текст), данные 12/12 (сетка
# нарисована полностью, включая легитимно пустые поля).
ROW_DENSITY_THRESHOLD = 0.6


def extract_words_normalized(page, page_number: int) -> list[Word]:
    raw_words = page.extract_words(x_tolerance=RECOMMENDED_X_TOLERANCE)
    return [
        Word(text=w["text"], x0=w["x0"], top=w["top"], x1=w["x1"], bottom=w["bottom"], page_number=page_number)
        for w in raw_words
    ]


def extract_table_text(table) -> list[list[str | None]]:
    """
    Единственное место в проекте, где допустимо вызывать table.extract().
    БЕЗ x_tolerance=RECOMMENDED_X_TOLERANCE здесь тихо возвращается САМЫЙ
    ПЕРВЫЙ баг этого проекта: слова внутри ячейки склеиваются без
    пробелов ("Простирадловрулоні" вместо "Простирадло в рулоні"),
    потому что table.extract() использует СВОИ настройки текста,
    отдельные от extract_words() — найдено при переходе на
    find_tables() как основной источник табличных данных.
    """
    return table.extract(x_tolerance=RECOMMENDED_X_TOLERANCE)


def join_cell_tokens(tokens: list[Word]) -> str:
    ordered = sorted(tokens, key=lambda t: (round(t.top, 1), t.x0))
    return " ".join(t.text for t in ordered)


def _clamp(value: float) -> float:
    return max(MIN_TOLERANCE, min(value, MAX_TOLERANCE))


def calculate_global_tolerance(words: list[Word]) -> float:
    heights = [w.bottom - w.top for w in words if w.text.strip()]
    if not heights:
        return DEFAULT_TOLERANCE
    return _clamp(statistics.median(heights) * HEIGHT_TO_TOLERANCE_RATIO)


def cluster_words_into_lines(words: list[Word]) -> list[list[Word]]:
    """Используется теперь ТОЛЬКО для текста ВНЕ таблицы (шапка/футер) —
    для самой таблицы структуру даёт pdfplumber.find_tables()."""
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: w.top)
    tolerance = calculate_global_tolerance(words)
    lines: list[list[Word]] = [[sorted_words[0]]]
    for word in sorted_words[1:]:
        if abs(word.top - lines[-1][-1].top) <= tolerance:
            lines[-1].append(word)
        else:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda w: w.x0)
    return lines


def _in_boxes(w, boxes) -> bool:
    return any(
        w["x0"] >= x0 - 1 and w["x1"] <= x1 + 1 and w["top"] >= top - 1 and w["bottom"] <= bottom + 1
        for (x0, top, x1, bottom) in boxes
    )


def _collapse_fine_grid(table, raw_rows, all_words):
    """Запасной путь для таблиц с мелкой сеткой (32-34 технические колонки на
    ~8 настоящих; генераторы 1С-печатных форм, найдено на пачке поставщиков).

    Признак: строки с данными состоят из 3+ ячеек, но это меньше 60% сетки
    (ячейки настоящих колонок «растянуты» на несколько технических), поэтому
    фильтр плотности выбросил бы их все. А строки шапки, наоборот, содержат ВСЕ
    технические ячейки, и текст заголовка рассыпан по осколкам («Ц»|«іна»|«бе»|«з»).

    Делаем так: логические колонки берём из самой частой «подписи» разреженных
    строк (набор x0 их ячеек), текст строк с данными — из этих ячеек, а заголовок
    собираем заново из слов страницы, относя каждое слово к ближайшей колонке по
    горизонтали. Возвращает (строки текста: шапка + данные, рамки ячеек) или None,
    если такой структуры нет — тогда остаётся обычное поведение.
    """
    rows = table.rows
    if len(rows) < 2:
        return None
    width = max(len(r.cells) for r in rows)
    signatures = [tuple(round(c[0]) for c in r.cells if c) for r in rows]
    sparse = Counter(sig for sig in signatures if 3 <= len(sig) < width * ROW_DENSITY_THRESHOLD)
    if not sparse:
        return None
    pattern, repeats = sparse.most_common(1)[0]

    data_idx = [i for i, sig in enumerate(signatures) if sig == pattern]
    first = data_idx[0]
    columns = [(c[0], c[2]) for c in rows[first].cells if c]            # (x0, x1) логических колонок
    data_text = [[raw_rows[i][j] for j, c in enumerate(rows[i].cells) if c] for i in data_idx]

    band = [r for r in rows[:first] if sum(1 for c in r.cells if c) >= width * ROW_DENSITY_THRESHOLD]
    if repeats < 2 and not band:       # одна строка данных допустима только под настоящей шапкой (документы на одну услугу)
        return None
    boxes = [c for i in data_idx for c in rows[i].cells if c]
    out_rows = data_text
    if band:
        cells = [c for r in band for c in r.cells if c]
        boxes += cells
        top = min(c[1] for c in cells)
        bottom = max(c[3] for c in cells)
        left, right = min(c[0] for c in cells), max(c[2] for c in cells)

        def column_of(w) -> int:
            """Слово заголовка относим к колонке, в которой оно НАЧИНАЕТСЯ: так заголовок,
            нарисованный одной ячейкой на две колонки («Кількість (пакувань)» над количеством
            и единицей), делится по словам, а не уезжает целиком в одну колонку. Слово вне
            всех колонок — к ближайшей по центру."""
            for k, (lo, hi) in enumerate(columns):
                if lo - 1 <= w["x0"] < hi:
                    return k
            cx = (w["x0"] + w["x1"]) / 2
            return min(range(len(columns)), key=lambda k: min(abs(cx - columns[k][0]), abs(cx - columns[k][1])))

        buckets: list[list] = [[] for _ in columns]
        for w in all_words:
            cx = (w["x0"] + w["x1"]) / 2
            if w["top"] >= top - 1 and w["bottom"] <= bottom + 1 and left - 1 <= cx <= right + 1:
                buckets[column_of(w)].append(w)
        header = [" ".join(w["text"] for w in sorted(b, key=lambda w: (round(w["top"], 1), w["x0"]))) or None
                  for b in buckets]
        out_rows = [header] + data_text
    return out_rows, boxes


def _table_rows_and_boxes(table, all_words) -> tuple[list[list[str | None]], list]:
    """Одна таблица -> (текстовые строки ХОРОШИХ рядов, рамки их ячеек для вычитания слов)."""
    raw_rows = extract_table_text(table)

    def _is_dense(row) -> bool:
        return bool(row.cells) and sum(1 for c in row.cells if c) / len(row.cells) >= ROW_DENSITY_THRESHOLD

    good = [(row, text) for row, text in zip(table.rows, raw_rows) if _is_dense(row)]
    boxes = [cell for row, _ in good for cell in row.cells if cell]

    if len(good) < 3:        # одни осколки шапки: возможно, мелкая сетка (см. _collapse_fine_grid)
        collapsed = _collapse_fine_grid(table, raw_rows, all_words)
        if collapsed is not None:
            return collapsed
    return [text for _, text in good], boxes


def extract_page_tables(page, page_number: int):
    """Страница -> (строки ПЕРВОЙ таблицы, слова вне неё, строки остальных таблиц).

    Первая таблица — как и раньше (на ней построены все контрольные документы). Остальные
    таблицы страницы отдаём отдельно: у счёта на оплату первой идёт таблица с банковскими
    реквизитами, а товарная — второй; какая из таблиц товарная, решает разбор по шапке
    («Товары / Кол-во / Цена / Сумма»), а не геометрия: она слепа к смыслу."""
    all_words = page.extract_words(x_tolerance=RECOMMENDED_X_TOLERANCE)

    def _norm(w) -> Word:
        return Word(text=w["text"], x0=w["x0"], top=w["top"], x1=w["x1"],
                    bottom=w["bottom"], page_number=page_number)

    tables = page.find_tables()
    if not tables:
        return [], [_norm(w) for w in all_words], []

    rows, boxes = _table_rows_and_boxes(tables[0], all_words)
    alt = []
    for extra in tables[1:]:
        alt_rows, _ = _table_rows_and_boxes(extra, all_words)
        if alt_rows:
            alt.append(alt_rows)
    return rows, [_norm(w) for w in all_words if not _in_boxes(w, boxes)], alt


def extract_table_and_header_words(page, page_number: int) -> tuple[list[list[str | None]], list[Word]]:
    """
    Возвращает (текстовые строки ХОРОШИХ рядов первой таблицы, слова вне таблицы).

    Хороший ряд — плотность непустых ячеек >= ROW_DENSITY_THRESHOLD;
    мусорные ряды (НФ-727: 1 ячейка из 10 со всем текстом шапки) исключаются
    и из таблицы, и из вычитания — их слова остаются в "вне таблицы".
    Текст ячеек — только через extract_table_text (x_tolerance).
    Прочие таблицы страницы: extract_page_tables.
    """
    rows, leftover, _ = extract_page_tables(page, page_number)
    return rows, leftover
