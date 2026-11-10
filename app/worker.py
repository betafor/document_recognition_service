"""Воркер разбора: берёт задачи ACCEPTED, доводит до результата.

Живёт в процессе API (запускается из lifespan в app/main.py) или отдельно:
несколько воркеров безопасны — задача захватывается FOR UPDATE SKIP LOCKED.
Файл стирается из задачи по завершении (и при ошибке): хранится только на
время обработки."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.controllers.pdf_digital import PdfDigitalController
from app.db import AsyncSessionLocal
from app.lifecycle import anonymize_expired, resolve_final_status
from app.matching import match_lines
from app.models import (
    DocumentPayload,
    DocumentResultEnvelope,
    TaskORM,
    TaskStatus,
    TechnicalHeader,
)
from app.pipeline import parse_extracted

log = logging.getLogger("worker")


def drop_empty(node):
    """Контракт пакета для 1С: нет значения -> нет ключа. Убирает пустые
    списки и объекты (None уже убраны exclude_none). Числа 0 и 0.0, а также
    строки не трогает — это значения, а не отсутствие."""
    if isinstance(node, dict):
        cleaned = {k: drop_empty(v) for k, v in node.items()}
        return {k: v for k, v in cleaned.items() if v not in ({}, [])}
    if isinstance(node, list):
        return [drop_empty(v) for v in node]
    return node


async def requeue_stale(session: AsyncSession, minutes: int) -> int:
    """PROCESSING дольше N минут — воркер упал на полпути; вернуть в очередь
    (файл ещё в задаче, он стирается только по завершении)."""
    border = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    result = await session.execute(
        update(TaskORM)
        .where(TaskORM.status == TaskStatus.PROCESSING.value, TaskORM.updated_at < border)
        .values(status=TaskStatus.ACCEPTED.value, updated_at=func.now())
    )
    await session.commit()
    return result.rowcount


async def claim_next_task(session: AsyncSession) -> TaskORM | None:
    stmt = (
        select(TaskORM)
        .where(TaskORM.status == TaskStatus.ACCEPTED.value)
        .order_by(TaskORM.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    task = (await session.execute(stmt)).scalar_one_or_none()
    if task is None:
        return None
    task.status = TaskStatus.PROCESSING.value
    task.updated_at = func.now()
    await session.commit()
    return task


async def _finish(session: AsyncSession, task_id: UUID, **values) -> None:
    await session.execute(
        update(TaskORM).where(TaskORM.task_id == task_id)
        .values(file_bytes=None, updated_at=func.now(), **values)
    )
    await session.commit()


async def process_task(session: AsyncSession, task: TaskORM) -> None:
    # Значения берём ЗАРАНЕЕ: после rollback объект task "устаревает", и
    # любое обращение к его полям уходит в ленивую загрузку (ошибка в async).
    task_id, database_id, file_bytes = task.task_id, task.database_id, task.file_bytes
    try:
        doc = await asyncio.to_thread(PdfDigitalController().extract, file_bytes)
        parsed = await asyncio.to_thread(parse_extracted, doc)
        if not parsed.lines:
            await _finish(session, task_id, status=TaskStatus.ERROR.value,
                          error_message="Goods table not found in the document")
            return

        rows = await match_lines(session, database_id, parsed.lines)
        status = resolve_final_status(rows)
        envelope = DocumentResultEnvelope(
            technical_header=TechnicalHeader(
                database_id=database_id,
                document_type=parsed.kind.value,
                timestamp=datetime.now(timezone.utc),
                status=status,
            ),
            payload=DocumentPayload(
                header=parsed.header,
                table_part=rows,
            ),
        )
        await _finish(session, task_id, status=status.value,
                      result_json=drop_empty(envelope.model_dump(mode="json", exclude_none=True)))
    except Exception as exc:  # любая ошибка конкретной задачи не должна валить воркер
        log.exception("task %s failed", task_id)
        await session.rollback()
        await _finish(session, task_id, status=TaskStatus.ERROR.value,
                      error_message=f"{type(exc).__name__}: {exc}"[:500])


async def run_once() -> bool:
    """Одна итерация: захватить и обработать одну задачу. True — была работа."""
    async with AsyncSessionLocal() as session:
        task = await claim_next_task(session)
        if task is None:
            return False
        await process_task(session, task)
        return True


async def run_forever(stop: asyncio.Event) -> None:
    async with AsyncSessionLocal() as session:
        requeued = await requeue_stale(session, settings.STALE_PROCESSING_MINUTES)
    if requeued:
        log.warning("requeued %s stale tasks", requeued)
    next_cleanup = 0.0
    while not stop.is_set():
        now = asyncio.get_running_loop().time()
        if now >= next_cleanup:           # подчистка просроченных названий: раз в час, при старте сразу
            next_cleanup = now + settings.ANONYMIZE_EVERY_SECONDS
            try:
                async with AsyncSessionLocal() as session:
                    erased = await anonymize_expired(session, settings.RAW_NAME_RETENTION_DAYS)
                if erased:
                    log.info("anonymized %s tasks", erased)
            except Exception:
                log.exception("anonymize failed")
        try:
            worked = await run_once()
        except Exception:
            log.exception("worker iteration failed")
            worked = False
        if not worked:
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.WORKER_POLL_SECONDS)
            except asyncio.TimeoutError:
                pass


async def _main() -> None:
    """Отдельный процесс воркера (Kubernetes: свой Deployment, масштаб по числу
    подов). Останавливается по SIGTERM/SIGINT, дорабатывая текущую задачу."""
    import signal

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:   # Windows: add_signal_handler недоступен, остановка по Ctrl+C
            pass
    log.info("worker started")
    try:
        await run_forever(stop)
    except asyncio.CancelledError:
        pass
    log.info("worker stopped")


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
