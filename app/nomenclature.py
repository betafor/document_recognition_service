"""Загрузка номенклатуры клиента: upsert по (database_id, item_guid).

database_id приходит только из токена. Партии независимы: позиция с известным item_guid
обновляется, новая добавляется. Удаления нет — это отдельное решение на потом."""
from __future__ import annotations

from sqlalchemy import case, func, literal_column
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NomenclatureItem, NomenclatureORM
from app.normalize import normalize_name

# 8 полей на позицию, у asyncpg потолок 32767 параметров на запрос -> ≤ 1000 строк за раз
_CHUNK = 1000


async def upsert_items(session: AsyncSession, database_id: str, items: list[NomenclatureItem]) -> tuple[int, int]:
    """Возвращает (создано, обновлено). Повторы item_guid внутри одной партии схлопываются
    (побеждает последний), поэтому создано + обновлено может быть меньше, чем прислано."""
    unique = {item.item_guid: item for item in items}
    values = [
        {
            "database_id": database_id,
            "item_guid": it.item_guid,
            "item_name": it.name,
            "print_name": it.print_name,
            "barcodes": it.barcodes,
            "article": it.article,
            "unit": it.unit,
            "name_norm": normalize_name(it.name),
        }
        for it in unique.values()
    ]
    created = updated = 0
    for start in range(0, len(values), _CHUNK):
        stmt = insert(NomenclatureORM).values(values[start:start + _CHUNK])
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=[NomenclatureORM.database_id, NomenclatureORM.item_guid],
            set_={
                "item_name": excluded.item_name,
                "print_name": excluded.print_name,
                "barcodes": excluded.barcodes,
                "article": excluded.article,
                "unit": excluded.unit,
                "name_norm": excluded.name_norm,
                # название изменилось -> ранее посчитанный вектор недействителен
                "text_vector": case(
                    (NomenclatureORM.item_name.is_distinct_from(excluded.item_name), None),
                    else_=NomenclatureORM.text_vector,
                ),
                "updated_at": func.now(),
            },
        ).returning(literal_column("(xmax = 0)").label("inserted"))
        for (inserted,) in (await session.execute(stmt)).all():
            if inserted:
                created += 1
            else:
                updated += 1
    await session.commit()
    return created, updated
