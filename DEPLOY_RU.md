# Развёртывание на Docker-сервере

Сервис запускается одним контейнером `document-recognition-service` (API и воркер разбора в одном процессе).
PostgreSQL уже работает на сервере и в production Compose не поднимается.
Production-файл: `compose.prod.yaml`.

## Текущее production-состояние

Проверено 20.11.2026 на Docker-сервере:

- каталог: `/opt/document_recognition_service`
- ветка: `main`
- контейнер: `document-recognition-service`
- образ: `document-recognition-service:latest`
- HTTP: `10.3.1.25:8001 -> container:8000`
- PostgreSQL: `10.3.1.25:5432`
- PostgreSQL version: `17.11`
- база: `document_ocr_db`
- схема: `document_ocr`
- пользователь БД: `document_ocr`
- `search_path`: `document_ocr,public`
- pgvector: `0.8.6`
- pg_trgm: `1.6`
- `scripts.check_db`: успешно
- `scripts.apply_schema`: успешно
- контейнер после запуска: `healthy`

Production не поднимает отдельный PostgreSQL и не использует dev-compose с PostgreSQL 16.

## Что нужно заранее

- Docker и плагин compose на сервере.
- В PostgreSQL: база, пользователь и рабочая схема с правами на создание таблиц; расширения `vector` и `pg_trgm`
  (создаёт администратор БД: `CREATE EXTENSION vector;` и `CREATE EXTENSION pg_trgm;`).
- Доступ контейнера к БД: в `pg_hba.conf` разрешён адрес, с которого контейнер приходит на БД
  (если БД на этом же сервере — подсеть Docker или IP сервера).
- Пароль пользователя БД должен быть уникальным production-секретом. Старый пароль ранее попадал в
  `.env.example` и остаётся в истории Git, поэтому его необходимо заменить. Сам пароль в репозиторий не коммитить.

## Первый запуск

Для приватного репозитория на нашем сервере используется уже настроенный SSH-ключ GitHub:

```bash
sudo mkdir -p /opt/document_recognition_service
sudo chown sahsa:sahsa /opt/document_recognition_service
git clone git@github.com:betafor/document_recognition_service.git /opt/document_recognition_service
cd /opt/document_recognition_service

cp .env.example .env
chmod 600 .env
```

Production-параметры нашего сервера:

```env
POSTGRES_SERVER='10.3.1.25'
POSTGRES_PORT=5432
POSTGRES_DB='document_ocr_db'
POSTGRES_USER='document_ocr'
POSTGRES_PASSWORD='<production-secret>'
POSTGRES_SCHEMA='document_ocr'

APP_BIND='10.3.1.25'
APP_PORT=8001
```

Сборка и инициализация:

```bash
docker compose -f compose.prod.yaml build
docker compose -f compose.prod.yaml run --rm document-recognition python -m scripts.check_db
docker compose -f compose.prod.yaml run --rm document-recognition python -m scripts.apply_schema
docker compose -f compose.prod.yaml up -d
```

Проверка:

```bash
docker ps --filter name=document-recognition-service
curl -sS http://10.3.1.25:8001/health
```

Ожидаемый ответ health endpoint:

```json
{"status":"ok"}
```

## Токен клиента

```bash
docker compose -f compose.prod.yaml exec document-recognition python -m scripts.create_api_key <database_id> "<метка>"
```

Токен показывается один раз; в базе только его хэш. `database_id` определяется по токену, из запросов он не берётся.

## Обновление

```bash
cd /opt/document_recognition_service
git pull
docker compose -f compose.prod.yaml build
docker compose -f compose.prod.yaml run --rm document-recognition python -m scripts.apply_schema
docker compose -f compose.prod.yaml up -d
docker ps --filter name=document-recognition-service
curl -sS http://10.3.1.25:8001/health
```

Файл документа хранится в задаче только на время обработки, поэтому перезапуск контейнера безопасен: незавершённые
задачи (`PROCESSING` дольше `STALE_PROCESSING_MINUTES`) воркер вернёт в очередь сам.

## Сеть и безопасность

- Порт снаружи задаётся `APP_PORT`, адрес привязки — `APP_BIND` (в `.env`).
- На нашем сервере: `APP_PORT=8001`, `APP_BIND=10.3.1.25`; внутри контейнера сервис всегда слушает `8000`.
- Порт `8000` хоста уже используется другим сервисом, поэтому для Document Recognition закреплён `8001`.
- Сервер 1С и сервис работают по внутренней сети/VPN: используется `http://10.3.1.25:8001`.
- Если доступ к сервису когда-либо потребуется через интернет, прямой HTTP использовать нельзя: токен и документы
  поставщиков должны идти через TLS reverse proxy. В таком варианте `APP_BIND` следует изменить на `127.0.0.1`,
  а внешний доступ публиковать через HTTPS/443.
- `.env` с паролем БД лежит только на сервере, в git и в образ не попадает.
- Логи: `docker compose -f compose.prod.yaml logs -f document-recognition` (ротация 5 × 20 МБ).
- Резервную копию БД и срок хранения `confirmation_log` определяет тот, кто отвечает за PostgreSQL.
