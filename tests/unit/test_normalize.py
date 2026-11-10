import pytest

from app.normalize import normalize_name


@pytest.mark.parametrize("a, b", [
    ('Простирадло в рулоні «Лайт»', 'простирадло в рулоні "лайт"'),
    ("  Рис   басматі\t0,5 кг ", "рис басматі 0,5 кг"),
    ("Кукурудзяна ЇЖА", "кукурудзяна їжа"),
    ("Пшоно ʼПремʼя", "пшоно 'прем'я"),            # апострофы к одному виду
    ("Труба 20х20х2 – чорна", "труба 20х20х2 - чорна"),
    ("Мёд липовый", "мед липовый"),                  # ё -> е
])
def test_normalize_basic(a, b):
    assert normalize_name(a) == b


def test_latin_lookalikes_inside_cyrillic_word_are_fixed():
    # "Рис" с латинской "c" и "Басмaтi" с латинскими "a" и "i" должны совпасть с чистой кириллицей
    assert normalize_name("Рис") == normalize_name("Рис".replace("с", "c"))
    assert normalize_name("Басмaтi") == normalize_name("Басматі")


def test_pure_latin_words_and_numbers_are_untouched():
    assert normalize_name("Cable KVVGE 4x1,5") == "cable kvvge 4x1,5"
    assert normalize_name("Рис 0,5 кг") != normalize_name("Рис 0,9 кг")     # числа различают товары


def test_same_name_different_look_gives_same_key():
    assert normalize_name('Рис "Басматі" 0,5') == normalize_name("РИС «БАСМАТІ»  0,5")
