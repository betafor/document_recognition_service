# Развёртывание на Docker-сервере

Сервис запускается одним контейнером `document-recognition-service` (API и воркер разбора в одном процессе).
PostgreSQL уже работает на сервере и в production Compose не поднимается.
Production-файл: `compose.prod.yaml`.

## Текущее production-состояние

Проверено 21.11.2026 на Docker-сервере и с сервера 1С Chilla:

- каталог: `/opt/document_recognition_service`
- ветка: `main`
- контейнер: `document-recognition-service`
- образ: `document-recognition-service:latest`
- HTTP LAN: `10.3.1.25:8001 -> container:8000`
- HTTP Check Point VPN: `10.0.254.10:8001 -> container:8000`
- клиент 1С Chilla: `172.16.2.245`
- проверка с клиента 1С: `Invoke-RestMethod http://10.0.254.10:8001/health` -> `status: ok`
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
- В PostgreSQL: база, пользователь и рабочая схема с правами на создание таблиц; расширения `vector` и `pg_trgm`.
- Доступ контейнера к БД разрешён в PostgreSQL.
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
APP_BIND_CHECKPOINT='10.0.254.10'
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
curl -sS http://10.0.254.10:8001/health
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
curl -sS http://10.0.254.10:8001/health
```

Файл документа хранится в задаче только на время обработки, поэтому перезапуск контейнера безопасен: незавершённые
задачи (`PROCESSING` дольше `STALE_PROCESSING_MINUTES`) воркер вернёт в очередь сам.

## Сканы и фото (OCR)

Распознавание снимков накладных (JPEG, PNG, TIFF, BMP, WebP), PDF без текста и PDF «снимок + комментарий» встроено,
но **по умолчанию выключено**: `OCR_ENABLED=false`. Пока флаг выключен, такие файлы получают
`REJECTED_UNSUPPORTED_FORMAT`, как раньше.

- В образ добавлены `tesseract-ocr` и языковые данные `ukr`, `rus`, `eng`, `pol` (apt в `Dockerfile`), в зависимости —
  `opencv-python-headless` и `pytesseract`. Образ после этого тяжелее примерно на 150–250 МБ; видеокарта не нужна,
  считается на процессоре (страница — 5–15 с).
- Включение: в `.env` на сервере `OCR_ENABLED=true`, затем `docker compose -f compose.prod.yaml up -d`.
  Языки меняются переменной `OCR_LANGS` (по умолчанию `ukr+rus+eng+pol`).
- Фото разбирается так: поиск листа и выпрямление перспективы, снятие теней, выравнивание наклона и поворота на 90°,
  распознавание слов, таблица по линиям сетки. Дальше работает тот же разбор, что и для цифрового PDF.
- Таблицы без линий сетки пока не восстанавливаются: по такому снимку задача завершится ошибкой «таблица не найдена»,
  а не неверными числами.
- Перед включением нужно согласовать с заказчиком объём (фото в первоначальную договорённость не входили).

## Сеть и безопасность

- Внутри контейнера сервис всегда слушает порт `8000`.
- На хосте сервис публикуется только на двух конкретных интерфейсах:
  - `10.3.1.25:8001` — внутренняя LAN;
  - `10.0.254.10:8001` — интерфейс `wg-checkpoint` для клиентов через Check Point VPN.
- Публикация на `0.0.0.0` намеренно не используется, чтобы сервис не слушал остальные интерфейсы хоста
  (например `wg-wz`).
- Порт `8000` хоста уже используется другим сервисом, поэтому для Document Recognition закреплён `8001`.
- Клиент из сети Check Point должен обращаться к `http://10.0.254.10:8001`.
- Клиент из LAN может обращаться к `http://10.3.1.25:8001`.

### Маршрут Chilla через Check Point / WireGuard

Для сервера 1С Chilla `172.16.2.245` нужны обе части конфигурации:

1. На Docker-сервере в `/etc/wireguard/wg-checkpoint.conf` адрес клиента должен входить в `AllowedIPs` peer:

```text
172.16.2.245/32
```

После применения маршрут должен выглядеть так:

```text
172.16.2.245 dev wg-checkpoint src 10.0.254.10
```

2. На MikroTik ответ от Document Recognition должен быть разрешён до общего правила
   `itadv WG drop rest`. Рабочее узкое правило:

```routeros
/ip/firewall/filter/add chain=forward action=accept src-address=10.0.254.10 dst-address=172.16.2.245 protocol=tcp src-port=8001 place-before=3 comment="document recognition -> Chilla 1C"
```

Смысл правила: разрешить только ответы TCP сервиса `10.0.254.10:8001` серверу 1С `172.16.2.245`,
не открывая весь трафик из сети `10.0.254.0/24`.

Проверка с Windows-сервера 1С:

```powershell
Test-NetConnection 10.0.254.10 -Port 8001
Invoke-RestMethod http://10.0.254.10:8001/health
```

Рабочий результат подтверждён: `status = ok`.

- Если доступ к сервису когда-либо потребуется через интернет, прямой HTTP использовать нельзя: токен и документы
  поставщиков должны идти через TLS reverse proxy.
- `.env` с паролем БД лежит только на сервере, в git и в образ не попадает.
- Логи: `docker compose -f compose.prod.yaml logs -f document-recognition` (ротация 5 × 20 МБ).
- Резервную копию БД и срок хранения `confirmation_log` определяет тот, кто отвечает за PostgreSQL.
