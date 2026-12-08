from app.imaging.word_table import _qty_by_sum, _roles, _tail, to_float
from app.models import Word


def _w(text, x0, top=10.0, x1=None):
    return Word(text=text, x0=x0, x1=x1 if x1 is not None else x0 + 6 * len(text), top=top, bottom=top + 8, page_number=1, confidence=0.9)


def test_to_float():
    assert to_float("10999.92") == 10999.92
    assert to_float("1 051,70") == 1051.70
    assert to_float("x") is None


def test_qty_by_sum_repairs_misread_and_missing():
    assert _qty_by_sum("42", "916,66", "10999.92") == "12"
    assert _qty_by_sum(None, "179,40", "4305,60") == "24"
    assert _qty_by_sum("16", "302.90", "4846.40") == "16"
    assert _qty_by_sum("5", "10", "53") == "5"          # не делится нацело - не трогаем


def test_roles_by_arithmetic():
    table = [["12", "10", "120"], ["2", "5", "10"], [None, "3", "9"], ["4", "7", "28"]]
    assert _roles(table) == (0, 1, 2)
    assert _roles([["1", "2", "9"], ["3", "4", "99"], ["5", "6", "7"]]) is None


def test_tail_reads_numbers_from_right_and_joins_thousands():
    ws = [_w("Товар", 10), _w("12", 100), _w("шт", 125), _w("916,66", 150), _w("10", 200, x1=212), _w("999.92", 214)]
    rest, nums = _tail(ws)
    assert [n[0] for n in nums] == ["12", "916,66", "10999.92"]
    assert [w.text for w in rest] == ["Товар"]


def test_fix_decimals_only_when_arithmetic_agrees():
    from app.imaging.word_table import _fix_decimals
    assert _fix_decimals("28", "93.458", "261682") == ("93.458", "2616.82")
    assert _fix_decimals("100", "5700000", "5700.00")[0] == "57"
    assert _fix_decimals("5", "10", "53") == ("10", "53")


def test_row_tolerance_follows_printed_precision():
    from app.imaging.word_table import row_agrees
    # цена напечатана с 2 знаками, в учётной системе 93.458: расхождение 0.06 допустимо
    assert row_agrees("28", "93.46", "2616.82")
    # а ошибка в одну цифру суммы - нет
    assert not row_agrees("28", "93.46", "2716.82")
    # точная цена (3 знака) такого допуска не даёт
    assert not row_agrees("28", "93.458", "2616.90")
    assert row_agrees("12", "916.66", "10999.92")
    # количество с дробной частью напечатано округлённо
    assert row_agrees("0.33", "100.00", "33.33")
