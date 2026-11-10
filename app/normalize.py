"""Нормализация названия строки -> ключ подтверждённой связки (name_norm).

Намеренно ПРОСТАЯ: регистр, пробелы, кавычки, апострофы, тире, ё, и смесь
латиницы с кириллицей внутри одного слова (частая грязь в реальных данных:
латинская "a"/"o"/"p" в кириллическом слове). Морфологию и лемматизацию НЕ
применяем: они теряют граммовки, марки и размеры, а именно они различают товары."""
from __future__ import annotations

import re
import unicodedata

_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'", "`": "'", "´": "'", "′": "'"})
_QUOTES = str.maketrans({"«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "‟": '"', "‘": "'"})
_DASHES = str.maketrans({"–": "-", "—": "-", "−": "-", "‑": "-"})

# Визуально неразличимые буквы. Латиница -> кириллица (и обратно) в смешанных словах.
_LAT2CYR = dict(zip("aceopxykmthb", "асеорхукмтнв")) | {"i": "і"}
_CYR2LAT = {v: k for k, v in _LAT2CYR.items()}

_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*|\d+|[^\w\s]", re.UNICODE)
_HAS_CYR = re.compile(r"[а-яіїєґ]")
_HAS_LAT = re.compile(r"[a-z]")


def _fix_mixed_script(word: str) -> str:
    cyr, lat = len(_HAS_CYR.findall(word)), len(_HAS_LAT.findall(word))
    if not (cyr and lat):
        return word
    table = _LAT2CYR if cyr >= lat else _CYR2LAT
    return "".join(table.get(ch, ch) for ch in word)


def normalize_name(raw: str) -> str:
    s = unicodedata.normalize("NFKC", raw).casefold()
    s = s.replace("ё", "е").translate(_APOSTROPHES).translate(_QUOTES).translate(_DASHES)
    # исправляем только слова из букв; числа, размеры и знаки остаются как есть
    s = re.sub(r"[^\W\d_]+(?:'[^\W\d_]+)*", lambda m: _fix_mixed_script(m.group(0)), s)
    return " ".join(s.split())
