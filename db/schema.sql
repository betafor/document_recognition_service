-- Применять так (схему document_ocr создали админы, расширение vector уже стоит):
--   psql -h <host> -U document_ocr -d document_ocr_db -f db/schema.sql
-- Все таблицы создаются в рабочей схеме. Приложение ставит тот же search_path
-- при подключении (см. app/db.py, POSTGRES_SCHEMA).
SET search_path TO document_ocr, public;

-- Расширение уже создано админами; создавать его отсюда не нужно
-- (у пользователя нет SUPERUSER). Проверка наличия:
--   SELECT extversion FROM pg_extension WHERE extname = 'vector';

-- Таблица асинхронного жизненного цикла задач
CREATE TABLE IF NOT EXISTS tasks (
    task_id UUID PRIMARY KEY,
    database_id VARCHAR(50) NOT NULL,
    file_hash VARCHAR(64) NOT NULL,  -- SHA-256 сырых байт файла
    status VARCHAR(30) NOT NULL DEFAULT 'ACCEPTED',
    error_message TEXT,
    result_json JSON,
    anonymized_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_tasks_db_status ON tasks(database_id, status);
-- Дедупликация повторной отправки: только среди ещё не завершённых задач
CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_pending_hash
    ON tasks(database_id, file_hash)
    WHERE status IN ('ACCEPTED', 'PROCESSING');

-- Таблица изолированного кэша номенклатуры 1С
CREATE TABLE IF NOT EXISTS nomenclature (
    database_id VARCHAR(50) NOT NULL,
    item_guid UUID NOT NULL,
    item_name TEXT NOT NULL,
    print_name TEXT,
    barcodes TEXT[],
    text_vector vector(768) NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (database_id, item_guid)
);

CREATE INDEX IF NOT EXISTS idx_nomenclature_vector
ON nomenclature
USING hnsw (text_vector vector_cosine_ops)
WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_nomenclature_barcodes ON nomenclature USING gin (barcodes);

-- Per-tenant настройки (пороги confidence, форматирование чисел)
CREATE TABLE IF NOT EXISTS tenant_settings (
    database_id VARCHAR(50) PRIMARY KEY,
    exact_match_threshold FLOAT NOT NULL DEFAULT 0.85,
    suspicious_threshold FLOAT NOT NULL DEFAULT 0.60,
    max_suggestions INT NOT NULL DEFAULT 3,
    ambiguous_group_as_decimal BOOLEAN NOT NULL DEFAULT FALSE,
    embedding_model VARCHAR(100) NOT NULL DEFAULT 'multilingual-e5-base',
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Bearer-токен -> database_id (см. app/auth.py)
CREATE TABLE IF NOT EXISTS api_keys (
    token_hash VARCHAR(64) PRIMARY KEY,
    database_id VARCHAR(50) NOT NULL,
    label VARCHAR(200),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    revoked_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS idx_api_keys_database_id ON api_keys(database_id);
