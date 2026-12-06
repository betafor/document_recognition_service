"""Исправления после OCR: только то, что подтверждается арифметикой или словарём."""
from app.models import ParsedLine
from app.ocr_repair import repair_line_numbers, repair_lines, snap_header_cell

KW = {"кіл-сть", "кількість", "ціна", "сума", "товар", "ставка", "пдв"}


def line(q, p, a):
    return ParsedLine(line_number=1, raw_name="Тест", quantity=q, price=p, amount=a)


def test_header_close_to_known_word_is_snapped():
    assert snap_header_cell("Юл-сть", KW) == "Кіл-сть"
    assert snap_header_cell("Кількість", KW) == "Кількість"           # уже верно
    assert snap_header_cell("Ціна без ПДВ", KW) == "Ціна без ПДВ"     # содержит известное слово
    assert snap_header_cell("ZZZZZZ", KW) == "ZZZZZZ"                  # непохоже ни на что
    assert snap_header_cell(None, KW) is None


def test_lost_decimal_comma_in_price_is_restored():
    ln = line(1.0, 541.0, 5.41)
    assert repair_line_numbers(ln) and ln.price == 5.41
    ln = line(3.0, 4500.0, 135.0)
    assert repair_line_numbers(ln) and ln.price == 45.0


def test_lost_decimal_comma_in_quantity_or_amount():
    ln = line(130000.0, 124.5, 16185.0)
    assert repair_line_numbers(ln) and ln.quantity == 130.0
    ln = line(3.0, 98.0, 29400.0)
    assert repair_line_numbers(ln) and ln.amount == 294.0


def test_ambiguous_repair_is_not_applied():
    ln = line(10.0, 7500.0, 750.0)              # 0,1 шт по 7500 или 10 шт по 75: арифметика не решает
    assert not repair_line_numbers(ln) and (ln.quantity, ln.price) == (10.0, 7500.0)
    ln = line(130000.0, 200.0, 26000.0)         # делится и количество, и цена: непонятно, что испорчено
    assert not repair_line_numbers(ln) and (ln.quantity, ln.price) == (130000.0, 200.0)


def test_consistent_or_unfixable_lines_are_left_alone():
    ok = line(2.0, 10.0, 20.0)
    assert not repair_line_numbers(ok) and (ok.quantity, ok.price, ok.amount) == (2.0, 10.0, 20.0)
    discount = line(2.0, 10.0, 18.0)            # скидка законно ломает равенство, угадывать нельзя
    assert not repair_line_numbers(discount) and discount.amount == 18.0
    assert not repair_line_numbers(line(None, 10.0, 20.0))
    assert repair_lines([ok, discount, line(1.0, 541.0, 5.41)]) == 1
