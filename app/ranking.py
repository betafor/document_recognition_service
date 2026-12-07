"""Ранжирование кандидатов номенклатуры для строки документа (чистая функция, без базы).

pg_trgm находит позиции с похожими буквами, но у длинных названий поставщика («Серветка «ВОЛЕС» із нетканого
матеріалу просочена 70% ізопропіловим спиртовим розчином, 30х60 мм №100») сходство с коротким названием клиента
(«Серветка спиртова ВОЛЕС (60*30мм)(100шт/уп)») низкое, а названия, различающиеся только размером («2смх5м» и
«5смх5м»), наоборот почти не различаются. Здесь кандидаты переоцениваются по смыслу:
  * слова — по основам (первые STEM_LEN букв: «спиртовим» ~ «спиртова»), доля общих от меньшего набора;
  * числа и размеры — как множество («30х60» = «60*30»), доля общих от объединения.
Статус результата остаётся Suspicious: нечёткое совпадение ExactMatch не становится никогда."""
from __future__ import annotations

import re
from uuid import UUID

STEM_LEN = 5
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
_STOP = {"для", "при", "або", "что", "под", "без", "про"}

# Вес составляющих итоговой оценки и порог принятия «нового» кандидата (старый критерий pg_trgm сохранён).
W_TRIGRAM, W_WORDS, W_NUMBERS = 0.30, 0.35, 0.35
MIN_SCORE_NEW = 0.45
MIN_WORD_OVERLAP_NEW = 0.5
TRIGRAM_ACCEPT = 0.30


def numbers_of(name: str) -> set[str]:
    out = set()
    for m in _NUMBER.findall(name):
        value = m.replace(",", ".")
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        out.add(value.lstrip("0") or "0")
    return out


def stems_of(name: str) -> set[str]:
    return {w[:STEM_LEN] for w in _WORD.findall(name) if w not in _STOP}


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.5                  # чисел нет ни там, ни там: числа ничего не говорят
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def candidate_score(query: str, candidate: str, trigram: float) -> tuple[float, float]:
    """Итоговая оценка и доля общих слов (по основам)."""
    words = _overlap(stems_of(query), stems_of(candidate))
    numbers = _jaccard(numbers_of(query), numbers_of(candidate))
    return W_TRIGRAM * trigram + W_WORDS * words + W_NUMBERS * numbers, words


def rank_candidates(query: str, candidates: list[tuple[UUID, str, float]], limit: int) -> list[tuple[UUID, float]]:
    """candidates: (item_guid, name_norm, сходство pg_trgm). Результат: лучшие первыми, не более limit.
    Принимается кандидат, который проходил по старому критерию (сходство ≥ 0.30) или по новому
    (достаточно общих слов и общая оценка не ниже порога)."""
    scored = []
    for guid, name, trigram in candidates:
        score, words = candidate_score(query, name, trigram)
        if trigram >= TRIGRAM_ACCEPT or (words >= MIN_WORD_OVERLAP_NEW and score >= MIN_SCORE_NEW):
            scored.append((guid, round(score, 2)))
    scored.sort(key=lambda t: (-t[1], str(t[0])))
    return scored[:limit]
