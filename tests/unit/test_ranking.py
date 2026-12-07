from uuid import uuid4

from app.normalize import normalize_name as n
from app.ranking import numbers_of, rank_candidates, stems_of


def _top(query, names):
    cands = [(uuid4(), n(x), 0.2) for x in names]
    ranked = rank_candidates(n(query), cands, 3)
    return [names[[c[0] for c in cands].index(g)] for g, _ in ranked]


def test_sizes_in_different_notation_are_equal():
    assert numbers_of("30х60 мм №100") >= {"30", "60", "100"}
    assert numbers_of("(60*30мм)(100шт/уп)") == {"60", "30", "100"}


def test_stems_match_word_forms():
    assert stems_of("спиртовим розчином") & stems_of("спиртова")


def test_long_supplier_name_finds_short_client_name():
    top = _top("Серветка «ВОЛЕС» із нетканого матеріалу просочена 70% ізопропіловим спиртовим розчином, 30х60 мм №100",
               ["Серветка спиртова ВОЛЕС (56*65мм)(100шт/уп)", "Серветка спиртова ВОЛЕС (60*30мм)(100шт/уп)"])
    assert top[0] == "Серветка спиртова ВОЛЕС (60*30мм)(100шт/уп)"


def test_size_decides_between_similar_names():
    names = ["Пластир медичний Волес котушковий (нетканна основа) 5м*2см",
             "Пластир медичний Волес котушковий (нетканна основа) 5м*5см"]
    assert _top('Пластир медичний "ВОЛЕС" 2смх5м на нетканій основі', names)[0] == names[0]
    assert _top('Пластир медичний "ВОЛЕС" 5смх5м на нетканій основі', names)[0] == names[1]


def test_unrelated_is_rejected():
    assert _top("Серветка ВОЛЕС 30х60", ["Бинт марлевий стерильний 5м*10см"]) == []
