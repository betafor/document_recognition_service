"""Этап 5: push_sender + pull_provider."""
from __future__ import annotations

import httpx

from app.models import DocumentResultEnvelope


async def push_to_1c(endpoint_url: str, envelope: DocumentResultEnvelope) -> bool:
    raise NotImplementedError  # TODO: Этап "delivery" — retry policy


async def get_task_result(task_id) -> DocumentResultEnvelope | None:
    raise NotImplementedError  # TODO: Этап "delivery" — Pull-модель
