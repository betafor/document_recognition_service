"""Этап 4: сопоставление строк с номенклатурой клиента.

Каскад (решено, пока НЕ реализован):
  1. confirmed_links — связка, подтверждённая человеком в 1С;
  2. точное совпадение по штрихкоду/артикулу;
  3. pg_trgm (текстовый fuzzy);
  4. вектор (pgvector, multilingual-e5-base).
Любой результат ниже порога -> Suspicious/NewItem; человек подтверждает,
подтверждение возвращается квитанцией /resolved и пополняет confirmed_links."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ConfirmedLinkORM, MatchStatus, NomenclatureORM, ParsedLine, TableRow
from app.normalize import normalize_name


async def embed_text(text: str) -> list[float]:
    raise NotImplementedError  # TODO: решить, локальная модель или EMBEDDING_MODEL_ENDPOINT


async def _confirmed_links(session: AsyncSession, database_id: str, names: set[str]) -> dict[str, "UUID"]:
    """name_norm -> item_guid подтверждённой связки; при нескольких побеждает
    последняя подтверждённая (человек мог исправить выбор)."""
    if not names:
        return {}
    result = await session.execute(
        select(ConfirmedLinkORM.name_norm, ConfirmedLinkORM.item_guid)
        .where(ConfirmedLinkORM.database_id == database_id, ConfirmedLinkORM.name_norm.in_(names))
        .order_by(ConfirmedLinkORM.last_confirmed_at.asc())   # поздние перезапишут ранние
    )
    return {name: guid for name, guid in result.all()}


def _row(ln: ParsedLine, status: MatchStatus, item_guid, confidence: float) -> TableRow:
    return TableRow(
        line_number=ln.line_number, raw_name=ln.raw_name, unit_code=ln.unit_code, unit=ln.unit,
        vat_rate=ln.vat_rate, quantity=ln.quantity, price=ln.price, amount=ln.amount,
        match_status=status, item_guid=item_guid, confidence=confidence,
    )


async def match_lines(session: AsyncSession, database_id: str, lines: list[ParsedLine]) -> list[TableRow]:
    """
    Слой 1 (готов): подтверждённые связки клиента -> ExactMatch, confidence 1.0.
    Остальные слои каскада (штрихкод/артикул, pg_trgm, вектор) ещё не написаны.
    Пока их нет, честно работает случай "сопоставлять не с чем": у клиента нет
    номенклатуры -> оставшиеся строки NewItem. Если номенклатура есть, а слоёв
    нет — NotImplementedError: задача уйдёт в ERROR с понятным сообщением, а не
    получит выдуманный результат.
    """
    links = await _confirmed_links(session, database_id, {normalize_name(ln.raw_name) for ln in lines})
    unresolved = [ln for ln in lines if normalize_name(ln.raw_name) not in links]

    if unresolved:
        has_nomenclature = (await session.execute(
            select(exists().where(NomenclatureORM.database_id == database_id))
        )).scalar()
        if has_nomenclature:
            raise NotImplementedError("Matching cascade is not implemented yet")

    rows = []
    for ln in lines:
        guid = links.get(normalize_name(ln.raw_name))
        rows.append(_row(ln, MatchStatus.EXACT_MATCH, guid, 1.0) if guid
                    else _row(ln, MatchStatus.NEW_ITEM, None, 0.0))
    return rows
