"""Этап 4: сопоставление строк с номенклатурой клиента.

Каскад (решено):
  1. confirmed_links — связка, подтверждённая человеком в 1С              -> ExactMatch      [готово]
  2. точное совпадение нормализованного названия с номенклатурой клиента   -> ExactMatch      [готово]
  3. штрихкод/артикул                                                      -> ExactMatch      [позже: ParsedLine их пока не несёт]
  4. pg_trgm: похожие названия — только КАНДИДАТЫ для оператора             -> Suspicious      [готово]
  5. вектор (pgvector, multilingual-e5-base) — поставщик кандидатов, не судья [позже]
Нечёткий результат НИКОГДА не становится ExactMatch: «Молоко 2,5% 900 г» и «Молоко 3,2% 900 г»
почти одинаковы по буквам, различает их человек. ExactMatch даёт только подтверждённая человеком связка
или полностью совпавшее (после нормализации) название. Ничего похожего -> NewItem.
Подтверждение человека возвращается квитанцией /resolved и пополняет confirmed_links (слой 1)."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import exists, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ConfirmedLinkORM, MatchStatus, NomenclatureORM, ParsedLine, ResultRow
from app.ranking import rank_candidates, stems_of
from app.normalize import normalize_name

# Порог похожести кандидата и их число. 0.30 — значение pg_trgm.similarity_threshold по умолчанию,
# которое использует оператор `%`; будет настраиваться по проверочному набору (TODO: пороги по клиентам).
CANDIDATE_MIN_SIMILARITY = 0.30
MAX_CANDIDATES = 3
# Грубая порядковая оценка для неоднозначного точного совпадения (несколько позиций с одним названием)
AMBIGUOUS_CONFIDENCE = 0.5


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


async def _exact_name_matches(session: AsyncSession, database_id: str, names: set[str]) -> dict[str, list[UUID]]:
    """name_norm -> позиции номенклатуры клиента с таким же нормализованным названием."""
    if not names:
        return {}
    result = await session.execute(
        select(NomenclatureORM.name_norm, NomenclatureORM.item_guid)
        .where(NomenclatureORM.database_id == database_id, NomenclatureORM.name_norm.in_(names))
        .order_by(NomenclatureORM.item_guid)     # порядок детерминирован: один файл -> один результат
    )
    found: dict[str, list[UUID]] = {}
    for name, guid in result.all():
        found.setdefault(name, []).append(guid)
    return found


POOL_SIZE = 30          # сколько ближайших по триграммам позиций брать на переоценку
STEM_POOL_SIZE = 300    # и сколько позиций, содержащих основы слов названия


async def _trigram_candidates(session: AsyncSession, database_id: str, name: str) -> list[tuple[UUID, float]]:
    """Кандидаты для строки: пул из близких по триграммам позиций (`<->` использует индекс) и позиций с общими
    основами слов (находит «Серветка спиртова ВОЛЕС (60*30мм)» для длинного названия поставщика, где сходство по
    триграммам мало), затем переоценка по словам и числам (см. ranking.py). Лучшие первыми."""
    stems = sorted(stems_of(name), key=len, reverse=True)[:6]
    stem_sql = " OR ".join(f"name_norm LIKE :s{i}" for i in range(len(stems))) or "FALSE"
    params = {"db": database_id, "name": name, "lim": POOL_SIZE, "slim": STEM_POOL_SIZE}
    params.update({f"s{i}": f"%{st}%" for i, st in enumerate(stems)})
    try:
        result = await session.execute(
            text(
                "SELECT item_guid, name_norm, similarity(name_norm, :name) AS sim FROM ("
                " (SELECT item_guid, name_norm FROM nomenclature WHERE database_id = :db "
                "  ORDER BY name_norm <-> :name LIMIT :lim)"
                " UNION "
                f" (SELECT item_guid, name_norm FROM nomenclature WHERE database_id = :db AND ({stem_sql}) LIMIT :slim)"
                ") pool"
            ),
            params,
        )
    except ProgrammingError as exc:
        if "similarity" in str(exc) or "operator does not exist" in str(exc):
            raise RuntimeError("The pg_trgm extension is not installed in the database: "
                               "ask the DBA to run CREATE EXTENSION pg_trgm") from exc
        raise
    pool = [(guid, nm, float(sim)) for guid, nm, sim in result.all()]
    return rank_candidates(name, pool, MAX_CANDIDATES)


def _row(ln: ParsedLine, status: MatchStatus, item_guid, confidence: float,
         suggested: list[UUID] | None = None) -> ResultRow:
    return ResultRow(
        row_number=ln.line_number, raw_name=ln.raw_name, article=ln.article, unit_code=ln.unit_code, unit=ln.unit,
        vat_rate=ln.vat_rate, quantity=ln.quantity, price=ln.price, amount=ln.amount,
        match_status=status, item_guid=item_guid, confidence=confidence,
        suggested_item_guids=suggested or [],
    )


async def match_lines(session: AsyncSession, database_id: str, lines: list[ParsedLine]) -> list[ResultRow]:
    """Каскад по строкам документа (см. описание модуля). У клиента без номенклатуры
    несвязанные строки получают NewItem."""
    norms = [normalize_name(ln.raw_name or "") for ln in lines]   # по позиции в списке: номера строк могут повторяться
    names = {n for n in norms if n}

    links = await _confirmed_links(session, database_id, names)

    # Слои по номенклатуре нужны, только если она у клиента есть: без неё искать не в чем,
    # и расширение pg_trgm такому клиенту не требуется.
    has_nomenclature = (await session.execute(
        select(exists().where(NomenclatureORM.database_id == database_id))
    )).scalar()

    exact: dict[str, list[UUID]] = {}
    fuzzy: dict[str, list[tuple[UUID, float]]] = {}
    if has_nomenclature:
        exact = await _exact_name_matches(session, database_id, names - links.keys())
        for name in sorted(names - links.keys() - exact.keys()):
            fuzzy[name] = await _trigram_candidates(session, database_id, name)

    rows: list[ResultRow] = []
    for ln, name in zip(lines, norms):
        if name in links:
            rows.append(_row(ln, MatchStatus.EXACT_MATCH, links[name], 1.0))
        elif name in exact:
            guids = exact[name]
            if len(guids) == 1:
                rows.append(_row(ln, MatchStatus.EXACT_MATCH, guids[0], 1.0))
            else:   # несколько позиций с одним названием: выбирает человек
                rows.append(_row(ln, MatchStatus.SUSPICIOUS, None, AMBIGUOUS_CONFIDENCE, guids[:MAX_CANDIDATES]))
        elif fuzzy.get(name):
            candidates = fuzzy[name]
            rows.append(_row(ln, MatchStatus.SUSPICIOUS, None, candidates[0][1], [g for g, _ in candidates]))
        else:
            rows.append(_row(ln, MatchStatus.NEW_ITEM, None, 0.0))
    return rows
