"""Результат drs.result: стандартная форма, все ключи на месте, схема в файле."""
import json
from datetime import datetime, timezone
from uuid import uuid4

from app.models import (DocumentHeader, DocumentKind, MatchStatus, RecognizedIdentifier, ReceiptResponse,
                        ResultRow, TaskStatus, TaskStatusResponse, build_result)
from scripts.export_schema import RESULT_SCHEMA_PATH, build_result_schema, render_result


def _objects(node):
    if isinstance(node, dict):
        if "properties" in node:
            yield node
        for v in node.values():
            yield from _objects(v)
    elif isinstance(node, list):
        for v in node:
            yield from _objects(v)


def _result(rows=None, header=None):
    return build_result(
        "db-1", TaskStatus.SUCCESS_WITH_GAPS, DocumentKind.NAKLADNA,
        header or DocumentHeader(doc_number="77", doc_date="2026-11-11", raw_seller_name=None,
                                 recognized_identifiers=[RecognizedIdentifier(type="EDRPOU", value="12345678",
                                                                              context="код за ЄДРПОУ 12345678")]),
        rows if rows is not None else [ResultRow(row_number=1, raw_name="Тестовий товар", unit_code=None,
                                                 vat_rate=None, match_status=MatchStatus.NEW_ITEM,
                                                 item_guid=None, confidence=0.0)],
        datetime(2026, 11, 11, 12, 0, tzinfo=timezone.utc))


def test_schema_file_matches_model():
    assert RESULT_SCHEMA_PATH.read_text(encoding="utf-8") == render_result(), \
        "модель изменилась: python -m scripts.export_schema и закоммитьте schema/result.v1.schema.json"


def test_schema_is_english_and_every_property_required():
    schema = build_result_schema()
    text = json.dumps(schema, ensure_ascii=False)
    assert not any("а" <= ch.lower() <= "я" or ch in "ёіїєґ" for ch in text), "в схеме только английский"
    for obj in _objects(schema):
        assert set(obj["properties"]) == set(obj["required"]), obj.get("title")


def test_result_has_all_keys_with_nulls_present():
    data = _result().to_json_dict()
    assert list(data) == ["schema", "schema_version", "meta", "document", "goods_rows"]
    assert data["schema"] == "drs.result" and data["schema_version"] == "1.0"
    assert data["document"] == {
        "kind": "delivery_note", "number": "77", "date": "2026-11-11", "seller_name": None,
        "buyer_name": None, "prices_include_vat": None,
        "total_without_vat": None, "vat_amount": None, "total_with_vat": None,
        "identifiers": [{"type": "EDRPOU", "value": "12345678", "source_text": "код за ЄДРПОУ 12345678"}]}
    row = data["goods_rows"][0]
    assert set(row) == set(build_result_schema()["$defs"]["ResultRow"]["properties"])
    assert (row["item_guid"], row["quantity"], row["suggested_item_guids"], row["confidence"]) == (None, None, [], 0.0)


def test_empty_goods_rows_and_identifiers_stay_as_empty_lists():
    data = _result(rows=[], header=DocumentHeader(doc_number=None, doc_date=None, raw_seller_name=None)).to_json_dict()
    assert data["goods_rows"] == [] and data["document"]["identifiers"] == []
    assert data["document"]["number"] is None


def test_api_responses_keep_all_keys():
    assert ReceiptResponse(applied=1, skipped=0).model_dump(mode="json") == {
        "applied": 1, "skipped": 0, "duplicate": False, "rejected_row_ids": []}
    pending = TaskStatusResponse(task_id=uuid4(), status=TaskStatus.ACCEPTED, error_message=None, result=None)
    assert set(pending.model_dump(mode="json")) == {"task_id", "status", "error_message", "result"}


def test_example_result_is_valid_and_complete():
    from pathlib import Path
    from app.models import DocumentResult
    text = Path(RESULT_SCHEMA_PATH).with_name("example.result.json").read_text(encoding="utf-8")
    result = DocumentResult.model_validate(json.loads(text))
    assert result.to_json_dict() == json.loads(text)
    assert [r.match_status for r in result.goods_rows] == [MatchStatus.EXACT_MATCH, MatchStatus.NEW_ITEM]
