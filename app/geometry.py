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


def extract_table_and_header_words(page, page_number: int) -> tuple[list[list[str | None]], list[Word]]:
    """
    Возвращает (текстовые строки ХОРОШИХ рядов таблицы, слова вне таблицы).

    Хороший ряд — плотность непустых ячеек >= ROW_DENSITY_THRESHOLD;
    мусорные ряды (НФ-727: 1 ячейка из 10 со всем текстом шапки) исключаются
    и из таблицы, и из вычитания — их слова остаются в "вне таблицы".
    Текст ячеек — только через extract_table_text (x_tolerance).
    """
    all_words = page.extract_words(x_tolerance=RECOMMENDED_X_TOLERANCE)

    def _norm(w) -> Word:
        return Word(text=w["text"], x0=w["x0"], top=w["top"], x1=w["x1"],
                    bottom=w["bottom"], page_number=page_number)

    tables = page.find_tables()
    if not tables:
        return [], [_norm(w) for w in all_words]

    table = tables[0]  # TODO: несколько таблиц на странице (ТТН стр.0 даёт 4)
    raw_rows = extract_table_text(table)

    def _is_dense(row) -> bool:
        return bool(row.cells) and sum(1 for c in row.cells if c) / len(row.cells) >= ROW_DENSITY_THRESHOLD

    good = [(row, text) for row, text in zip(table.rows, raw_rows) if _is_dense(row)]
    boxes = [cell for row, _ in good for cell in row.cells if cell]

    def _in_any_cell(w) -> bool:
        return any(
            w["x0"] >= x0 - 1 and w["x1"] <= x1 + 1 and w["top"] >= top - 1 and w["bottom"] <= bottom + 1
            for (x0, top, x1, bottom) in boxes
        )

    leftover = [_norm(w) for w in all_words if not _in_any_cell(w)]
    return [text for _, text in good], leftover
