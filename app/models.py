"""Pydantic-схемы + SQLAlchemy ORM.

Контракты между слоями пайплайна (Raw Matrix JSON, DocumentResultEnvelope)
и таблицы БД (tasks, nomenclature, tenant_settings, api_keys). Тела
методов/бизнес-логика здесь не живут — только структуры данных.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    String,
    Text,
    TIMESTAMP,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSON
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import declarative_base
from pgvector.sqlalchemy import Vector

Base = declarative_base()


# =====================================================================
# Общие enum'ы статусов
# =====================================================================

class TaskStatus(str, Enum):
    ACCEPTED = "ACCEPTED"
    PROCESSING = "PROCESSING"
    SUCCESS = "SUCCESS"                        # все строки ExactMatch
    SUCCESS_WITH_GAPS = "SUCCESS_WITH_GAPS"     # пакет передан, часть строк без item_guid
    REJECTED_UNSUPPORTED_FORMAT = "REJECTED_UNSUPPORTED_FORMAT"
    ERROR = "ERROR"


class MatchStatus(str, Enum):
    EXACT_MATCH = "ExactMatch"
    SUSPICIOUS = "Suspicious"
    NEW_ITEM = "NewItem"


class ColumnRole(str, Enum):
    """Смысл колонки товарной таблицы — присваивается на Этапе 'семантика'
    (шапка + фактический тип данных), см. ColumnMeaningAssigner."""
    LINE_NUMBER = "line_number"
    NOMENCLATURE = "nomenclature"  # <- эту колонку отдаём в vector_search
    QUANTITY = "quantity"
    UNIT = "unit"
    UNIT_CODE = "unit_code"
    PRICE = "price"
    AMOUNT = "amount"
    VAT_RATE = "vat_rate"
    ARTICLE_CODE = "article_code"
    BARCODE = "barcode"
    UNKNOWN = "unknown"


class DocumentClass(str, Enum):
    """Формат файла — определяется controller_manager (Этап 1 пайплайна)."""
    DIGITAL_PDF_INVOICE_LIKE = "digital_pdf_invoice_like"
    SCANNED_IMAGE = "scanned_image_stub"
    OFFICE_DOCUMENT = "office_document_stub"
    CUSTOMS_DECLARATION = "customs_declaration_stub"
    UNKNOWN = "unknown"


class DocumentKind(str, Enum):
    """Бизнес-вид документа — определяется ПОСЛЕ DocumentClass."""
    NAKLADNA = "nakladna"
    ACT = "act"
    TTN = "ttn"
    RAKHUNOK = "rakhunok"
    UNKNOWN = "unknown_kind"


# =====================================================================
# Слой геометрии (Этап 2) — контракт Raw Matrix JSON
# =====================================================================

class Word(BaseModel):
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    page_number: int
    confidence: float = 1.0


class RawMatrixDocument(BaseModel):
    source_document_class: DocumentClass
    pages: list[list[Word]]
    lines: list[list[Word]] | None = None


# =====================================================================
# Слой семантики (Этап 3)
# =====================================================================

class RecognizedIdentifier(BaseModel):
    type: str
    value: str
    context: str


class DocumentHeader(BaseModel):
    doc_number: str | None
    doc_date: str | None
    raw_seller_name: str | None
    recognized_identifiers: list[RecognizedIdentifier] = []


class TableRow(BaseModel):
    line_number: int
    raw_name: str
    unit_code: str | None
    vat_rate: str | None
    quantity: float
    price: float | None = None
    amount: float | None = None
    match_status: MatchStatus
    item_guid: UUID | None
    confidence: float
    suggestions: list[UUID] = []


# =====================================================================
# Итоговый бизнес-пакет (Этап 5, контракт для 1С)
# =====================================================================

class ParsedLine(BaseModel):
    """Строка, ИЗВЛЕЧЁННАЯ из таблицы, ещё до сопоставления с номенклатурой.
    Отделена от TableRow намеренно: у TableRow match_status/confidence
    обязательны, а на этом этапе матчинга ещё не было — подставлять туда
    заглушку NewItem было бы враньём (неопознанное != не искали)."""
    line_number: int
    raw_name: str
    unit_code: str | None = None
    vat_rate: str | None = None
    quantity: float | None = None
    price: float | None = None
    amount: float | None = None


class DocumentPayload(BaseModel):
    header: DocumentHeader
    table_part: list[TableRow]


class TechnicalHeader(BaseModel):
    schema_version: str = "1.0"
    database_id: str
    document_type: str | None
    timestamp: datetime
    status: TaskStatus


class DocumentResultEnvelope(BaseModel):
    technical_header: TechnicalHeader
    payload: DocumentPayload | None


# =====================================================================
# API-контракты
# =====================================================================

class TaskAcceptedResponse(BaseModel):
    task_id: UUID
    status: TaskStatus


class RowResolutionRequest(BaseModel):
    resolved_item_guid: UUID


class NomenclatureSyncRequest(BaseModel):
    """database_id сюда НЕ входит — резолвится из токена (см. app/auth.py)."""
    item_guid: UUID
    item_name: str
    print_name: str | None = None
    barcodes: list[str] = []


class NomenclatureBulkImportRequest(BaseModel):
    """Холодный старт тенанта — массовая начальная загрузка каталога."""
    items: list[NomenclatureSyncRequest]


class BulkImportAcceptedResponse(BaseModel):
    job_id: UUID
    items_accepted: int


class DocumentTypeConfig(BaseModel):
    """Параметрическая конфигурация под конкретный DocumentKind."""
    kind: DocumentKind
    expected_table_classes: list[str]
    table_header_may_repeat_on_new_page: bool
    price_and_amount_required: bool
    quantity_signal_words: set[str]
    block_patterns: list[tuple] | None = None
    parsed_rules: list[tuple] | None = None
    fixed_column_layout: dict[int, str] | None = None
    """
    Карта "номер колонки -> смысл" для документов с ЗАКОНОДАТЕЛЬНО
    ФИКСИРОВАННОЙ формой (например, ТТН, Додаток 7) — для них DocumentKind
    САМ ПО СЕБЕ определяет структуру, текст заголовка/тип данных не нужны
    как первичный источник истины (могут использоваться только как
    подтверждение). None — для свободных коммерческих форм (накладна/акт/
    рахунок), где раскладка колонок варьируется от генератора к генератору
    и должна определяться через данные + текст заголовка на месте.
    """



# =====================================================================
# SQLAlchemy ORM
# =====================================================================

class TaskORM(Base):
    __tablename__ = "tasks"
    task_id = Column(PG_UUID, primary_key=True)
    database_id = Column(String(50), nullable=False, index=True)
    file_hash = Column(String(64), nullable=False)  # SHA-256 сырых байт файла —
    # защита от повторной отправки того же файла нетерпеливым пользователем
    # ДО получения результата (не идемпотентность всего процесса, а узкая
    # защита от дублирующего клика). Дедуп ищет только среди ACCEPTED/
    # PROCESSING — если предыдущая попытка завершилась ERROR, повторная
    # отправка должна дать НОВУЮ попытку, а не вернуть тот же дохлый task_id.
    status = Column(String(30), nullable=False, default="ACCEPTED")
    error_message = Column(Text, nullable=True)
    result_json = Column(JSON, nullable=True)
    anonymized_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True))
    updated_at = Column(TIMESTAMP(timezone=True))


class NomenclatureORM(Base):
    __tablename__ = "nomenclature"
    database_id = Column(String(50), primary_key=True)
    item_guid = Column(PG_UUID, primary_key=True)
    item_name = Column(Text, nullable=False)
    print_name = Column(Text, nullable=True)
    barcodes = Column(ARRAY(Text), nullable=True)
    text_vector = Column(Vector(768), nullable=False)
    updated_at = Column(TIMESTAMP(timezone=True))


class TenantSettingsORM(Base):
    __tablename__ = "tenant_settings"
    database_id = Column(String(50), primary_key=True)
    exact_match_threshold = Column(Float, default=0.85)
    suspicious_threshold = Column(Float, default=0.60)
    max_suggestions = Column(Integer, default=3)
    ambiguous_group_as_decimal = Column(Boolean, default=False)
    embedding_model = Column(String(100), default="multilingual-e5-base")
    updated_at = Column(TIMESTAMP(timezone=True))


class ApiKeyORM(Base):
    """Bearer-токен -> database_id. token_hash хранится хэшированным."""
    __tablename__ = "api_keys"
    token_hash = Column(String(64), primary_key=True)
    database_id = Column(String(50), nullable=False, index=True)
    label = Column(String(200), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True))
    revoked_at = Column(TIMESTAMP(timezone=True), nullable=True)
