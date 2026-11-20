"""HTTP-слой: только эндпоинты, никакой доменной логики."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.auth import resolve_tenant
from app.config import settings
from app.controllers.manager import ControllerManager
from app.db import get_session
from app.lifecycle import ReceiptTooLate, ResultNotReady, TaskNotFound, accept_upload, apply_receipt, get_task
from app.models import (
    DocumentReceiptRequest,
    DocumentRequest,
    NomenclatureBulkImportRequest,
    NomenclatureImportResponse,
    NomenclatureItem,
    ReceiptResponse,
    TaskAcceptedResponse,
    TaskStatus,
    TaskStatusResponse,
)
from app.nomenclature import upsert_items

router = APIRouter()

# Описание двух форматов тела POST /documents для OpenAPI (тело читаем вручную по Content-Type).
_DOCUMENTS_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": DocumentRequest.model_json_schema(by_alias=True)},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "client_ref": {"type": "string", "maxLength": 200},
                    },
                    "required": ["file"],
                }
            },
        },
    }
}


@router.get("/health")
async def health():
    return {"status": "ok"}


def _decode_base64(text: str) -> bytes:
    """Base64 из 1С может содержать переносы строк и пробелы — убираем их, остальное проверяем строго."""
    cleaned = "".join(text.split())
    if len(cleaned) > settings.MAX_UPLOAD_MB * 1024 * 1024 * 4 // 3 + 8:
        raise HTTPException(status_code=413, detail=f"File larger than {settings.MAX_UPLOAD_MB} MB")
    try:
        return base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="file.data_base64 is not valid Base64")


async def _read_document(request: Request) -> tuple[bytes, str, str | None]:
    """Файл из запроса: JSON `drs.request` (base64) или multipart. -> (байты, имя файла, client_ref)."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()

    if content_type == "application/json":
        try:
            body = DocumentRequest.model_validate(await request.json())
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=json.loads(exc.json(include_url=False)))
        except ValueError:
            raise HTTPException(status_code=422, detail="Request body is not valid JSON")
        return _decode_base64(body.file.data_base64), body.file.name or "", body.client_ref

    if content_type == "multipart/form-data":
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=422, detail="Form field 'file' is required")
        client_ref = form.get("client_ref")
        if isinstance(client_ref, str):
            client_ref = client_ref.strip() or None
            if client_ref and len(client_ref) > 200:
                raise HTTPException(status_code=422, detail="client_ref is longer than 200 characters")
        else:
            client_ref = None
        return await upload.read(), upload.filename or "", client_ref

    raise HTTPException(status_code=415, detail="Use application/json (drs.request) or multipart/form-data")


@router.post("/documents", response_model=TaskAcceptedResponse, status_code=202, openapi_extra=_DOCUMENTS_BODY)
async def submit_document(
    request: Request,
    database_id: str = Depends(resolve_tenant),
    session: AsyncSession = Depends(get_session),
) -> TaskAcceptedResponse:
    """Приём файла. database_id — ТОЛЬКО из токена, не из запроса.
    Тело: JSON `drs.request` (файл в base64) либо multipart с полем `file`."""
    data, filename, client_ref = await _read_document(request)
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(data) > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File larger than {settings.MAX_UPLOAD_MB} MB")

    # Разбор PDF синхронный и может быть долгим — не блокируем event loop.
    document_class = await asyncio.to_thread(ControllerManager().detect_document_class, data, filename)
    task = await accept_upload(session, database_id, data, document_class, client_ref)
    # Дальше задачу подхватит воркер (app/worker.py): внутри API или отдельным процессом.
    return TaskAcceptedResponse(task_id=task.task_id, status=TaskStatus(task.status))


@router.get("/tasks/{task_id}", response_model=TaskStatusResponse)
async def get_task_result(
    task_id: UUID,
    database_id: str = Depends(resolve_tenant),
    session: AsyncSession = Depends(get_session),
) -> TaskStatusResponse:
    task = await get_task(session, database_id, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return TaskStatusResponse(
        task_id=task.task_id,
        status=TaskStatus(task.status),
        error_message=task.error_message,
        result=task.result_json,
    )


@router.post("/tasks/{task_id}/resolved", response_model=ReceiptResponse)
async def receive_receipt(
    task_id: UUID,
    body: DocumentReceiptRequest,
    database_id: str = Depends(resolve_tenant),
    session: AsyncSession = Depends(get_session),
) -> ReceiptResponse:
    """Квитанция 1С по всей задаче (при проведении документа): document_key +
    row_id/line_key/item_guid по каждой строке. Идемпотентна; может прийти
    через дни и пачкой."""
    try:
        return await apply_receipt(session, database_id, task_id, body)
    except TaskNotFound:
        raise HTTPException(status_code=404, detail="Task not found")
    except ResultNotReady:
        raise HTTPException(status_code=409, detail="Task has no result yet")
    except ReceiptTooLate:
        raise HTTPException(status_code=410, detail="Retention period has expired: item names were erased, send the document again")


@router.post("/nomenclature/sync", response_model=NomenclatureImportResponse)
async def sync_nomenclature_item(
    payload: NomenclatureItem,
    database_id: str = Depends(resolve_tenant),
    session: AsyncSession = Depends(get_session),
) -> NomenclatureImportResponse:
    """Одна позиция (новая или изменившаяся в 1С). Та же запись, что и в bulk-import."""
    created, updated = await upsert_items(session, database_id, [payload])
    return NomenclatureImportResponse(items_accepted=1, items_created=created, items_updated=updated)


@router.post("/nomenclature/bulk-import", response_model=NomenclatureImportResponse)
async def bulk_import_nomenclature(
    payload: NomenclatureBulkImportRequest,
    database_id: str = Depends(resolve_tenant),
    session: AsyncSession = Depends(get_session),
) -> NomenclatureImportResponse:
    """Начальная загрузка каталога партиями (`drs.nomenclature`, до 5000 позиций за запрос).
    Позиция с известным item_guid обновляется, новая добавляется."""
    created, updated = await upsert_items(session, database_id, payload.items)
    return NomenclatureImportResponse(
        items_accepted=len(payload.items), items_created=created, items_updated=updated)
