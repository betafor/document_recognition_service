"""Приём drs.request (JSON, base64), загрузка номенклатуры и слои сопоставления.
ИНТЕГРАЦИОННЫЙ: нужна БД с pg_trgm; запуск RUN_INTEGRATION=1."""
import base64
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from tests.integration.test_intake import PDF, TOKEN_A, TOKEN_B, _auth, _post, _run, pytestmark  # noqa: F401


async def _require_trgm(session_factory):
    """Нечёткий слой требует расширения pg_trgm; если его в базе нет (нужны права админа), тест пропускаем."""
    async with session_factory() as s:
        if not (await s.execute(text("select 1 from pg_extension where extname = 'pg_trgm'"))).scalar():
            pytest.skip("в базе нет расширения pg_trgm (CREATE EXTENSION pg_trgm)")


def _items(*pairs):
    return [{"item_guid": str(g), "name": name} for g, name in pairs]


def _bulk(items):
    return {"schema": "drs.nomenclature", "schema_version": "1.0", "items": items}


def _json_request(data: bytes, **extra):
    return {"schema": "drs.request", "schema_version": "1.0",
            "file": {"name": "a.pdf", "data_base64": base64.b64encode(data).decode()}, **extra}


async def _process_json(client, token=TOKEN_A, **extra):
    from app.worker import run_once
    r = await client.post("/documents", json=_json_request(PDF.read_bytes(), **extra), headers=_auth(token))
    assert r.status_code == 202, r.text
    task_id = r.json()["task_id"]
    assert await run_once() is True
    poll = (await client.get(f"/tasks/{task_id}", headers=_auth(token))).json()
    return task_id, poll


def test_json_request_equals_multipart_and_returns_client_ref():
    async def body(client, _):
        # JSON с base64 и multipart — один и тот же файл -> та же задача (дедупликация по хэшу)
        r_json = await client.post("/documents", json=_json_request(PDF.read_bytes(), client_ref="my-doc-1"),
                                   headers=_auth(TOKEN_A))
        assert r_json.status_code == 202
        r_form = await _post(client, TOKEN_A)
        assert r_form.json()["task_id"] == r_json.json()["task_id"]

        from app.worker import run_once
        assert await run_once() is True
        poll = (await client.get(f"/tasks/{r_json.json()['task_id']}", headers=_auth(TOKEN_A))).json()
        assert poll["result"]["meta"]["client_ref"] == "my-doc-1"
    _run(body)


def test_client_ref_is_null_when_not_sent_and_multipart_field_works():
    async def body(client, _):
        from app.worker import run_once
        r = await client.post("/documents", files={"file": ("a.pdf", PDF.read_bytes())},
                              data={"client_ref": "form-ref"}, headers=_auth(TOKEN_A))
        assert r.status_code == 202
        assert await run_once() is True
        poll = (await client.get(f"/tasks/{r.json()['task_id']}", headers=_auth(TOKEN_A))).json()
        assert poll["result"]["meta"]["client_ref"] == "form-ref"

        tid, poll2 = await _process_json(client)                      # без client_ref
        assert poll2["result"]["meta"]["client_ref"] is None
    _run(body)


def test_bad_requests_are_rejected_with_clear_codes():
    async def body(client, _):
        h = _auth(TOKEN_A)
        assert (await client.post("/documents", json={"schema": "x"}, headers=h)).status_code == 422
        bad_b64 = {"schema": "drs.request", "schema_version": "1.0", "file": {"name": "a", "data_base64": "@@@@"}}
        assert (await client.post("/documents", json=bad_b64, headers=h)).status_code == 422
        assert (await client.post("/documents", content=b"{", headers={**h, "content-type": "application/json"})
                ).status_code == 422
        assert (await client.post("/documents", content=b"x", headers={**h, "content-type": "text/plain"})
                ).status_code == 415
        assert (await client.post("/documents", json=_json_request(b""), headers=h)).status_code in (400, 422)
        # без токена задачу не создаём (точный код отказа определяет app/auth.py)
        assert (await client.post("/documents", json=_json_request(PDF.read_bytes()))).status_code in (401, 403, 422)
    _run(body)


def test_bulk_import_creates_then_updates_and_isolates_tenants():
    async def body(client, session_factory):
        from app.models import NomenclatureORM
        g1, g2 = uuid4(), uuid4()
        r = await client.post("/nomenclature/bulk-import", headers=_auth(TOKEN_A),
                              json=_bulk(_items((g1, "Молоко 2,5% 900 г"), (g2, "Сыр «Гауда»"))))
        assert r.status_code == 200 and r.json() == {"items_accepted": 2, "items_created": 2, "items_updated": 0}

        r = await client.post("/nomenclature/bulk-import", headers=_auth(TOKEN_A),
                              json=_bulk(_items((g1, "Молоко 3,2% 900 г"), (uuid4(), "Хлеб"))))
        assert r.json() == {"items_accepted": 2, "items_created": 1, "items_updated": 1}

        # повтор item_guid внутри одной партии схлопывается: побеждает последний
        g3 = uuid4()
        r = await client.post("/nomenclature/bulk-import", headers=_auth(TOKEN_A),
                              json=_bulk(_items((g3, "Первое"), (g3, "Второе"))))
        assert r.json() == {"items_accepted": 2, "items_created": 1, "items_updated": 0}

        async with session_factory() as s:
            name = (await s.execute(select(NomenclatureORM.item_name, NomenclatureORM.name_norm)
                                    .where(NomenclatureORM.database_id == "it-tenant-a",
                                           NomenclatureORM.item_guid == g1))).one()
            assert name == ("Молоко 3,2% 900 г", "молоко 3,2% 900 г")
            third = (await s.execute(select(NomenclatureORM.item_name)
                                     .where(NomenclatureORM.item_guid == g3))).scalar_one()
            assert third == "Второе"
            other = (await s.execute(select(func.count()).select_from(NomenclatureORM)
                                     .where(NomenclatureORM.database_id == "it-tenant-b"))).scalar_one()
            assert other == 0                                          # чужой клиент ничего не получил

        # одна позиция через /nomenclature/sync
        r = await client.post("/nomenclature/sync", headers=_auth(TOKEN_B),
                              json={"item_guid": str(uuid4()), "name": "Тест", "barcodes": ["1", "1"]})
        assert r.json() == {"items_accepted": 1, "items_created": 1, "items_updated": 0}
    _run(body)


def test_bulk_import_validation_errors():
    async def body(client, _):
        h = _auth(TOKEN_A)
        for bad in (_bulk([{"item_guid": "not-a-guid", "name": "x"}]),
                    _bulk([{"item_guid": str(uuid4()), "name": "  "}]),
                    {"schema": "drs.request", "schema_version": "1.0", "items": []}):
            assert (await client.post("/nomenclature/bulk-import", json=bad, headers=h)).status_code == 422
    _run(body)


def test_matching_layers_exact_name_then_trigram_candidates_then_new_item():
    async def body(client, session_factory):
        await _require_trgm(session_factory)
        # 1) без номенклатуры: всё NewItem
        _, poll = await _process_json(client)
        rows = poll["result"]["goods_rows"]
        assert poll["status"] == "SUCCESS_WITH_GAPS" and all(r["match_status"] == "NewItem" for r in rows)
        name1, name2 = rows[0]["raw_name"], rows[1]["raw_name"]

        # 2) номенклатура: точное имя для строки 1, похожее (с добавкой) для строки 2
        exact_guid, near_guid = uuid4(), uuid4()
        await client.post("/nomenclature/bulk-import", headers=_auth(TOKEN_A),
                          json=_bulk(_items((exact_guid, name1.upper()), (near_guid, name2 + " импортный"))))

        _, poll = await _process_json(client)
        assert poll["status"] == "SUCCESS_WITH_GAPS"                  # раньше здесь была ошибка «каскад не реализован»
        by_line = {r["row_number"]: r for r in poll["result"]["goods_rows"]}
        first, second = by_line[rows[0]["row_number"]], by_line[rows[1]["row_number"]]

        assert first["match_status"] == "ExactMatch" and first["item_guid"] == str(exact_guid)
        assert first["confidence"] == 1.0
        # нечёткое совпадение: только кандидат, item_guid пуст, ExactMatch не бывает
        assert second["match_status"] == "Suspicious" and second["item_guid"] is None
        assert str(near_guid) in second["suggested_item_guids"] and 0 < second["confidence"] < 1
    _run(body)


def test_ambiguous_exact_name_is_suspicious_with_both_candidates():
    async def body(client, session_factory):
        await _require_trgm(session_factory)
        _, poll = await _process_json(client)
        name1 = poll["result"]["goods_rows"][0]["raw_name"]
        a, b = uuid4(), uuid4()
        await client.post("/nomenclature/bulk-import", headers=_auth(TOKEN_A),
                          json=_bulk(_items((a, name1), (b, name1))))
        _, poll = await _process_json(client)
        row = poll["result"]["goods_rows"][0]
        assert row["match_status"] == "Suspicious" and row["item_guid"] is None
        assert set(row["suggested_item_guids"]) == {str(a), str(b)}
    _run(body)


def test_tenant_without_nomenclature_never_touches_trigram_layer(monkeypatch):
    """Клиенту без номенклатуры нечёткий поиск (и расширение pg_trgm) не нужны: задача проходит."""
    async def body(client, _):
        import app.matching as matching

        async def boom(*args, **kwargs):
            raise AssertionError("trigram layer must not run without nomenclature")

        monkeypatch.setattr(matching, "_trigram_candidates", boom)
        _, poll = await _process_json(client)
        assert poll["status"] == "SUCCESS_WITH_GAPS"
        assert all(r["match_status"] == "NewItem" for r in poll["result"]["goods_rows"])
    _run(body)
