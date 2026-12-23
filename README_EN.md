# Document Recognition Service

An asynchronous microservice that recognises incoming supplier documents. It accepts a file (digital PDF, Excel, Word), extracts
the header, identifiers and the goods table, and matches item names against the client's nomenclature in 1C. The result is returned as a
plain JSON contract. The service **never creates master data** (counterparties, nomenclature): that stays in 1C.

It is multi-tenant: each client (a 1C database) is identified by its token, and tenants are isolated from each other.

- Stack: Python 3.12, FastAPI, PostgreSQL (`pgvector`, `pg_trgm`; 17 in production, 16 in the dev compose), SQLAlchemy with asyncpg.
- Deployment: a single Docker container (API and parsing worker in one process), see [DEPLOY_RU.md](DEPLOY_RU.md) (Russian).
- Contracts: JSON Schema in [`schema/`](schema/).
- Full documentation (Ukrainian): [README_UA.md](README_UA.md).

## How it works

1. The client sends a file to `POST /documents` and receives a `task_id` (HTTP 202).
2. The worker parses the file: document kind, goods table, header and rows.
3. Row names are matched against the client's nomenclature.
4. The client polls `GET /tasks/{task_id}` until the result is ready and fills the document in 1C.
5. When the operator confirms their choices, 1C sends a receipt to `POST /tasks/{task_id}/resolved`. Confirmed links are remembered, so the same name matches exactly next time.

The file is kept only while the task is being processed.

## Supported input

| Format | Supported |
| --- | --- |
| PDF with a text layer (digital) | yes |
| Excel `.xlsx` and `.xls` (97-2003), Word `.docx` without macros | yes |
| Scans and photos, legacy `.doc` / `.xls`, macro files, damaged archives | no, status `REJECTED_UNSUPPORTED_FORMAT` |

The format is detected from the content, not the file name. The size limit is 20 MB (`MAX_UPLOAD_MB`); a larger file gets HTTP 413. OCR for scans and photos is planned.

## API

Every request except `GET /health` needs `Authorization: Bearer <token>`. The `database_id` is taken **only from the token**, never from the request.

| Method and path | Purpose |
| --- | --- |
| `GET /health` | Service health check. |
| `POST /documents` | Submit a file: JSON `drs.request` (base64) or `multipart/form-data` with a `file` field. Returns 202 and a `task_id`. |
| `GET /tasks/{task_id}` | Task status and the `drs.result` once processing is finished. |
| `POST /tasks/{task_id}/resolved` | 1C receipt with the operator's choice for each row. Idempotent. Returns 410 once item names have been erased. |
| `POST /nomenclature/bulk-import` | Load nomenclature in batches (up to 5000 items). Known items are updated, new ones added. |
| `POST /nomenclature/sync` | A single new or changed item. |

Interactive documentation is available at `/docs` on a running instance.

```bash
curl -sS -H "Authorization: Bearer $TOKEN" -F "file=@invoice.pdf" http://HOST:8001/documents
curl -sS -H "Authorization: Bearer $TOKEN" http://HOST:8001/tasks/<task_id>
```

Task statuses: `ACCEPTED`, `PROCESSING`, `SUCCESS`, `SUCCESS_WITH_GAPS` (parsed, but some data is missing), `ERROR`, `REJECTED_UNSUPPORTED_FORMAT`.

The `drs.result` contract has `meta`, `document` (kind, number, date, seller, identifiers exactly as printed) and `goods_rows`
(`row_id`, `row_number`, `raw_name`, `article` only when present in the document, `unit`, `unit_code`, `vat_rate`, `quantity`, `price`, `amount`,
`match_status`, `item_guid`, `confidence`, `suggested_item_guids`). All keys are always present (`null` or `[]` when there is no value). Numbers are returned as printed.
See [`schema/`](schema/) for the exact schemas and examples.

## Matching

Matching is done by the normalised name only:

1. A link confirmed by an operator gives `ExactMatch`.
2. An exact match of the normalised name with the client's nomenclature gives `ExactMatch` (several items with the same name give `Suspicious` with candidates).
3. Fuzzy search (`pg_trgm`, threshold 0.30) gives up to three candidates, **always `Suspicious`, never `ExactMatch`**.
4. Otherwise `NewItem`.

Article and barcode are not used for matching in the service: the article is returned as is, and matching by code is done on the 1C side.

## Data and security

- A client token is created with `python -m scripts.create_api_key <database_id> "<label>"` and shown once; only its hash is stored.
- Item names from the file (`raw_name`) are erased after 30 days (`RAW_NAME_RETENTION_DAYS`, overridable per client in `tenant_settings`).
- Real client documents and third-party personal data never go into the repository.
- The service speaks plain HTTP and is meant for an internal network or VPN. Internet access requires a TLS reverse proxy.

## Development

```bash
pip install -r requirements-dev.txt
cp .env.example .env            # fill in the database parameters
python -m scripts.check_db
python -m scripts.apply_schema  # idempotent
uvicorn app.main:app --reload

python -m pytest tests -q                    # without a database, some tests are skipped
RUN_INTEGRATION=1 python -m pytest tests -q  # with a database
```

Some tests run real documents from `tests/fixtures/sample_documents/`. That directory is git-ignored, so those tests fail with "file not found" when it is absent. That is not a regression.
