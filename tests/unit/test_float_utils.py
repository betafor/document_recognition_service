import pytest

from app.utils.float_utils import FloatUtils

NUMBERS = [
    ("16 185,00", "16185.00"),
    ("134,50", "134.50"),
    ("1,234.56", "1234.56"),
    ("1.234,56", "1234.56"),
    ("1,234,567", "1234567"),
    ("100.000", "100000"),
    ("12.5", "12.5"),
    ("-134,50", "-134.50"),
    ("(134,50)", "-134.50"),
    ("1 234,56 грн", "1234.56"),
    ("0", "0"),
    ("0,00", "0.00"),
    ("2009", "2009"),
    ("6,792", "6.792"),
    ("0,950", "0.950"),
]

NOT_NUMBERS = [
    "", None, "Сума", "шт", "-", "—", "Без ПДВ",
    # РЕГРЕССИЯ: названия товаров с цифрами раньше становились числами (6100.0)
    'Простирадло в рулоні "Лайт" (0.6х100 м), бірюзовий',
    "Халат СТЕРИЛЬНИЙ СМС одноразовий 25-30г/м2, з манжетом(110см)",
    "Вид. накладна №975 від 17.09.26",
]


@pytest.mark.parametrize("text,expected", NUMBERS)
def test_numbers(text, expected):
    assert FloatUtils.parse_float_str(text) == expected


@pytest.mark.parametrize("text", NOT_NUMBERS)
def test_not_numbers(text):
    assert FloatUtils.parse_float_str(text) is None
    assert FloatUtils.is_float(text) is False
