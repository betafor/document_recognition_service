"""Этап 4: embedding_client + vector_search."""
from __future__ import annotations

from uuid import UUID

import httpx
from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models import MatchStatus, NomenclatureORM, TableRow, TenantSettingsORM


async def embed_text(text: str) -> list[float]:
    raise NotImplementedError  # TODO: Этап "matching" — решить, локальная модель или API


async def match_row(database_id: str, raw_name: str) -> TableRow:
    raise NotImplementedError  # TODO: Этап "matching"
