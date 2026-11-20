# Развёртывание на Docker-сервере

Сервис — один контейнер `drs-app` (API и воркер разбора в одном процессе). PostgreSQL уже работает
на сервере, в compose его нет. Файл: `docker-compose.prod.yml`.

## Что нужно заранее
- Docker и плагин compose на сервере.
- В PostgreSQL: база, пользователь и рабочая схема с правами на создание таблиц; расширения `vector` и `pg_trgm`
  (создаёт администратор БД: `CREATE EXTENSION vector; CREATE EXTENSION pg_trgm;` в схеме `document_ocr`).
- Доступ контейнера к БД: в `pg_hba.conf` разрешён адрес, с которого контейнер приходит на БД
  (если БД на этом же сервере — подсеть Docker или IP сервера).

## Первый запуск
```bash
git clone https://github.com/betafor/document_recognition_service
cd document_recognition_service
git checkout <ветка-или-тег>        # main после слияния

cp .env.example .env                # заполнить: адрес БД, база, пользователь, пароль, схема
chmod 600 .env

docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml run --rm app python -m scripts.check_db      # подключение и расширения
docker compose -f docker-compose.prod.yml run --rm app python -m scripts.apply_schema  # таблицы (идемпотентно)
docker compose -f docker-compose.prod.yml up -d
curl http://localhost:8000/health   # {"status":"ok"}
```

## Токен клиента
```bash
docker compose -f docker-compose.prod.yml exec app python -m scripts.create_api_key <database_id> "<метка>"
```
Токен показывается один раз; в базе только его хэш. `database_id` определяется по токену, из запросов он не берётся.

## Обновление
```bash
git pull
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml run --rm app python -m scripts.apply_schema   # если менялась db/schema.sql
docker compose -f docker-compose.prod.yml up -d
```
Файл документа хранится в задаче только на время обработки, поэтому перезапуск контейнера безопасен: незавершённые
задачи (`PROCESSING` дольше `STALE_PROCESSING_MINUTES`) воркер вернёт в очередь сам.

## Сеть и безопасность
- Порт по умолчанию 8000 на всех интерфейсах (`APP_PORT`, `APP_BIND` в `.env` или окружении). Сервис сам по HTTPS не отдаёт.
  - Сервер 1С и сервис в одной внутренней сети или по VPN, порт наружу не открыт: достаточно `http://адрес:8000`.
  - 1С обращается через интернет: HTTP нельзя, в нём идут токен и документы поставщиков. Нужен обратный прокси с TLS;
    тогда сервис слушает только его (`APP_BIND=127.0.0.1`), а 1С ходит на `https://...` (порт 443).
- `.env` с паролем БД лежит только на сервере, в git и в образ не попадает.
- Логи: `docker compose -f docker-compose.prod.yml logs -f app` (ротация 5 × 20 МБ).
- Резервную копию БД и срок хранения `confirmation_log` определяет тот, кто отвечает за PostgreSQL.
