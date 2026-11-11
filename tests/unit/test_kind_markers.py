"""Вид документа по словам заголовка: приходные/прибуткові — тоже накладная (пачка поставщиков)."""
import pytest

from app.models import DocumentKind, Word
from app.patterns.document_kind_patterns import KIND_MARKERS, MIN_MATCHES
from app.semantics import DocumentKindClassifier


def _kind(text: str) -> DocumentKind:
    words = [Word(text=t, x0=i, top=0, x1=i + 1, bottom=1, page_number=0) for i, t in enumerate(text.split())]
    return DocumentKindClassifier().classify(words, KIND_MARKERS, MIN_MATCHES)


@pytest.mark.parametrize("text, expected", [
    ("Прибуткова накладна № 2575 від 28 жовтня 2026 р.", DocumentKind.NAKLADNA),
    ("Прибуткова накладна № 1835 Розпорядження: Надходження товарів", DocumentKind.NAKLADNA),
    ("Приходная накладная (с расходами) № НФ-2701 від 09.11.2026", DocumentKind.NAKLADNA),
    ("Видаткова накладна № 13 від 3 січня 2022 р.", DocumentKind.NAKLADNA),
    ("Товарно-транспортна накладна № 284", DocumentKind.TTN),
    ("Акт здачі-приймання робіт № 77", DocumentKind.ACT),
    ("Рахунок на оплату № 8632", DocumentKind.RAKHUNOK),
])
def test_kind_by_title(text, expected):
    assert _kind(text) == expected
