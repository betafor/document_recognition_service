"""Применяет db/schema.sql к базе из .env. Идемпотентно (IF NOT EXISTS),
повторный запуск ничего не ломает.
Запуск из корня проекта:  python -m scripts.apply_schema"""
import asyncio
from pathlib import Path

from app.db import engine

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


async def main() -> None:
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    async with engine.connect() as conn:
        raw = await conn.get_raw_connection()
        # простой протокол asyncpg: допускает много команд в одной строке
        await raw.driver_connection.execute(sql)
        await conn.commit()
    await engine.dispose()
    print("Схема применена. Проверьте: python -m scripts.check_db")


if __name__ == "__main__":
    asyncio.run(main())
