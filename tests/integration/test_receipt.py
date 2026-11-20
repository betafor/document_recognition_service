"""Квитанция 1С и подтверждённые связки: POST -> воркер -> квитанция ->
повторная отправка того же файла даёт ExactMatch. RUN_INTEGRATION=1."""
from uuid import uuid4

from sqlalchemy import delete

from tests.integration.test_intake import TOKEN_A, TOKEN_B, _auth, _post, _run, pytestmark  # noqa: F401


async def _process(client, token=TOKEN_A):
    """Принять файл, обработать воркером, вернуть (task_id, результат)."""
    from app.worker import run_once
    task_id = (await _post(client, token)).json()["task_id"]
    assert await run_once() is True
    poll = (await client.get(f"/tasks/{task_id}", headers=_auth(token))).json()
    return task_id, poll["result"]["goods_rows"], poll["status"]


def _receipt(rows, chosen: dict[int, str], key="DOC-1"):
    return {"document_key": key, "rows": [
        {"row_id": r["row_id"], **({"item_guid": chosen[r["row_number"]]} if r["row_number"] in chosen else {})}
        for r in rows
    ]}


def test_receipt_teaches_service_and_next_document_gets_exact_match():
    async def body(client, session_factory):
        from app.models import ConfirmedLinkORM
        guid1, guid2, guid3 = str(uuid4()), str(uuid4()), str(uuid4())
        try:
            tid, rows, status = await _process(client)
            assert status == "SUCCESS_WITH_GAPS" and all(r["match_status"] == "NewItem" for r in rows)

            r = await client.post(f"/tasks/{tid}/resolved", headers=_auth(TOKEN_A),
                                  json=_receipt(rows, {1: guid1, 2: guid2, 3: guid3}))
            assert r.status_code == 200 and r.json() == {"applied": 3, "skipped": 39, "duplicate": False, "rejected_row_ids": []}

            # тот же файл ещё раз: прежняя задача уже завершена, значит новая попытка
            tid2, rows2, status2 = await _process(client)
            assert tid2 != tid and status2 == "SUCCESS_WITH_GAPS"        # остальные 39 строк без связок
            by_line = {x["row_number"]: x for x in rows2}
            assert [by_line[i]["match_status"] for i in (1, 2, 3)] == ["ExactMatch"] * 3
            assert [by_line[i]["item_guid"] for i in (1, 2, 3)] == [guid1, guid2, guid3]
            assert by_line[1]["confidence"] == 1.0
            assert by_line[4]["match_status"] == "NewItem" and by_line[4]["item_guid"] is None
        finally:
            async with session_factory() as s:
                await s.execute(delete(ConfirmedLinkORM).where(ConfirmedLinkORM.database_id == "it-tenant-a"))
                await s.commit()
    _run(body)


def test_same_receipt_twice_is_noop_and_corrected_receipt_wins():
    async def body(client, session_factory):
        from app.models import ConfirmedLinkORM
        old, new = str(uuid4()), str(uuid4())
        try:
            tid, rows, _ = await _process(client)
            url = f"/tasks/{tid}/resolved"
            first = _receipt(rows, {1: old})
            assert (await client.post(url, headers=_auth(TOKEN_A), json=first)).json()["applied"] == 1

            again = (await client.post(url, headers=_auth(TOKEN_A), json=first)).json()
            assert again["duplicate"] is True and again["applied"] == 0           # идемпотентно

            # бухгалтер перепровёл документ и выбрал другую позицию -> побеждает последняя
            fixed = _receipt(rows, {1: new}, key="DOC-1")
            assert (await client.post(url, headers=_auth(TOKEN_A), json=fixed)).json()["applied"] == 1
            _, rows2, _ = await _process(client)
            assert {x["row_number"]: x for x in rows2}[1]["item_guid"] == new
        finally:
            async with session_factory() as s:
                await s.execute(delete(ConfirmedLinkORM).where(ConfirmedLinkORM.database_id == "it-tenant-a"))
                await s.commit()
    _run(body)


def test_links_belong_to_their_client_only():
    async def body(client, session_factory):
        from app.models import ConfirmedLinkORM
        try:
            tid, rows, _ = await _process(client, TOKEN_A)
            await client.post(f"/tasks/{tid}/resolved", headers=_auth(TOKEN_A), json=_receipt(rows, {1: str(uuid4())}))
            _, rows_b, _ = await _process(client, TOKEN_B)                       # тот же файл у другого клиента
            assert all(r["match_status"] == "NewItem" for r in rows_b)
        finally:
            async with session_factory() as s:
                await s.execute(delete(ConfirmedLinkORM).where(ConfirmedLinkORM.database_id.like("it-tenant-%")))
                await s.commit()
    _run(body)


def test_receipt_errors():
    async def body(client, _):
        from uuid import uuid4 as u
        body_ = {"document_key": "K", "rows": []}
        assert (await client.post(f"/tasks/{u()}/resolved", headers=_auth(TOKEN_A), json=body_)).status_code == 404

        tid = (await _post(client, TOKEN_A)).json()["task_id"]                  # принят, но не обработан
        assert (await client.post(f"/tasks/{tid}/resolved", headers=_auth(TOKEN_A), json=body_)).status_code == 409
        assert (await client.post(f"/tasks/{tid}/resolved", headers=_auth(TOKEN_B), json=body_)).status_code == 404  # чужая
        assert (await client.post(f"/tasks/{tid}/resolved", headers=_auth(TOKEN_A), json={"rows": []})).status_code == 422
    _run(body)


def test_every_confirmation_is_logged_with_author_and_editor_and_history_is_kept():
    async def body(client, session_factory):
        from sqlalchemy import select
        from app.models import ConfirmationLogORM, ConfirmedLinkORM
        old, new = str(uuid4()), str(uuid4())
        tid, rows, _ = await _process(client)
        url = f"/tasks/{tid}/resolved"

        first = {**_receipt(rows, {1: old}), "author": "Іваненко", "editor": "Іваненко"}
        await client.post(url, headers=_auth(TOKEN_A), json=first)
        fixed = {**_receipt(rows, {1: new}), "author": "Іваненко", "editor": "Петренко"}   # правку внёс другой
        await client.post(url, headers=_auth(TOKEN_A), json=fixed)

        async with session_factory() as s:
            log = (await s.execute(select(ConfirmationLogORM).where(
                ConfirmationLogORM.database_id == "it-tenant-a").order_by(ConfirmationLogORM.id))).scalars().all()
            links = (await s.execute(select(ConfirmedLinkORM).where(
                ConfirmedLinkORM.database_id == "it-tenant-a"))).scalars().all()

        assert [(str(l.item_guid), l.author, l.editor) for l in log] == [
            (old, "Іваненко", "Іваненко"), (new, "Іваненко", "Петренко"),     # история целиком, ничего не затёрто
        ]
        assert all(l.document_key == "DOC-1" and l.confirmed_at for l in log)
        assert {str(l.item_guid): l.last_confirmed_by for l in links} == {old: "Іваненко", new: "Петренко"}
    _run(body)


def test_receipt_without_author_and_editor_is_accepted():
    """Поля необязательны: ответственность записываем, когда 1С её передала."""
    async def body(client, session_factory):
        tid, rows, _ = await _process(client)
        r = await client.post(f"/tasks/{tid}/resolved", headers=_auth(TOKEN_A), json=_receipt(rows, {1: str(uuid4())}))
        assert r.status_code == 200 and r.json()["applied"] == 1
    _run(body)


def test_bad_input_never_reaches_links_and_rejected_rows_are_reported():
    async def body(client, session_factory):
        from sqlalchemy import func, select
        from app.models import ConfirmedLinkORM
        good = str(uuid4())
        try:
            tid, rows, _ = await _process(client)
            url = f"/tasks/{tid}/resolved"
            glued = str(uuid4()) + str(uuid4())                                  # два УИД слиплись
            r = await client.post(url, headers=_auth(TOKEN_A), json=_receipt(rows, {1: glued}))
            assert r.status_code == 422

            stranger = str(uuid4())                                              # чужой row_id + повтор настоящего
            payload = _receipt(rows, {1: good})
            payload["rows"] += [{"row_id": stranger, "item_guid": good},
                                {"row_id": rows[0]["row_id"], "item_guid": str(uuid4())}]
            r = await client.post(url, headers=_auth(TOKEN_A), json=payload)
            data = r.json()
            assert r.status_code == 200 and data["applied"] == 1
            assert set(data["rejected_row_ids"]) == {stranger, rows[0]["row_id"]}

            async with session_factory() as s:                                   # в связках только первая, настоящая
                n = (await s.execute(select(func.count()).select_from(ConfirmedLinkORM)
                                     .where(ConfirmedLinkORM.database_id == "it-tenant-a"))).scalar_one()
            assert n == 1
        finally:
            async with session_factory() as s:
                await s.execute(delete(ConfirmedLinkORM).where(ConfirmedLinkORM.database_id == "it-tenant-a"))
                await s.commit()
    _run(body)


def test_expired_names_are_erased_and_late_receipt_is_410():
    async def body(client, session_factory):
        from sqlalchemy import delete, text
        from app.lifecycle import anonymize_expired
        from app.models import TaskORM, TenantSettingsORM
        try:
            tid_old, rows_old, _ = await _process(client)                        # старая задача (клиент A, срок по умолчанию 30)
            tid_new, _, _ = await _process(client)                               # свежая
            async with session_factory() as s:
                await s.execute(text("UPDATE tasks SET updated_at = now() - interval '31 days' WHERE task_id = :t"),
                                {"t": tid_old})
                await s.commit()
            async with session_factory() as s:
                assert await anonymize_expired(s, 30) == 1
            async with session_factory() as s:
                assert await anonymize_expired(s, 30) == 0                       # идемпотентно

            old = (await client.get(f"/tasks/{tid_old}", headers=_auth(TOKEN_A))).json()
            assert old["status"] == "SUCCESS_WITH_GAPS"
            assert all(r["raw_name"] is None and r["quantity"] is not None for r in old["result"]["goods_rows"])   # ключ есть, имя стёрто
            new = (await client.get(f"/tasks/{tid_new}", headers=_auth(TOKEN_A))).json()
            assert all(r["raw_name"] for r in new["result"]["goods_rows"])   # свежая цела

            r = await client.post(f"/tasks/{tid_old}/resolved", headers=_auth(TOKEN_A),
                                  json=_receipt(rows_old, {1: str(uuid4())}))
            assert r.status_code == 410

            # срок клиента переопределяет умолчание: у B срок 1 день
            async with session_factory() as s:
                s.add(TenantSettingsORM(database_id="it-tenant-b", raw_name_retention_days=1))
                await s.commit()
            tid_b, _, _ = await _process(client, TOKEN_B)
            async with session_factory() as s:
                await s.execute(text("UPDATE tasks SET updated_at = now() - interval '2 days' WHERE task_id = :t"),
                                {"t": tid_b})
                await s.commit()
            async with session_factory() as s:
                assert await anonymize_expired(s, 30) == 1
        finally:
            async with session_factory() as s:
                await s.execute(delete(TenantSettingsORM).where(TenantSettingsORM.database_id.like("it-tenant-%")))
                await s.commit()
    _run(body)
