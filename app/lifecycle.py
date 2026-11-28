"""Управление жизненным циклом задачи и данных (GDPR-анонимизация)."""
from __future__ import annotations

import copy
import hashlib
import logging
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import (
    ConfirmationLogORM,
    ConfirmedLinkORM,
    DocumentClass,
    DocumentReceiptRequest,
    MatchStatus,
    ReceiptResponse,
    ResultRow,
    TaskORM,
    TaskStatus,
    TenantSettingsORM,
)
from app.normalize import normalize_name

log = logging.getLogger("lifecycle")

# Дедупликация только среди незавершённых задач (см. TaskORM.file_hash и
# частичный уникальный индекс uq_tasks_pending_hash в db/schema.sql).
_PENDING = (TaskStatus.ACCEPTED.value, TaskStatus.PROCESSING.value)


# Форматы, которые умеем разбирать (остальные -> REJECTED_UNSUPPORTED_FORMAT).
SUPPORTED_CLASSES = {DocumentClass.DIGITAL_PDF_INVOICE_LIKE, DocumentClass.OFFICE_DOCUMENT}


def supported_classes() -> set[DocumentClass]:
    """Скан/фото принимаем только при OCR_ENABLED (в образе должен быть Tesseract)."""
    return SUPPORTED_CLASSES | ({DocumentClass.SCANNED_IMAGE} if settings.OCR_ENABLED else set())


def compute_file_hash(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def resolve_final_status(rows: list[ResultRow]) -> TaskStatus:
    if any(r.match_status in (MatchStatus.NEW_ITEM, MatchStatus.SUSPICIOUS) for r in rows):
        return TaskStatus.SUCCESS_WITH_GAPS
    return TaskStatus.SUCCESS


def strip_raw_names(result: dict) -> dict:
    """Копия результата с raw_name = null во всех строках (ключ остаётся: форма не меняется).
    Остальное (номера, количества, суммы, item_guid, шапка) не трогаем: пакет уже лежит в
    регистре 1С, а имя — единственное, что нужно было сервису для связки и что мы обещали
    не хранить вечно."""
    out = copy.deepcopy(result)
    for row in out.get("goods_rows") or []:
        if "raw_name" in row:
            row["raw_name"] = None
    return out


async def anonymize_expired(session: AsyncSession, default_days: int, batch: int = 200) -> int:
    """Стирает raw_name из результатов, у которых вышел срок хранения.
    Срок — у клиента (tenant_settings.raw_name_retention_days) или по умолчанию;
    отсчёт от updated_at (приём, обработка или последняя квитанция), поэтому исправляющая
    квитанция в течение срока ещё работает. Идемпотентно; несколько воркеров безопасны
    (SKIP LOCKED). Возвращает число обработанных задач."""
    days = func.coalesce(TenantSettingsORM.raw_name_retention_days, default_days)
    stmt = (
        select(TaskORM)
        .outerjoin(TenantSettingsORM, TenantSettingsORM.database_id == TaskORM.database_id)
        .where(
            TaskORM.anonymized_at.is_(None),
            TaskORM.result_json.is_not(None),
            TaskORM.updated_at < func.now() - func.make_interval(0, 0, 0, days),
        )
        .order_by(TaskORM.updated_at)
        .limit(batch)
        .with_for_update(of=TaskORM, skip_locked=True)
    )
    tasks = (await session.execute(stmt)).scalars().all()
    for t in tasks:
        t.result_json = strip_raw_names(t.result_json)   # присваиваем новый объект: JSON-колонка не отслеживает изменения внутри
        t.anonymized_at = func.now()
    await session.commit()
    return len(tasks)


async def _find_pending(session: AsyncSession, database_id: str, file_hash: str) -> TaskORM | None:
    result = await session.execute(
        select(TaskORM).where(
            TaskORM.database_id == database_id,
            TaskORM.file_hash == file_hash,
            TaskORM.status.in_(_PENDING),
        )
    )
    return result.scalar_one_or_none()


async def accept_upload(
    session: AsyncSession,
    database_id: str,
    file_bytes: bytes,
    document_class: DocumentClass,
    client_ref: str | None = None,
) -> TaskORM:
    """
    Принять файл и вернуть задачу.
      * тот же файл уже ждёт/обрабатывается -> вернуть ТУ ЖЕ задачу (защита
        от повторного клика до получения результата);
      * формат не поддерживается (скан, офис, ГТД...) -> задача сразу в
        REJECTED_UNSUPPORTED_FORMAT, файл не сохраняем. Клиент получает
        task_id в любом случае — единая обработка на его стороне, а новые
        форматы позже подключаются без смены контракта;
      * иначе -> ACCEPTED, файл хранится в задаче до конца обработки.
    Гонку двух одновременных одинаковых запросов решает уникальный индекс:
    проигравший ловит IntegrityError и возвращает задачу победителя.
    """
    file_hash = compute_file_hash(file_bytes)

    existing = await _find_pending(session, database_id, file_hash)
    if existing is not None:
        return existing

    supported = document_class in supported_classes()
    task = TaskORM(
        task_id=uuid4(),
        database_id=database_id,
        file_hash=file_hash,
        client_ref=client_ref,
        status=(TaskStatus.ACCEPTED if supported else TaskStatus.REJECTED_UNSUPPORTED_FORMAT).value,
        error_message=None if supported else f"Unsupported document class: {document_class.value}",
        file_bytes=file_bytes if supported else None,
    )
    session.add(task)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        winner = await _find_pending(session, database_id, file_hash)
        if winner is None:
            raise
        return winner
    return task


async def get_task(session: AsyncSession, database_id: str, task_id: UUID) -> TaskORM | None:
    """Только в разрезе клиента: чужая задача неотличима от несуществующей."""
    result = await session.execute(
        select(TaskORM).where(TaskORM.task_id == task_id, TaskORM.database_id == database_id)
    )
    return result.scalar_one_or_none()


class TaskNotFound(Exception):
    pass


class ReceiptTooLate(Exception):
    """Квитанция пришла после срока хранения названий (HTTP 410)."""


class ResultNotReady(Exception):
    pass


async def apply_receipt(
    session: AsyncSession, database_id: str, task_id: UUID, body: DocumentReceiptRequest
) -> ReceiptResponse:
    """
    Квитанция 1С по задаче: какие позиции выбрали (при проведении документа).
      * идемпотентна: та же квитанция (по хэшу тела) второй раз ничего не меняет;
      * другая квитанция по той же задаче (перепроведение с правкой) применяется
        снова — подтверждение связки обновляет время, и ПОСЛЕДНЯЯ связка побеждает;
      * одно подтверждение = связка работает сразу, область — весь клиент;
      * название берём из результата задачи по row_id (сам raw_name от 1С не нужен).
    """
    task = await get_task(session, database_id, task_id)
    if task is None:
        raise TaskNotFound
    if not task.result_json or "goods_rows" not in task.result_json:   # нет результата (или он старого формата)
        raise ResultNotReady
    if task.anonymized_at is not None:
        raise ReceiptTooLate        # названия уже стёрты по сроку хранения: связку собрать не из чего

    receipt_hash = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    if task.receipt_hash == receipt_hash:
        return ReceiptResponse(applied=0, skipped=len(body.rows), duplicate=True)

    names = {r["row_id"]: r["raw_name"] for r in task.result_json["goods_rows"]}
    confirmer = body.editor or body.author          # отвечает тот, кто провёл последним
    applied = skipped = 0
    seen: set[UUID] = set()
    rejected: list[UUID] = []
    for row in body.rows:
        if row.row_id in seen:                 # повтор строки в одной квитанции (двойное чтение/дубль)
            skipped += 1
            rejected.append(row.row_id)
            continue
        seen.add(row.row_id)
        raw_name = names.get(str(row.row_id))
        if raw_name is None:                   # не наш row_id (другая задача, мусор)
            skipped += 1
            rejected.append(row.row_id)
            continue
        if row.item_guid is None:              # строку так и не связали — это нормально
            skipped += 1
            continue
        name_norm = normalize_name(raw_name)
        stmt = pg_insert(ConfirmedLinkORM).values(
            database_id=database_id,
            name_norm=name_norm,
            item_guid=row.item_guid,
            confirm_count=1,
            last_confirmed_at=func.now(),
            last_confirmed_by=confirmer,
        )
        await session.execute(stmt.on_conflict_do_update(
            index_elements=["database_id", "name_norm", "item_guid"],
            set_={
                "confirm_count": ConfirmedLinkORM.confirm_count + 1,
                "last_confirmed_at": func.now(),
                "last_confirmed_by": confirmer,
            },
        ))
        session.add(ConfirmationLogORM(                # история не затирается
            database_id=database_id, task_id=task_id, document_key=body.document_key,
            row_id=row.row_id, name_norm=name_norm, item_guid=row.item_guid,
            author=body.author, editor=body.editor, confirmed_at=func.now(),
        ))
        applied += 1

    task.document_key = body.document_key
    task.receipt_hash = receipt_hash
    task.updated_at = func.now()
    await session.commit()
    if rejected:
        log.warning("receipt task=%s db=%s doc=%s: rejected row_id %s",
                    task_id, database_id, body.document_key, [str(r) for r in rejected[:10]])
    return ReceiptResponse(applied=applied, skipped=skipped, rejected_row_ids=rejected)
