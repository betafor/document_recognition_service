"""Автономная утилита нормализации чисел. Не зависит от остального пайплайна.

История правок (обе найдены на реальных данных):
  1. is_float() считал ЛЮБОЕ нечисловое слово числом (пустой результат
     очистки превращался в '0.0') — теперь None.
  2. Очистка выбрасывала все буквы из ЛЮБОГО места строки, поэтому
     название товара с цифрами ('... (0.6х100 м) ...') становилось числом
     6100.0. Теперь строка — число, только если ВСЯ она числовая, а вокруг
     числа допустимы лишь короткие хвосты/приставки (валюта, ед. изм.).
"""
import re

_LEAD = re.compile(r'^[^\d\-—−(]{0,8}')   # приставка: "грн ", "PLN "
_TAIL = re.compile(r'[^\d)]{0,8}$')       # хвост: " грн", " шт.", "%"
_CORE = re.compile(r'[-—−]?\s*\(?\s*\d[\d\s.,]*\)?')


class FloatUtils:
    @staticmethod
    def parse_float_str(text: str | None) -> str | None:
        if not text:
            return None

        core = _TAIL.sub('', _LEAD.sub('', text.strip()))
        if not _CORE.fullmatch(core):
            return None

        is_negative = core[0] in '-—−' or (core.startswith('(') and core.endswith(')'))
        text_clean = re.sub(r'[^\d.,]', '', core)

        last_dot, last_comma = text_clean.rfind('.'), text_clean.rfind(',')
        if last_dot == -1 and last_comma == -1:
            result = text_clean
        elif last_dot != -1 and last_comma != -1:
            if last_comma > last_dot:
                decimal_sep, thousand_sep = ',', '.'
            else:
                decimal_sep, thousand_sep = '.', ','
            result = text_clean.replace(thousand_sep, '').replace(decimal_sep, '.')
        else:
            sep = ',' if last_comma != -1 else '.'
            after = text_clean[text_clean.rfind(sep) + 1:]
            # Одиночная запятая — всегда десятичная («6,792 кг»): в укр/рос/польских документах
            # тысячи отделяют пробелом, запятой — никогда. Одиночная точка с тремя цифрами
            # («100.000») остаётся разделителем тысяч, как и раньше.
            if text_clean.count(sep) == 1 and (sep == ',' or len(after) in (1, 2)):
                result = text_clean.replace(sep, '.')
            else:
                result = text_clean.replace(sep, '')

        return f'-{result}' if is_negative else result

    @staticmethod
    def is_float(text: str | None) -> bool:
        result = FloatUtils.parse_float_str(text)
        if result is None:
            return False
        try:
            float(result)
            return True
        except ValueError:
            return False

    @staticmethod
    def detect_data_type(text: str | None) -> str:
        return "float" if FloatUtils.is_float(text) else "string"

    @staticmethod
    def get_list_word_is_float(words: list[str]) -> list[str]:
        return [w for w in words if FloatUtils.is_float(w)]
