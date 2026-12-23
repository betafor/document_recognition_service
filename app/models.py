"""Pydantic-схемы + SQLAlchemy ORM.

Контракты между слоями пайплайна (Raw Matrix JSON, контейнер drs.document, результат drs.result)
и таблицы БД (tasks, nomenclature, tenant_settings, api_keys). Тела
методов/бизнес-логика здесь не живут — только структуры данных.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sqlalchemy import (
    BigInteger,
    Boolean,
    LargeBinary,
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
    """Class of the source file, detected by the controller manager."""
    DIGITAL_PDF_INVOICE_LIKE = "digital_pdf"
    SCANNED_IMAGE = "scanned_image"
    OFFICE_DOCUMENT = "office_document"
    CUSTOMS_DECLARATION = "customs_declaration"
    UNKNOWN = "unknown"


class DocumentKind(str, Enum):
    """Business type of the document, detected after the file class."""
    # Значения — часть публичного контракта drs.result: английские, без транслита.
    NAKLADNA = "delivery_note"        # накладная (прибуткова, видаткова, faktura, paragon)
    ACT = "service_act"               # акт виконаних робіт
    TTN = "transport_waybill"         # товарно-транспортна накладна
    RAKHUNOK = "payment_invoice"      # рахунок / счёт на оплату
    UNKNOWN = "unknown"


# =====================================================================
# Слой геометрии (Этап 2) — контракт Raw Matrix JSON
# =====================================================================

class Word(BaseModel):
    """A word with its box on the page: points, origin at the top-left corner of the page."""
    text: str
    x0: float = Field(description="Left edge.")
    top: float = Field(description="Top edge, measured from the top of the page.")
    x1: float = Field(description="Right edge.")
    bottom: float = Field(description="Bottom edge, measured from the top of the page.")
    page_number: int = Field(description="Page number, starting from 1.")
    confidence: float = Field(default=1.0, description="Recognition confidence 0..1; 1 for digital text.")


CONTAINER_SCHEMA = "drs.document"
CONTAINER_SCHEMA_VERSION = "1.0"

# Контейнер — публичный контракт: имена ключей и описания в схеме ТОЛЬКО на английском,
# без двусмысленных слов. Русские пояснения — в комментариях здесь, в схему они не попадают.
#   * text_lines — строки ТЕКСТА страницы вне таблиц (не «строки товаров»: те называются rows
#     внутри таблицы и lines в ParsedLine результата);
#   * file_class — класс исходного ФАЙЛА (PDF, офисный документ...), не вид бизнес-документа.


class ContainerSource(BaseModel):
    """Where the container came from. All keys are always present."""
    file_class: DocumentClass = Field(description="Class of the source file (not the business document type).")
    page_count: int = Field(description="Number of pages (sheets); equals the length of `pages`.")
    extractor: str | None = Field(default=None, description="Name of the extractor, e.g. 'pdfplumber'; null if unknown.")


class ExtractedTable(BaseModel):
    """One table of a page."""
    rows: list[list[str | None]] = Field(
        default=[], description="Table rows; a cell is text, or null for an empty or merged cell.")


class ExtractedPage(BaseModel):
    """One page (sheet) of the source file, the same for PDF, Excel, Word and OCR."""
    page_number: int = Field(description="Page number, starting from 1.")
    tables: list[ExtractedTable] = Field(
        default=[], description="All tables of the page in reading order. No table is marked as the main one.")
    text_lines: list[str] = Field(
        default=[], description="Text of the page outside the tables, one string per printed line "
                                "(headings, requisites, footers). Not goods lines.")
    words: list[Word] = Field(
        default=[], description="The same text as words with coordinates; optional diagnostics for PDF/OCR, "
                                "may be empty (Excel and Word have no coordinates).")


class ExtractedDocument(BaseModel):
    """Container `drs.document`: the common JSON form of a document, produced by any file reader.
    All keys are always present; a missing value is null or []."""
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str = Field(default=CONTAINER_SCHEMA, alias="schema", description="Always 'drs.document'.")
    schema_version: str = Field(default=CONTAINER_SCHEMA_VERSION, description="Semantic version of this schema.")
    source: ContainerSource
    pages: list[ExtractedPage] = Field(default=[], description="Pages in order.")

    @model_validator(mode="after")
    def _page_count_matches(self):
        if self.source.page_count != len(self.pages):
            raise ValueError(f"source.page_count={self.source.page_count}, а страниц {len(self.pages)}")
        return self

    @classmethod
    def build(cls, file_class: DocumentClass, pages: list[ExtractedPage],
              extractor: str | None = None) -> "ExtractedDocument":
        return cls(source=ContainerSource(file_class=file_class, page_count=len(pages),
                                          extractor=extractor), pages=pages)

    def to_json_dict(self) -> dict:
        """JSON-вид по стандарту: ключ `schema`, все ключи на месте (null не выбрасываем)."""
        return self.model_dump(mode="json", by_alias=True)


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
    raw_buyer_name: str | None = None
    recognized_identifiers: list[RecognizedIdentifier] = []


# =====================================================================
# Итоговый бизнес-пакет (Этап 5, контракт для 1С)
# =====================================================================

class ParsedLine(BaseModel):
    """Строка, ИЗВЛЕЧЁННАЯ из таблицы, ещё до сопоставления с номенклатурой.
    Отделена от ResultRow намеренно: у ResultRow match_status/confidence
    обязательны, а на этом этапе матчинга ещё не было — подставлять туда
    заглушку NewItem было бы враньём (неопознанное != не искали)."""
    line_number: int
    raw_name: str
    article: str | None = None        # код/артикул, как напечатан в колонке «Код»/«Артикул»
    unit_code: str | None = None
    unit: str | None = None          # единица измерения как напечатана («шт», «кг»)
    vat_rate: str | None = None
    quantity: float | None = None
    price: float | None = None
    amount: float | None = None
    price_includes_vat: bool | None = None   # по заголовку колонки цены; None — в заголовке не сказано


# Публичный контракт `drs.result` (ответ сервиса для 1С): имена ключей и описания в схеме
# ТОЛЬКО на английском, без двусмысленных слов; ВСЕ ключи присутствуют всегда
# (нет значения -> null или []). Схема: schema/result.v1.schema.json.
#   * goods_rows — строки ТОВАРОВ документа (не «строки текста» контейнера);
#   * row_number — номер строки, как напечатан в документе;
#   * row_id — наш идентификатор строки: 1С возвращает его в квитанции как есть.

RESULT_SCHEMA = "drs.result"
RESULT_SCHEMA_VERSION = "1.0"


class ResultMeta(BaseModel):
    """Technical data of the processing."""
    database_id: str = Field(description="Tenant (client database) identifier, taken from the access token.")
    status: TaskStatus = Field(description="Final status of the task.")
    created_at: datetime = Field(description="When the result was produced, ISO 8601 with time zone.")
    client_ref: str | None = Field(
        description="The client's own reference sent with the request, returned as is; null if none was sent.")


class ResultIdentifier(BaseModel):
    """A tax or bank identifier found in the document, as printed."""
    type: str = Field(description="Identifier type, e.g. EDRPOU, IPN, DRFO, NIP, IBAN, MFO.")
    value: str = Field(description="The value as printed.")
    source_text: str = Field(description="The printed text around the value; helps to tell the sides apart.")


class ResultDocument(BaseModel):
    """Header data of the recognized document."""
    kind: DocumentKind = Field(description="Business type of the document.")
    number: str | None = Field(description="Document number as printed; null if not found.")
    date: str | None = Field(description="Document date, YYYY-MM-DD; null if not found.")
    seller_name: str | None = Field(description="Seller name as printed; null if not found.")
    buyer_name: str | None = Field(
        default=None,
        description="Buyer (recipient) name as printed, after the words 'Buyer'/'Recipient'; null if not found. "
                    "Helps the client to find its own organization when the document prints no codes for it.")
    identifiers: list[ResultIdentifier] = Field(description="Identifiers found in the document; [] if none.")
    prices_include_vat: bool | None = Field(
        default=None,
        description="True if the printed unit prices include VAT, false if they exclude it, judging by the price "
                    "column heading ('with VAT' / 'without VAT'); null if the heading does not say.")
    total_without_vat: float | None = Field(
        default=None, description="Printed document total without VAT ('Total without VAT'); null if not printed.")
    vat_amount: float | None = Field(
        default=None, description="Printed VAT amount of the whole document; null if not printed.")
    total_with_vat: float | None = Field(
        default=None, description="Printed document total with VAT ('Total with VAT'); null if not printed.")


class ResultRow(BaseModel):
    """One goods row of the document, with the matching outcome."""
    # row_id выдаём МЫ, 1С возвращает его в квитанции /resolved как есть —
    # так строки не путаются, даже если порядок/нумерация изменились.
    row_id: UUID = Field(default_factory=uuid4, description="Our identifier of the row; send it back in the receipt.")
    row_number: int = Field(description="Row number as printed in the document.")
    raw_name: str | None = Field(
        description="Goods name as printed; null after the retention period, when names are erased.")
    article: str | None = Field(
        default=None, description="Article / item code as printed in the row (column 'Code' or 'Article'); null if absent.")
    unit: str | None = Field(default=None, description="Unit of measure as printed, e.g. 'pcs', 'kg'; null if absent.")
    unit_code: str | None = Field(default=None, description="Code of the unit of measure, if printed; otherwise null.")
    vat_rate: str | None = Field(default=None, description="VAT rate as printed, e.g. '20%'; null if absent.")
    quantity: float | None = Field(default=None, description="Quantity as printed; null if absent.")
    price: float | None = Field(default=None, description="Unit price as printed; null if absent.")
    amount: float | None = Field(default=None, description="Row amount as printed; null if absent.")
    match_status: MatchStatus = Field(description="Outcome of matching with the client's nomenclature.")
    item_guid: UUID | None = Field(default=None, description="Matched nomenclature item; null unless matched.")
    confidence: float = Field(description="Matching confidence 0..1; 0 when nothing was matched.")
    suggested_item_guids: list[UUID] = Field(default=[], description="Candidate items for the operator; [] if none.")


class DocumentResult(BaseModel):
    """Result `drs.result`: the recognized document for 1C. All keys are always present."""
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str = Field(default=RESULT_SCHEMA, alias="schema", description="Always 'drs.result'.")
    schema_version: str = Field(default=RESULT_SCHEMA_VERSION, description="Semantic version of this schema.")
    meta: ResultMeta
    document: ResultDocument
    goods_rows: list[ResultRow] = Field(description="Goods rows in document order.")

    def to_json_dict(self) -> dict:
        return self.model_dump(mode="json", by_alias=True)


def build_result(database_id: str, status: TaskStatus, kind: DocumentKind, header: DocumentHeader,
                 rows: list[ResultRow], created_at: datetime, client_ref: str | None = None,
                 prices_include_vat: bool | None = None, totals=None) -> DocumentResult:
    """Внутренний DocumentHeader/ParsedLine -> публичный контракт."""
    return DocumentResult(
        meta=ResultMeta(database_id=database_id, status=status, created_at=created_at, client_ref=client_ref),
        document=ResultDocument(
            kind=kind, number=header.doc_number, date=header.doc_date, seller_name=header.raw_seller_name,
            buyer_name=header.raw_buyer_name,
            prices_include_vat=prices_include_vat,
            total_without_vat=getattr(totals, "without_vat", None),
            vat_amount=getattr(totals, "vat", None),
            total_with_vat=getattr(totals, "with_vat", None),
            identifiers=[ResultIdentifier(type=i.type, value=i.value, source_text=i.context)
                         for i in header.recognized_identifiers]),
        goods_rows=rows,
    )


# =====================================================================
# API-контракты
# =====================================================================

class TaskAcceptedResponse(BaseModel):
    task_id: UUID
    status: TaskStatus


class TaskStatusResponse(BaseModel):
    """Опрос задачи. Все ключи есть всегда: result — drs.result, когда обработка завершена
    успешно, иначе null; error_message — текст ошибки или null."""
    task_id: UUID
    status: TaskStatus
    error_message: str | None
    result: dict | None


class RowReceipt(BaseModel):
    """Итог по одной строке: что выбрали в 1С. item_guid пуст, если строку
    так и не связали с номенклатурой."""
    row_id: UUID                     # наш идентификатор из результата
    line_key: str | None = Field(default=None, max_length=200)   # ключ строки в документе 1С (справочно)
    item_guid: UUID | None = None    # строго UUID: склеенное/обрезанное значение -> 422, связка не пишется


class ReceiptResponse(BaseModel):
    applied: int            # сколько строк дали/обновили связку
    skipped: int            # строки без выбора, неизвестный row_id или повтор row_id
    duplicate: bool = False  # та же квитанция уже была применена
    # row_id, которые мы не приняли (чужие/неизвестные или повторные в этой квитанции);
    # ключ есть всегда, [] если таких не было
    rejected_row_ids: list[UUID] = []


class DocumentReceiptRequest(BaseModel):
    """Квитанция /resolved по всей задаче. 1С присылает её, когда бухгалтер
    обработал документ (может быть через дни, пачками). ИДЕМПОТЕНТНА:
    повторная отправка той же квитанции ничего не ломает. database_id и
    task_id берутся из токена и пути, не из тела."""
    document_key: str = Field(min_length=1, max_length=200)   # ключ документа в 1С (ссылка/GUID)
    # Ответственность: кто создал документ и кто его (пере)провёл. Как в самой 1С —
    # пишется не только автор, но и редактор. Имя/идентификатор пользователя 1С.
    author: str | None = Field(default=None, max_length=200)
    editor: str | None = Field(default=None, max_length=200)
    rows: list[RowReceipt]


# Публичные запросы клиента (1С -> сервис). Входные модели намеренно снисходительны к
# необязательным полям (можно не присылать), но строги к форме: неверный `schema` -> 422.
# database_id в теле НЕТ ни в одном запросе — он берётся только из токена (app/auth.py).
# Схемы: schema/request.v1.schema.json, schema/nomenclature.v1.schema.json.

REQUEST_SCHEMA = "drs.request"
NOMENCLATURE_SCHEMA = "drs.nomenclature"
REQUEST_SCHEMA_VERSION = "1.0"
_VERSION_PATTERN = r"^1\.\d+$"          # принимаем любую 1.x: дополнения без поломки клиента
MAX_BULK_ITEMS = 5000                    # позиций в одной партии bulk-import


class RequestFile(BaseModel):
    name: str | None = Field(default=None, max_length=300,
                             description="Original file name; informational, may be null.")
    data_base64: str = Field(min_length=4, description="The file content, Base64. Line breaks are allowed.")


class DocumentRequest(BaseModel):
    """Request `drs.request`: send one document for recognition (POST /documents, JSON)."""
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str = Field(alias="schema", pattern=r"^drs\.request$", description="Always 'drs.request'.")
    schema_version: str = Field(pattern=_VERSION_PATTERN, description="Semantic version of this schema, 1.x.")
    file: RequestFile
    client_ref: str | None = Field(
        default=None, max_length=200,
        description="Your own reference (for example, the GUID of your document). Returned as is in the result meta.")


class NomenclatureItem(BaseModel):
    """One item of the client's nomenclature."""
    item_guid: UUID = Field(description="Item identifier in the client's database.")
    name: str = Field(min_length=1, max_length=2000, description="Item name.")
    print_name: str | None = Field(default=None, max_length=2000, description="Printed (full) name, if different.")
    article: str | None = Field(default=None, max_length=200, description="Vendor code (article), if any.")
    barcodes: list[str] = Field(default=[], max_length=50, description="All barcodes of the item; [] if none.")
    unit: str | None = Field(default=None, max_length=50, description="Base unit of measure, e.g. 'pcs'.")

    @model_validator(mode="after")
    def _clean(self) -> "NomenclatureItem":
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("name must not be blank")
        seen: list[str] = []
        for b in self.barcodes:
            b = b.strip()
            if b and b not in seen:
                seen.append(b)
        self.barcodes = seen
        for attr in ("print_name", "article", "unit"):
            value = getattr(self, attr)
            if value is not None:
                setattr(self, attr, value.strip() or None)
        return self


class NomenclatureBulkImportRequest(BaseModel):
    """Request `drs.nomenclature`: a batch of nomenclature items (POST /nomenclature/bulk-import).
    An item with a known item_guid is updated, a new one is added; batches are independent."""
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str = Field(alias="schema", pattern=r"^drs\.nomenclature$", description="Always 'drs.nomenclature'.")
    schema_version: str = Field(pattern=_VERSION_PATTERN, description="Semantic version of this schema, 1.x.")
    items: list[NomenclatureItem] = Field(max_length=MAX_BULK_ITEMS)


class NomenclatureImportResponse(BaseModel):
    """Result of a nomenclature import. All keys are always present."""
    items_accepted: int
    items_created: int
    items_updated: int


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
    document_key = Column(String(100), nullable=True)  # ключ документа в 1С, из квитанции
    client_ref = Column(String(200), nullable=True)    # собственная метка клиента из запроса, возвращается в meta
    receipt_hash = Column(String(64), nullable=True)   # хэш последней применённой квитанции (повтор -> no-op)
    file_hash = Column(String(64), nullable=False)  # SHA-256 сырых байт файла —
    # защита от повторной отправки того же файла нетерпеливым пользователем
    # ДО получения результата (не идемпотентность всего процесса, а узкая
    # защита от дублирующего клика). Дедуп ищет только среди ACCEPTED/
    # PROCESSING — если предыдущая попытка завершилась ERROR, повторная
    # отправка должна дать НОВУЮ попытку, а не вернуть тот же дохлый task_id.
    status = Column(String(30), nullable=False, default="ACCEPTED")
    error_message = Column(Text, nullable=True)
    result_json = Column(JSON, nullable=True)
    # Сырой файл хранится только до конца обработки (асинхронность: сервис
    # может перезапуститься между приёмом и разбором), потом стирается.
    file_bytes = Column(LargeBinary, nullable=True)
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
    article = Column(Text, nullable=True)
    unit = Column(Text, nullable=True)
    name_norm = Column(Text, nullable=True)   # normalize_name(item_name): точное совпадение и pg_trgm
    text_vector = Column(Vector(768), nullable=True)   # пока эмбеддинги не считаются — NULL
    updated_at = Column(TIMESTAMP(timezone=True))


class TenantSettingsORM(Base):
    __tablename__ = "tenant_settings"
    database_id = Column(String(50), primary_key=True)
    exact_match_threshold = Column(Float, default=0.85)
    suspicious_threshold = Column(Float, default=0.60)
    max_suggestions = Column(Integer, default=3)
    ambiguous_group_as_decimal = Column(Boolean, default=False)
    embedding_model = Column(String(100), default="multilingual-e5-base")
    # Сколько дней хранить raw_name строк в результате, считая от последнего изменения
    # задачи (приём или последняя квитанция): бухгалтер может смотреть документ долго,
    # а исправляющая квитанция должна ещё сработать. Потом названия стираются.
    raw_name_retention_days = Column(Integer, default=30)
    updated_at = Column(TIMESTAMP(timezone=True))


class ApiKeyORM(Base):
    """Bearer-токен -> database_id. token_hash хранится хэшированным."""
    __tablename__ = "api_keys"
    token_hash = Column(String(64), primary_key=True)
    database_id = Column(String(50), nullable=False, index=True)
    label = Column(String(200), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True))
    revoked_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ConfirmedLinkORM(Base):
    """Память подтверждений: нормализованное название строки -> позиция
    номенклатуры, которую выбрал человек в 1С. Строго в разрезе database_id.
    Заполняется из квитанции /resolved; в каскаде матчинга проверяется
    ПЕРВЫМ (до штрихкода/pg_trgm/вектора). confirm_count защищает от
    случайной ошибки: связку можно отозвать, если счётчик мал и есть
    противоречащая. TODO (matching): логика наполнения и отзыва."""
    __tablename__ = "confirmed_links"
    database_id = Column(String(50), primary_key=True)
    name_norm = Column(Text, primary_key=True)
    item_guid = Column(PG_UUID, primary_key=True)
    confirm_count = Column(Integer, nullable=False, default=1)
    last_confirmed_at = Column(TIMESTAMP(timezone=True))
    last_confirmed_by = Column(String(200), nullable=True)   # редактор (иначе автор) последнего подтверждения


class ConfirmationLogORM(Base):
    """Журнал подтверждений, ТОЛЬКО ДОПИСЫВАЕТСЯ (не обновляется и не удаляется).
    confirmed_links хранит текущее состояние ("последняя связка побеждает"), а
    здесь остаётся вся история: кто, когда и какую позицию выбрал для названия.
    Ответственность лежит на человеке, проводившем документ в 1С."""
    __tablename__ = "confirmation_log"
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    database_id = Column(String(50), nullable=False, index=True)
    task_id = Column(PG_UUID, nullable=False)
    document_key = Column(String(100), nullable=True)
    row_id = Column(PG_UUID, nullable=False)
    name_norm = Column(Text, nullable=False)
    item_guid = Column(PG_UUID, nullable=False)
    author = Column(String(200), nullable=True)
    editor = Column(String(200), nullable=True)
    confirmed_at = Column(TIMESTAMP(timezone=True))
