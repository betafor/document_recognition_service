"""Выдача токена клиенту (администраторская операция, не HTTP-эндпоинт).

  python -m scripts.create_api_key <database_id> [метка]
  python -m scripts.create_api_key --revoke <database_id>

Токен показывается ОДИН раз и нигде не хранится: в базе только его SHA-256
(так же считает app/auth.py). Потерян токен -> выдайте новый, старый отзовите.
Несколько действующих токенов на одного клиента допустимы (ротация)."""
import asyncio
import hashlib
import secrets
import sys

from sqlalchemy import func, update

from app.db import AsyncSessionLocal, engine
from app.models import ApiKeyORM


async def issue(database_id: str, label: str | None) -> None:
    token = secrets.token_urlsafe(32)
    async with AsyncSessionLocal() as session:
        session.add(ApiKeyORM(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            database_id=database_id,
            label=label,
        ))
        await session.commit()
    print(f"database_id: {database_id}")
    print(f"token:       {token}")
    print("Сохраните токен сейчас — повторно его показать нельзя.")


async def revoke(database_id: str) -> None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            update(ApiKeyORM)
            .where(ApiKeyORM.database_id == database_id, ApiKeyORM.revoked_at.is_(None))
            .values(revoked_at=func.now())
        )
        await session.commit()
    print(f"Отозвано токенов: {result.rowcount}")


async def main(argv: list[str]) -> None:
    try:
        if argv and argv[0] == "--revoke" and len(argv) == 2:
            await revoke(argv[1])
        elif 1 <= len(argv) <= 2 and not argv[0].startswith("--"):
            await issue(argv[0], argv[1] if len(argv) == 2 else None)
        else:
            print(__doc__)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
