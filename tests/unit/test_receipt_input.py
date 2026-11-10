"""Вход квитанции строгий: склеенный/обрезанный УИД не должен доходить до связок."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.models import DocumentReceiptRequest


def _body(**row):
    return {"document_key": "K", "rows": [{"row_id": str(uuid4()), **row}]}


def test_valid_guid_passes():
    DocumentReceiptRequest.model_validate(_body(item_guid=str(uuid4())))


@pytest.mark.parametrize("bad", [
    lambda: str(uuid4()) + str(uuid4()),        # два УИД слиплись (быстрый сканер)
    lambda: str(uuid4())[:-1],                  # обрезан
    lambda: str(uuid4()) + "\n",                # хвост от сканера
    lambda: "not-a-guid",
])
def test_glued_or_broken_item_guid_is_rejected(bad):
    with pytest.raises(ValidationError):
        DocumentReceiptRequest.model_validate(_body(item_guid=bad()))


def test_broken_row_id_and_empty_or_huge_document_key_are_rejected():
    with pytest.raises(ValidationError):
        DocumentReceiptRequest.model_validate({"document_key": "K", "rows": [{"row_id": "123"}]})
    for key in ("", "x" * 201):
        with pytest.raises(ValidationError):
            DocumentReceiptRequest.model_validate({"document_key": key, "rows": []})
