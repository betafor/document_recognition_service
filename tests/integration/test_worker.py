"""Воркер на настоящей БД: POST -> run_once -> GET. Запуск как у
test_intake: RUN_INTEGRATION=1. Сам воркер из lifespan здесь не стартует
(ASGITransport его не запускает) — итерации вызываем руками, это даёт
детерминированный тест."""
import asyncio
import io
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from tests.integration.test_intake import PDF, TOKEN_A, _auth, _post, _run, pytestmark  # noqa: F401


def _pdf_without_table() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(72, 700, "Just a letter without any table")
    c.save()
    return buf.getvalue()


def test_post_worker_get_returns_parsed_result_and_clears_file():
    async def body(client, session_factory):
        from app.models import TaskORM
        from app.worker import run_once

        task_id = (await _post(client, TOKEN_A)).json()["task_id"]
        assert await run_once() is True

        poll = (await client.get(f"/tasks/{task_id}", headers=_auth(TOKEN_A))).json()
        # у клиента нет номенклатуры -> все строки NewItem -> SUCCESS_WITH_GAPS
        assert poll["status"] == "SUCCESS_WITH_GAPS"
        result = poll["result"]
        rows = result["goods_rows"]
        assert len(rows) == 42 and result["document"]["kind"] == "transport_waybill"
        assert abs(sum(r["amount"] for r in rows) - 67744.61) < 0.01
        assert len({r["row_id"] for r in rows}) == 42          # row_id уникальны
        assert (result["schema"], result["schema_version"]) == ("drs.result", "1.0")
        # форма фиксирована: все ключи на месте, нет значения -> null или []
        assert set(poll) == {"task_id", "status", "error_message", "result"} and poll["error_message"] is None
        assert set(result) == {"schema", "schema_version", "meta", "document", "goods_rows"}
        assert rows[0]["item_guid"] is None and rows[0]["suggested_item_guids"] == []
        assert rows[0]["confidence"] == 0.0           # ноль — значение, не отсутствие
        doc = result["document"]
        assert (doc["number"], doc["date"]) == ("284", "2026-09-17")
        assert {i["value"] for i in doc["identifiers"]} == {"45490149", "24583590", "40720198"}

        async with session_factory() as s:
            task = (await s.execute(select(TaskORM).where(TaskORM.task_id == task_id))).scalar_one()
        assert task.file_bytes is None                          # файл стёрт
        assert await run_once() is False                        # очередь пуста
    _run(body)


def test_document_without_table_ends_in_error_and_file_is_cleared():
    async def body(client, session_factory):
        from app.models import TaskORM
        from app.worker import run_once

        r = await _post(client, TOKEN_A, data=_pdf_without_table())
        assert r.json()["status"] == "ACCEPTED"
        await run_once()
        poll = (await client.get(f"/tasks/{r.json()['task_id']}", headers=_auth(TOKEN_A))).json()
        assert poll["status"] == "ERROR" and "table not found" in poll["error_message"]
        async with session_factory() as s:
            task = (await s.execute(select(TaskORM).where(TaskORM.task_id == r.json()["task_id"]))).scalar_one()
        assert task.file_bytes is None
    _run(body)


def test_broken_pdf_does_not_kill_worker():
    async def body(client, _):
        from app.worker import run_once
        # начинается как PDF для intake (классификация -> UNKNOWN отвергнет), поэтому
        # кладём задачу напрямую: имитируем повреждённый файл, прошедший приём
        from app.db import AsyncSessionLocal
        from app.models import TaskORM
        from uuid import uuid4
        tid = uuid4()
        async with AsyncSessionLocal() as s:
            s.add(TaskORM(task_id=tid, database_id="it-tenant-a", file_hash="x" * 64,
                          status="ACCEPTED", file_bytes=b"%PDF-1.4 garbage"))
            await s.commit()
        assert await run_once() is True                         # не упал
        poll = (await client.get(f"/tasks/{tid}", headers=_auth(TOKEN_A))).json()
        assert poll["status"] == "ERROR" and poll["error_message"]
    _run(body)


def test_two_workers_never_take_the_same_task():
    async def body(client, _):
        from app.worker import run_once
        await _post(client, TOKEN_A)
        results = await asyncio.gather(run_once(), run_once(), run_once())
        assert sorted(results) == [False, False, True]          # ровно один получил задачу
    _run(body)


def test_stale_processing_task_returns_to_queue():
    async def body(client, session_factory):
        from app.models import TaskORM
        from app.worker import requeue_stale
        tid = (await _post(client, TOKEN_A)).json()["task_id"]
        async with session_factory() as s:
            old = datetime.now(timezone.utc) - timedelta(minutes=30)
            await s.execute(update(TaskORM).where(TaskORM.task_id == tid)
                            .values(status="PROCESSING", updated_at=old))
            await s.commit()
            assert await requeue_stale(s, 10) == 1
            status = (await s.execute(select(TaskORM.status).where(TaskORM.task_id == tid))).scalar_one()
        assert status == "ACCEPTED"
    _run(body)


def test_tenant_with_unrelated_nomenclature_gets_new_item_not_error():
    """Номенклатура есть, но ничего похожего на строки документа нет: результат честный —
    NewItem без выдуманных связок (раньше здесь была ошибка «каскад не реализован»)."""
    async def body(client, session_factory):
        from uuid import uuid4
        import pytest
        from sqlalchemy import text
        from app.worker import run_once
        async with session_factory() as s:
            if not (await s.execute(text("select 1 from pg_extension where extname = 'pg_trgm'"))).scalar():
                pytest.skip("в базе нет расширения pg_trgm (CREATE EXTENSION pg_trgm)")
            await s.execute(text("insert into nomenclature (database_id, item_guid, item_name, name_norm) "
                                 "values ('it-tenant-a', :g, 'zzz', 'zzz')"), {"g": uuid4()})
            await s.commit()
        try:
            tid = (await _post(client, TOKEN_A)).json()["task_id"]
            await run_once()
            poll = (await client.get(f"/tasks/{tid}", headers=_auth(TOKEN_A))).json()
            assert poll["status"] == "SUCCESS_WITH_GAPS" and poll["error_message"] is None
            rows = poll["result"]["goods_rows"]
            assert rows and all(r["match_status"] == "NewItem" and r["item_guid"] is None
                                and r["suggested_item_guids"] == [] for r in rows)
        finally:
            async with session_factory() as s:
                await s.execute(text("delete from nomenclature where database_id = 'it-tenant-a'"))
                await s.commit()
    _run(body)


def test_xlsx_goes_through_worker_like_pdf():
    """Excel принимается по содержимому (имя файла произвольное) и разбирается воркером."""
    from tests.unit.office_builders import make_xlsx

    async def body(client, session_factory):
        from app.worker import run_once
        rows = {1: [(0, 1, "Видаткова накладна № 15 від 02.11.2026")],
                3: [(c, 1, h) for c, h in enumerate(["№", "Найменування", "Кількість", "Ціна", "Сума"])],
                4: [(c, 1, v) for c, v in enumerate([1, "Рукавички нітрилові", 10, 2.5, 25])],
                5: [(c, 1, v) for c, v in enumerate([2, "Маска медична", 3, 1.25, 3.75])]}
        data = make_xlsx([{"rows": rows}])
        r = await _post(client, TOKEN_A, name="upload.bin", data=data)
        assert r.status_code == 202 and r.json()["status"] == "ACCEPTED"
        assert await run_once() is True
        poll = (await client.get(f"/tasks/{r.json()['task_id']}", headers=_auth(TOKEN_A))).json()
        assert poll["status"] == "SUCCESS_WITH_GAPS" and poll["error_message"] is None
        goods = poll["result"]["goods_rows"]
        assert [(g["raw_name"], g["quantity"], g["amount"]) for g in goods] == [
            ("Рукавички нітрилові", 10.0, 25.0), ("Маска медична", 3.0, 3.75)]
        assert poll["result"]["document"]["number"] == "15"
    _run(body)
