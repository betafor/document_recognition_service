"""Сквозной тест приёма: токен -> задача -> дедупликация -> опрос.
ИНТЕГРАЦИОННЫЙ: работает с настоящей БД из .env, поэтому по умолчанию
пропускается. Запуск:   RUN_INTEGRATION=1 python -m pytest tests/integration
(PowerShell:  $env:RUN_INTEGRATION=1; python -m pytest tests/integration)
Тестовые клиенты называются it-tenant-*; всё, что они создали, удаляется
в конце, чужих данных тест не трогает."""
import asyncio
import hashlib
import os
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select, update

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_INTEGRATION") != "1", reason="нужна БД; запуск: RUN_INTEGRATION=1"
)

PDF = Path(__file__).parent.parent / "fixtures" / "sample_documents" / "ttn_284.pdf"
TOKEN_A, TOKEN_B = "it-token-a", "it-token-b"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _run(coro_fn):
    """Один event loop на тест + закрытие пула соединений в нём же."""
    async def wrapper():
        from app.db import AsyncSessionLocal, engine
        from app.main import app
        from app.models import ApiKeyORM, ConfirmationLogORM, ConfirmedLinkORM, NomenclatureORM, TaskORM

        async def cleanup(session):
            for model in (ConfirmationLogORM, ConfirmedLinkORM, NomenclatureORM):
                await session.execute(delete(model).where(model.database_id.like("it-tenant-%")))
            await session.execute(delete(TaskORM).where(TaskORM.database_id.like("it-tenant-%")))
            await session.execute(delete(ApiKeyORM).where(ApiKeyORM.database_id.like("it-tenant-%")))
            await session.commit()

        async with AsyncSessionLocal() as s:
            await cleanup(s)
            for tenant, token in (("it-tenant-a", TOKEN_A), ("it-tenant-b", TOKEN_B)):
                s.add(ApiKeyORM(token_hash=hashlib.sha256(token.encode()).hexdigest(), database_id=tenant))
            await s.commit()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
                await coro_fn(client, AsyncSessionLocal)
        finally:
            async with AsyncSessionLocal() as s:
                await cleanup(s)
            await engine.dispose()

    asyncio.run(wrapper())


def _post(client, token, name="a.pdf", data=None):
    data = PDF.read_bytes() if data is None else data
    return client.post("/documents", files={"file": (name, data)}, headers=_auth(token))


def test_submit_then_poll_and_same_file_returns_same_task():
    async def body(client, _):
        r1 = await _post(client, TOKEN_A)
        assert r1.status_code == 202 and r1.json()["status"] == "ACCEPTED"
        task_id = r1.json()["task_id"]

        r2 = await _post(client, TOKEN_A)                    # повторный клик
        assert r2.json()["task_id"] == task_id

        poll = await client.get(f"/tasks/{task_id}", headers=_auth(TOKEN_A))
        assert poll.status_code == 200
        assert poll.json()["status"] == "ACCEPTED" and poll.json()["result"] is None  # нет результата -> null, ключ на месте
    _run(body)


def test_parallel_identical_uploads_yield_single_task():
    """Гонка: уникальный индекс + перечитывание дают одну задачу."""
    async def body(client, _):
        rs = await asyncio.gather(*[_post(client, TOKEN_A) for _ in range(6)])
        assert {r.json()["task_id"] for r in rs} == {rs[0].json()["task_id"]}
    _run(body)


def test_tenants_are_isolated():
    async def body(client, _):
        a = (await _post(client, TOKEN_A)).json()["task_id"]
        b = (await _post(client, TOKEN_B)).json()["task_id"]
        assert a != b                                          # тот же файл, разные клиенты
        assert (await client.get(f"/tasks/{a}", headers=_auth(TOKEN_B))).status_code == 404
    _run(body)


def test_finished_task_does_not_block_a_fresh_attempt():
    async def body(client, session_factory):
        from app.models import TaskORM
        first = (await _post(client, TOKEN_A)).json()["task_id"]
        async with session_factory() as s:
            await s.execute(update(TaskORM).where(TaskORM.task_id == first).values(status="ERROR"))
            await s.commit()
        second = (await _post(client, TOKEN_A)).json()["task_id"]
        assert second != first                                 # ERROR не "залипает"
    _run(body)


def test_unsupported_format_is_rejected_as_task_without_storing_file():
    async def body(client, session_factory):
        from app.models import TaskORM
        r = await _post(client, TOKEN_A, name="x.docx", data=b"PK-not-a-pdf")
        assert r.status_code == 202 and r.json()["status"] == "REJECTED_UNSUPPORTED_FORMAT"
        async with session_factory() as s:
            task = (await s.execute(select(TaskORM).where(TaskORM.task_id == r.json()["task_id"]))).scalar_one()
        assert task.file_bytes is None and "unknown" in task.error_message
    _run(body)


def test_bad_requests():
    async def body(client, _):
        assert (await _post(client, TOKEN_A, data=b"")).status_code == 400
        assert (await _post(client, "wrong-token")).status_code == 401
        no_auth = await client.post("/documents", files={"file": ("a.pdf", b"x")})
        assert no_auth.status_code == 422                      # заголовок обязателен
    _run(body)
