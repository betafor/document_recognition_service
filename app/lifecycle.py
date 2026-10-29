"""Управление жизненным циклом задачи и данных (GDPR-анонимизация)."""
from __future__ import annotations

import json
from uuid import UUID

from sqlalchemy import text

from app.db import AsyncSessionLocal
from app.models import MatchStatus, TableRow, TaskStatus


def resolve_final_status(rows: list[TableRow]) -> TaskStatus:
    if any(r.match_status in (MatchStatus.NEW_ITEM, MatchStatus.SUSPICIOUS) for r in rows):
        return TaskStatus.SUCCESS_WITH_GAPS
    return TaskStatus.SUCCESS


async def anonymize_completed_task(task_id: UUID) -> None:
    raise NotImplementedError  # TODO: Этап "lifecycle" — две квитанции + fallback
