"""AsyncSessionLocal, engine — доступ к PostgreSQL.

search_path выставляется на рабочую схему на уровне соединения, поэтому
модели и SQL не привязаны к имени схемы. 'public' добавлен вторым, чтобы
находились типы расширения vector, если оно стоит там."""
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    connect_args={"server_settings": {"search_path": f"{settings.POSTGRES_SCHEMA},public"}},
)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session():
    """FastAPI-зависимость: одна сессия на запрос."""
    async with AsyncSessionLocal() as session:
        yield session
