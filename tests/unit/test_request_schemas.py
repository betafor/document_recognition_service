"""Запросы клиента: drs.request и drs.nomenclature — модели, схемы в файлах, примеры, base64 из 1С."""
import base64
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routers import _decode_base64
from app.config import settings
from app.models import DocumentRequest, NomenclatureBulkImportRequest, NomenclatureItem
from scripts.export_schema import (NOMENCLATURE_SCHEMA_PATH, REQUEST_SCHEMA_PATH, render_nomenclature,
                                   render_request)


def _request(**over):
    body = {"schema": "drs.request", "schema_version": "1.0", "file": {"name": "a.pdf", "data_base64": "JVBERi0x"}}
    return {**body, **over}


def _nomenclature(items):
    return {"schema": "drs.nomenclature", "schema_version": "1.0", "items": items}


def test_schema_files_match_models():
    assert REQUEST_SCHEMA_PATH.read_text(encoding="utf-8") == render_request(), \
        "модель запроса изменилась: python -m scripts.export_schema и закоммитьте schema/request.v1.schema.json"
    assert NOMENCLATURE_SCHEMA_PATH.read_text(encoding="utf-8") == render_nomenclature(), \
        "модель номенклатуры изменилась: python -m scripts.export_schema и закоммитьте schema/nomenclature.v1.schema.json"


def test_schemas_are_english_only():
    for text in (render_request(), render_nomenclature()):
        assert not any("а" <= ch.lower() <= "я" or ch in "ёіїєґ" for ch in text)


def test_examples_are_valid():
    folder = REQUEST_SCHEMA_PATH.parent
    req = DocumentRequest.model_validate(json.loads((folder / "example.request.json").read_text(encoding="utf-8")))
    assert req.file.name == "invoice.pdf" and req.client_ref
    nom = NomenclatureBulkImportRequest.model_validate(
        json.loads((folder / "example.nomenclature.json").read_text(encoding="utf-8")))
    assert len(nom.items) == 2


def test_request_requires_schema_marker_and_file():
    assert DocumentRequest.model_validate(_request()).client_ref is None       # client_ref необязателен
    for bad in (_request(schema="drs.result"), _request(schema_version="2.0"),
                {k: v for k, v in _request().items() if k != "file"}, _request(file={"name": "a.pdf"})):
        with pytest.raises(ValidationError):
            DocumentRequest.model_validate(bad)
    assert DocumentRequest.model_validate(_request(schema_version="1.7"))        # любая 1.x принимается


def test_client_ref_length_is_limited():
    with pytest.raises(ValidationError):
        DocumentRequest.model_validate(_request(client_ref="x" * 201))


def test_nomenclature_item_is_cleaned():
    item = NomenclatureItem(item_guid=uuid4(), name="  Товар А  ", article="  ", unit=" кг ",
                            barcodes=["482", " 482 ", "", "483"])
    assert item.name == "Товар А" and item.article is None and item.unit == "кг"
    assert item.barcodes == ["482", "483"]
    assert item.print_name is None


def test_nomenclature_rejects_blank_name_bad_guid_and_wrong_schema():
    good = {"item_guid": str(uuid4()), "name": "Товар"}
    assert NomenclatureBulkImportRequest.model_validate(_nomenclature([good])).items[0].barcodes == []
    for bad in (_nomenclature([{**good, "name": "   "}]), _nomenclature([{**good, "item_guid": "abc"}]),
                {**_nomenclature([good]), "schema": "drs.request"}):
        with pytest.raises(ValidationError):
            NomenclatureBulkImportRequest.model_validate(bad)


def test_base64_from_1c_with_line_breaks_is_accepted():
    raw = bytes(range(256)) * 5
    encoded = base64.b64encode(raw).decode()
    with_breaks = "\r\n".join(encoded[i:i + 76] for i in range(0, len(encoded), 76))
    assert _decode_base64(with_breaks) == raw
    assert _decode_base64(encoded) == raw


def test_invalid_base64_is_422_and_oversize_is_413(monkeypatch):
    with pytest.raises(HTTPException) as bad:
        _decode_base64("это не base64!!")
    assert bad.value.status_code == 422
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 1)
    with pytest.raises(HTTPException) as big:
        _decode_base64("A" * (1024 * 1024 * 2))
    assert big.value.status_code == 413
