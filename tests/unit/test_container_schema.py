"""Контейнер drs.document: стандартная форма, все ключи на месте, схема в файле."""
import json

import pytest
from pydantic import ValidationError

from app.models import (DocumentClass, ExtractedDocument, ExtractedPage, ExtractedTable, Word)
from app.pipeline import parse_extracted
from scripts.export_schema import SCHEMA_PATH, build_schema, render


def _all_objects(node):
    if isinstance(node, dict):
        if "properties" in node:
            yield node
        for v in node.values():
            yield from _all_objects(v)
    elif isinstance(node, list):
        for v in node:
            yield from _all_objects(v)


def test_schema_file_matches_model():
    assert SCHEMA_PATH.read_text(encoding="utf-8") == render(), \
        "модель изменилась: python -m scripts.export_schema и закоммитьте schema/document.v1.schema.json"


def test_every_property_is_required():
    """Правило формы: ключи не пропадают, пустое — null или []."""
    for obj in _all_objects(build_schema()):
        assert set(obj["properties"]) == set(obj.get("required", [])), obj.get("title")


def test_empty_document_has_all_keys():
    doc = ExtractedDocument.build(DocumentClass.DIGITAL_PDF_INVOICE_LIKE, [ExtractedPage(page_number=1)])
    data = doc.to_json_dict()
    assert data == {
        "schema": "drs.document", "schema_version": "1.0",
        "source": {"file_class": "digital_pdf", "page_count": 1, "extractor": None},
        "pages": [{"page_number": 1, "tables": [], "text_lines": [], "words": []}],
    }


def test_json_roundtrip_by_standard_key():
    doc = ExtractedDocument.build(
        DocumentClass.DIGITAL_PDF_INVOICE_LIKE,
        [ExtractedPage(page_number=1, tables=[ExtractedTable(rows=[["№", None], ["1", "x"]])], text_lines=["a"],
                       words=[Word(text="a", x0=0, top=0, x1=1, bottom=1, page_number=1)])],
        extractor="pdfplumber")
    again = ExtractedDocument.model_validate(json.loads(json.dumps(doc.to_json_dict())))
    assert again == doc


def test_page_count_must_match():
    with pytest.raises(ValidationError):
        ExtractedDocument.model_validate({
            "schema": "drs.document", "schema_version": "1.0",
            "source": {"file_class": "unknown", "page_count": 2, "extractor": None},
            "pages": [{"page_number": 1, "tables": [], "text_lines": [], "words": []}]})


def test_container_without_words_is_parsed_from_lines_and_tables():
    """Excel/Word: координат нет — только строки текста и таблицы. Разбор тот же."""
    doc = ExtractedDocument.build(DocumentClass.OFFICE_DOCUMENT, [ExtractedPage(
        page_number=1,
        text_lines=["Видаткова накладна № 77 від 11.11.2026", "Постачальник: ТОВ Тест, код за ЄДРПОУ 12345678"],
        tables=[ExtractedTable(rows=[
            ["№", "Товар", "Кількість", "Од.", "Ціна", "Сума"],
            ["1", "Тестовий товар", "2", "шт", "10,00", "20,00"]])],
    )])
    r = parse_extracted(doc)
    assert r.kind.value == "delivery_note"
    assert (r.header.doc_number, r.header.doc_date) == ("77", "2026-11-11")
    assert [(l.raw_name, l.quantity, l.unit, l.amount) for l in r.lines] == [("Тестовий товар", 2.0, "шт", 20.0)]


def test_real_dump_has_exactly_the_schema_keys():
    """Схема не врёт: ключи реальной выдачи == properties схемы (для каждого вида объекта)."""
    doc = ExtractedDocument.build(
        DocumentClass.DIGITAL_PDF_INVOICE_LIKE,
        [ExtractedPage(page_number=1, tables=[ExtractedTable(rows=[["a"]])], lines=["x"],
                       words=[Word(text="x", x0=0, top=0, x1=1, bottom=1, page_number=1)])])
    data, defs = doc.to_json_dict(), build_schema()["$defs"]
    assert set(data) == set(build_schema()["properties"])
    assert set(data["source"]) == set(defs["ContainerSource"]["properties"])
    assert set(data["pages"][0]) == set(defs["ExtractedPage"]["properties"])
    assert set(data["pages"][0]["tables"][0]) == set(defs["ExtractedTable"]["properties"])
    assert set(data["pages"][0]["words"][0]) == set(defs["Word"]["properties"])


def test_example_document_is_valid_and_parses():
    from pathlib import Path
    example = Path(SCHEMA_PATH).with_name("example.document.json")
    doc = ExtractedDocument.model_validate(json.loads(example.read_text(encoding="utf-8")))
    assert doc.to_json_dict() == json.loads(example.read_text(encoding="utf-8"))
    r = parse_extracted(doc)
    assert [(l.raw_name, l.unit, l.amount) for l in r.lines] == [("Тестовый товар А", "кг", 1327.2)]
