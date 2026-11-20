"""Пишет JSON Schema публичных контрактов в папку schema/:
    document.v1.schema.json     — контейнер drs.document (вход разбора, результат «файл -> контейнер»);
    result.v1.schema.json       — результат drs.result (ответ сервиса для 1С);
    request.v1.schema.json      — запрос drs.request (отправка файла в POST /documents);
    nomenclature.v1.schema.json — запрос drs.nomenclature (загрузка номенклатуры, POST /nomenclature/bulk-import).
Запуск из корня проекта: python -m scripts.export_schema
Тесты tests/unit/test_*_schema.py сверяют файлы с моделями — после правки модели
запустите скрипт и закоммитьте обновлённые файлы (а при несовместимой правке поднимите версию).

Правило «все ключи на месте» относится к тому, что ОТДАЁТ сервис (контейнер и результат): там required = все
properties. Запросы клиента снисходительнее: необязательные поля можно не присылать."""
import json
from pathlib import Path

from app.models import (CONTAINER_SCHEMA, CONTAINER_SCHEMA_VERSION, NOMENCLATURE_SCHEMA, REQUEST_SCHEMA,
                        REQUEST_SCHEMA_VERSION, RESULT_SCHEMA, RESULT_SCHEMA_VERSION, DocumentRequest,
                        DocumentResult, ExtractedDocument, NomenclatureBulkImportRequest)

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schema"
SCHEMA_PATH = SCHEMA_DIR / "document.v1.schema.json"          # контейнер (имя сохранено для тестов)
RESULT_SCHEMA_PATH = SCHEMA_DIR / "result.v1.schema.json"
REQUEST_SCHEMA_PATH = SCHEMA_DIR / "request.v1.schema.json"
NOMENCLATURE_SCHEMA_PATH = SCHEMA_DIR / "nomenclature.v1.schema.json"


def _require_all_properties(node) -> None:
    """Правило формы «все ключи на месте»: в схеме required = все properties каждого объекта
    (pydantic помечает необязательными поля с default, а в выдаче они присутствуют всегда)."""
    if isinstance(node, dict):
        if "properties" in node:
            node["required"] = sorted(node["properties"])
        for v in node.values():
            _require_all_properties(v)
    elif isinstance(node, list):
        for v in node:
            _require_all_properties(v)


def _finish(schema: dict, name: str, version: str) -> dict:
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"urn:drs:{name}:{version}"
    schema["title"] = f"{name} {version}"
    return schema


def _build(model, name: str, version: str) -> dict:
    """Схема того, что отдаёт сервис: все ключи обязательны."""
    schema = model.model_json_schema(mode="serialization", by_alias=True)
    _require_all_properties(schema)
    return _finish(schema, name, version)


def _build_request(model, name: str, version: str) -> dict:
    """Схема того, что присылает клиент: обязательны только поля без значения по умолчанию."""
    return _finish(model.model_json_schema(mode="validation", by_alias=True), name, version)


def build_schema() -> dict:
    return _build(ExtractedDocument, CONTAINER_SCHEMA, CONTAINER_SCHEMA_VERSION)


def build_result_schema() -> dict:
    return _build(DocumentResult, RESULT_SCHEMA, RESULT_SCHEMA_VERSION)


def build_request_schema() -> dict:
    return _build_request(DocumentRequest, REQUEST_SCHEMA, REQUEST_SCHEMA_VERSION)


def build_nomenclature_schema() -> dict:
    return _build_request(NomenclatureBulkImportRequest, NOMENCLATURE_SCHEMA, REQUEST_SCHEMA_VERSION)


def _render(schema: dict) -> str:
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def render() -> str:
    return _render(build_schema())


def render_result() -> str:
    return _render(build_result_schema())


def render_request() -> str:
    return _render(build_request_schema())


def render_nomenclature() -> str:
    return _render(build_nomenclature_schema())


if __name__ == "__main__":
    SCHEMA_DIR.mkdir(exist_ok=True)
    for path, text in ((SCHEMA_PATH, render()), (RESULT_SCHEMA_PATH, render_result()),
                       (REQUEST_SCHEMA_PATH, render_request()), (NOMENCLATURE_SCHEMA_PATH, render_nomenclature())):
        path.write_text(text, encoding="utf-8")
        print(f"записано: {path}")
