"""Точка входа FastAPI."""
import asyncio
from contextlib import asynccontextmanager

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler

from app.api.routers import router
from app.config import settings
from app.worker import run_forever


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop = asyncio.Event()
    worker = asyncio.create_task(run_forever(stop)) if settings.WORKER_ENABLED else None
    yield
    stop.set()
    if worker:
        await worker


app = FastAPI(title="Document Recognition Service", lifespan=lifespan)
app.include_router(router)


log = logging.getLogger("api")


@app.exception_handler(RequestValidationError)
async def log_and_report_validation_error(request: Request, exc: RequestValidationError):
    """Отказ по формату (например, склеенный УИД) пишем в лог вместе с кусочком
    сырого тела — потом по нему находят, где ломается канал. Ответ клиенту тот же."""
    raw = exc.body if isinstance(exc.body, (str, bytes)) else repr(exc.body)
    log.warning("422 %s %s: %s | body[:500]=%r", request.method, request.url.path,
                [(e["loc"], e["type"]) for e in exc.errors()][:5], raw[:500])
    return await request_validation_exception_handler(request, exc)
