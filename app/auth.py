"""resolve_tenant: bearer-токен -> database_id, без OAuth/JWT."""
import hashlib

from fastapi import Header, HTTPException
from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models import ApiKeyORM


async def resolve_tenant(authorization: str = Header(...)) -> str:
    token = authorization.removeprefix("Bearer ").strip()
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(ApiKeyORM).where(
                ApiKeyORM.token_hash == token_hash,
                ApiKeyORM.revoked_at.is_(None),
            )
        )
        api_key = result.scalar_one_or_none()

    if api_key is None:
        raise HTTPException(status_code=401, detail="Invalid or revoked token")

    return api_key.database_id
