"""Этап 5: push_sender + pull_provider."""
from __future__ import annotations

import httpx

from app.models import DocumentResult


async def push_to_1c(endpoint_url: str, envelope: DocumentResult) -> bool:
    raise NotImplementedError  # TODO: Этап "delivery" — retry policy


async def get_task_result(task_id) -> DocumentResult | None:
    raise NotImplementedError  # TODO: Этап "delivery" — Pull-модель
