-- Только для локального Docker-стенда: в боевой базе расширения создают админы.
-- Выполняется до db/schema.sql (порядок по имени файла в docker-entrypoint-initdb.d).
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
