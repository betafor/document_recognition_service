"""HTTP-слой: только эндпоинты, никакой доменной логики.
Тела эндпоинтов — заглушки; наполняем на этапе API."""
from __future__ import annotations

from uuid import UUID

import asyncio

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import resolve_tenant
from app.config import settings
from app.controllers.manager import ControllerManager
from app.db import get_session
from app.lifecycle import ReceiptTooLate, ResultNotReady, TaskNotFound, accept_upload, apply_receipt, get_task
from app.models import (
    DocumentReceiptRequest,
    BulkImportAcceptedResponse,
    DocumentResultEnvelope,
    NomenclatureBulkImportRequest,
    NomenclatureSyncRequest,
    ReceiptResponse,
    TaskAcceptedResponse,
    TaskStatus,
    TaskStatusResponse,
)

router = APIRouter()


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.post("/documents", response_model=TaskAcceptedResponse, status_code=202)
async def submit_document(
    file: UploadFile,
    database_id: str = Depends(resolve_tenant),
    session: AsyncSession = Depends(get_session),
) -> TaskAcceptedResponse:
    """Приём файла. database_id — ТОЛЬКО из токена, не из запроса."""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(data) > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File larger than {settings.MAX_UPLOAD_MB} MB")

    # Разбор PDF синхронный и может быть долгим — не блокируем event loop.
    document_class = await asyncio.to_thread(
        ControllerManager().detect_document_class, data, file.filename or ""
    )
    task = await accept_upload(session, database_id, data, document_class)
    # Дальше задачу подхватит воркер (app/worker.py): внутри API или отдельным процессом.
    return TaskAcceptedResponse(task_id=task.task_id, status=TaskStatus(task.status))


@router.get("/tasks/{task_id}", response_model=TaskStatusResponse, response_model_exclude_none=True)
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


@router.post("/tasks/{task_id}/resolved", response_model=ReceiptResponse, response_model_exclude_none=True)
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


@router.post("/nomenclature/sync")
async def sync_nomenclature_item(
    payload: NomenclatureSyncRequest,
    database_id: str = Depends(resolve_tenant),
):
    raise NotImplementedError  # TODO: Этап "api"


@router.post("/nomenclature/bulk-import", response_model=BulkImportAcceptedResponse)
async def bulk_import_nomenclature(
    payload: NomenclatureBulkImportRequest,
    database_id: str = Depends(resolve_tenant),
) -> BulkImportAcceptedResponse:
    raise NotImplementedError  # TODO: Этап "api"
