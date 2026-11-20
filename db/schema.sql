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
    article TEXT,
    unit TEXT,
    name_norm TEXT,                 -- нормализованное название (app/normalize.py): точное совпадение и pg_trgm
    text_vector vector(768),        -- NULL, пока эмбеддинги не считаются (слой вектора ещё не включён)
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (database_id, item_guid)
);

-- Для баз, где таблица уже была создана раньше (идемпотентно); должно идти до индексов ниже
ALTER TABLE nomenclature ADD COLUMN IF NOT EXISTS article TEXT;
ALTER TABLE nomenclature ADD COLUMN IF NOT EXISTS unit TEXT;
ALTER TABLE nomenclature ADD COLUMN IF NOT EXISTS name_norm TEXT;
ALTER TABLE nomenclature ALTER COLUMN text_vector DROP NOT NULL;

CREATE INDEX IF NOT EXISTS idx_nomenclature_vector
ON nomenclature
USING hnsw (text_vector vector_cosine_ops)
WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_nomenclature_barcodes ON nomenclature USING gin (barcodes);
CREATE INDEX IF NOT EXISTS idx_nomenclature_article ON nomenclature (database_id, article);
CREATE INDEX IF NOT EXISTS idx_nomenclature_name_norm ON nomenclature (database_id, name_norm);

-- Нечёткий поиск по названию (pg_trgm). Расширение «доверенное» (trusted), его может создать
-- владелец базы; если прав нет — схема всё равно применится, а сообщение подскажет, что делать.
DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'pg_trgm не создан (нет прав): попросите админов выполнить CREATE EXTENSION pg_trgm';
END $$;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
        CREATE INDEX IF NOT EXISTS idx_nomenclature_name_trgm
            ON nomenclature USING gin (name_norm gin_trgm_ops);
    END IF;
END $$;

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


-- Память подтверждений (из квитанции /resolved), строго по database_id
CREATE TABLE IF NOT EXISTS confirmed_links (
    database_id VARCHAR(50) NOT NULL,
    name_norm TEXT NOT NULL,
    item_guid UUID NOT NULL,
    confirm_count INT NOT NULL DEFAULT 1,
    last_confirmed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (database_id, name_norm, item_guid)
);

-- Дополнения к уже созданным таблицам (идемпотентно: безопасно при повторе)
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS document_key VARCHAR(100);
ALTER TABLE tenant_settings ADD COLUMN IF NOT EXISTS raw_name_retention_days INT NOT NULL DEFAULT 30;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS file_bytes BYTEA;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS receipt_hash VARCHAR(64);
ALTER TABLE confirmed_links ADD COLUMN IF NOT EXISTS last_confirmed_by VARCHAR(200);
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS client_ref VARCHAR(200);

-- Журнал подтверждений: только добавление записей (кто, когда, что выбрал)
CREATE TABLE IF NOT EXISTS confirmation_log (
    id BIGSERIAL PRIMARY KEY,
    database_id VARCHAR(50) NOT NULL,
    task_id UUID NOT NULL,
    document_key VARCHAR(100),
    row_id UUID NOT NULL,
    name_norm TEXT NOT NULL,
    item_guid UUID NOT NULL,
    author VARCHAR(200),
    editor VARCHAR(200),
    confirmed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_confirmation_log_db ON confirmation_log(database_id, task_id);
