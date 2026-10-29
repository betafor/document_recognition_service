"""Проверка подключения к БД и расширения vector.
Запуск из корня проекта:  python -m scripts.check_db
Ничего не создаёт и не меняет — только читает."""
import asyncio

from sqlalchemy import text

from app.config import settings
from app.db import engine


async def main() -> None:
    print(f"Сервер: {settings.POSTGRES_SERVER}:{settings.POSTGRES_PORT}, "
          f"БД: {settings.POSTGRES_DB}, схема: {settings.POSTGRES_SCHEMA}")
    async with engine.connect() as conn:
        print("Версия:", (await conn.execute(text("select version()"))).scalar())
        print("search_path:", (await conn.execute(text("show search_path"))).scalar())
        print("vector:", (await conn.execute(text(
            "select extversion from pg_extension where extname = 'vector'"))).scalar())
        print("Таблицы в схеме:", [r[0] for r in await conn.execute(text(
            "select table_name from information_schema.tables where table_schema = :s order by 1"),
            {"s": settings.POSTGRES_SCHEMA})])
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
