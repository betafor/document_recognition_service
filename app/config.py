"""Глобальные настройки окружения (не per-tenant).

Параметры БД берутся из .env (в git не попадает). DATABASE_URL строится
через sqlalchemy URL.create, а не f-строкой: в пароле бывают @ # : / %,
и они ломают разбор адреса."""
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    POSTGRES_SERVER: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "docrec"
    POSTGRES_USER: str = "docrec"
    POSTGRES_PASSWORD: str = "docrec_dev_password"
    # Рабочая схема, выданная админами: у пользователя нет прав создавать
    # свои схемы, а в public писать, как правило, нельзя.
    POSTGRES_SCHEMA: str = "public"

    EMBEDDING_MODEL_ENDPOINT: str = ""  # заполним на Этапе matching

    @property
    def DATABASE_URL(self) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_SERVER,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        )


settings = Settings()
