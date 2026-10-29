"""HTTP-слой: только эндпоинты, никакой доменной логики.
Тела эндпоинтов — заглушки; наполняем на этапе API."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, UploadFile

from app.auth import resolve_tenant
from app.models import (
    BulkImportAcceptedResponse,
    DocumentResultEnvelope,
    NomenclatureBulkImportRequest,
    NomenclatureSyncRequest,
    RowResolutionRequest,
    TaskAcceptedResponse,
)

router = APIRouter()


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.post("/documents", response_model=TaskAcceptedResponse)
async def submit_document(
    file: UploadFile,
    database_id: str = Depends(resolve_tenant),
) -> TaskAcceptedResponse:
    raise NotImplementedError  # TODO: Этап "api"


@router.get("/tasks/{task_id}")
async def get_task_result(
    task_id: UUID,
    database_id: str = Depends(resolve_tenant),
):
    raise NotImplementedError  # TODO: Этап "api"


@router.post("/tasks/{task_id}/rows/{line_number}/resolved")
async def resolve_row(
    task_id: UUID,
    line_number: int,
    body: RowResolutionRequest,
    database_id: str = Depends(resolve_tenant),
):
    raise NotImplementedError  # TODO: Этап "api"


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
