"""Колонка «Код»/«Артикул» попадает в строку как article (синтетические данные, без реальных документов)."""
from app.models import ColumnRole, ParsedLine
from app.semantics import assemble_parsed_lines, dedupe_duplicate_lines

ROLES = {0: ColumnRole.LINE_NUMBER, 1: ColumnRole.ARTICLE_CODE, 2: ColumnRole.NOMENCLATURE,
         3: ColumnRole.QUANTITY, 4: ColumnRole.PRICE}


def test_article_is_taken_from_code_column():
    rows = [["№", "Код", "Товари", "Кількість", "Ціна"],
            ["1", "00688", "Тестовый товар А", "6", "72,61"],
            ["2", "C100-IT", "Тестовый товар Б", "18", "10,00"]]
    lines = assemble_parsed_lines(rows, 0, ROLES)
    assert [ln.article for ln in lines] == ["00688", "C100-IT"]


def test_article_is_none_without_code_column():
    roles = {0: ColumnRole.LINE_NUMBER, 1: ColumnRole.NOMENCLATURE, 2: ColumnRole.QUANTITY}
    rows = [["№", "Товари", "Кількість"], ["1", "Тестовый товар А", "6"]]
    assert assemble_parsed_lines(rows, 0, roles)[0].article is None


def test_article_survives_orphan_name_tail():
    lines = [ParsedLine(line_number=1, raw_name="Тестовый товар", article="00688", quantity=6.0, price=1.0, amount=6.0),
             ParsedLine(line_number=2, raw_name="продолжение названия")]   # хвост без чисел
    merged = dedupe_duplicate_lines(lines)
    assert len(merged) == 1
    assert merged[0].article == "00688" and merged[0].raw_name.endswith("продолжение названия")
