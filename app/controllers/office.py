"""Контроллер офисных файлов: docx и xlsx -> ExtractedDocument.

docx и xlsx — это zip-архивы с XML внутри. Читаем XML напрямую (zipfile + xml.etree),
без openpyxl/python-docx: формулы не нужны (в xlsx рядом с формулой лежит её
посчитанное значение), а таблицы Word размечает сам (<w:tbl>).

На выходе тот же контейнер drs.document, что и у PDF: таблицы — строками ячеек
(tables), всё остальное (шапка, реквизиты, подвал) — строками текста (text_lines);
координат у Excel/Word нет, поэтому words пустой. Дальше пайплайн слеп к формату.

Безопасность: XML читается через defusedxml (без внешних сущностей и DTD), размер
распакованного ограничен (защита от zip-бомбы), файлы с макросами отклоняются.

Как отличаем таблицу от «текста в клетках». Печатные формы 1С, сохранённые в Excel
или Word, рисуются на мелкой сетке с объединёнными ячейками (как «мелкая сетка» у PDF,
см. geometry._collapse_fine_grid): шапка документа — одна широкая ячейка на строку,
товарные строки — много ячеек одинаковой раскладки. Поэтому:
  1. Логические колонки берём из самой частой раскладки строк, где 3+ ячеек
     (строки товаров повторяются — их раскладка и есть колонки таблицы).
  2. Строка — табличная, если её ячейки покрывают >= ROW_DENSITY_THRESHOLD колонок
     (тот же порог плотности, что и у PDF).
  3. Подряд идущие табличные строки — одна таблица; все таблицы идут в tables в порядке
     документа (какая из них товарная, решает разбор по шапке).
  4. Текст всех нетабличных строк и абзацев — text_lines (одна строка документа = одна
     строка текста), в порядке чтения.
Старые двоичные .doc сюда не попадают: это не zip (см. ControllerManager). Двоичный .xls (Excel 97-2003)
читаем через xlrd: он только читает, формул и макросов не исполняет; файл с макросами не принимается."""
from __future__ import annotations

import io
import posixpath
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from xml.etree import ElementTree as ET   # только типы; парсим через defusedxml

from defusedxml import ElementTree as SafeET
import xlrd

from app.geometry import ROW_DENSITY_THRESHOLD
from app.models import DocumentClass, ExtractedDocument, ExtractedPage, ExtractedTable

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

EXTRACTOR = "office-xml"
MIN_TABLE_CELLS = 3        # строка с 1-2 ячейками — текст («Постачальник: ...»), не таблица
MIN_TABLE_ROWS = 2         # таблица — хотя бы шапка и одна строка данных
MAX_HEADER_GAP = 3         # строк между одиночной строкой шапки и телом таблицы (шапка в две строки)

# Пределы распаковки (защита от zip-бомбы и «толстых» файлов).
MAX_PART_BYTES = 50 * 1024 * 1024        # одна часть (лист, sharedStrings)
MAX_UNPACKED_BYTES = 200 * 1024 * 1024   # все части вместе
MAX_ENTRIES = 5000


class UnsafeOfficeFile(ValueError):
    """Файл не принят по соображениям безопасности (макросы, слишком большой после распаковки)."""


def is_docx(file_bytes: bytes) -> bool:
    return _has_part(file_bytes, "word/document.xml")


def is_xlsx(file_bytes: bytes) -> bool:
    return _has_part(file_bytes, "xl/workbook.xml")


def _has_part(file_bytes: bytes, name: str) -> bool:
    if not file_bytes.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            return name in zf.namelist()
    except zipfile.BadZipFile:
        return False


def has_macros(file_bytes: bytes) -> bool:
    """В пакете есть VBA-проект (.docm/.xlsm или макросы внутри обычного расширения)."""
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            return any(n.lower().endswith("vbaproject.bin") for n in zf.namelist())
    except zipfile.BadZipFile:
        return False


def _open(file_bytes: bytes) -> zipfile.ZipFile:
    """Открыть пакет с проверками безопасности: макросы, число частей, заявленный размер."""
    zf = zipfile.ZipFile(io.BytesIO(file_bytes))
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES:
        raise UnsafeOfficeFile("Office file is too large after unpacking")
    if any(i.filename.lower().endswith("vbaproject.bin") for i in infos):
        raise UnsafeOfficeFile("Macro-enabled office files are not supported")
    return zf


def _xml(zf: zipfile.ZipFile, name: str) -> ET.Element:
    """Часть пакета -> XML-элемент. Читаем не больше MAX_PART_BYTES (заявленный в архиве
    размер может врать), парсим defusedxml: внешние сущности и DTD запрещены."""
    with zf.open(name) as part:
        data = part.read(MAX_PART_BYTES + 1)
    if len(data) > MAX_PART_BYTES:
        raise UnsafeOfficeFile("Office file part is too large")
    return SafeET.fromstring(data, forbid_dtd=True)


# =====================================================================
# Общая часть: сетка ячеек -> таблицы + слова
# =====================================================================

@dataclass
class Cell:
    col: int              # первая колонка сетки, которую занимает ячейка
    span: int             # сколько колонок сетки занимает (объединение по горизонтали)
    text: str | None      # None — пустая ячейка или продолжение объединения по вертикали


Row = list[Cell]          # только «якоря»: ячейки, у которых есть своя рамка или текст


class _Page:
    """Собирает одну страницу (лист Excel или весь Word) в порядке чтения."""

    def __init__(self, page_number: int):
        self.page_number = page_number
        self.tables: list[list[list[str | None]]] = []
        self.text_lines: list[str] = []

    def add_text_line(self, text: str | None) -> None:
        line = " ".join((text or "").split())
        if line:
            self.text_lines.append(line)

    def add_grid(self, rows: list[Row]) -> None:
        """Сетка (таблица Word или лист Excel) -> таблицы и строки текста по порядку.

        Шапка в две строки («Сума, / грн», «№ / п/п») на листе Excel: первая строка шапки плотная, вторая
        (с одним-двумя словами) уже нет. Поэтому одиночную плотную строку не отправляем сразу в текст, а ждём
        до MAX_HEADER_GAP следующих строк: если дальше идёт плотный блок, эти строки входят в таблицу как
        продолжение шапки (на разбор строк товаров они не влияют: чисел в них нет)."""
        columns = _logical_columns(rows)
        run: list[list[str | None]] = []
        held: list[tuple[Row, list[str | None]]] = []      # строки между одиночной шапкой и возможной таблицей

        def emit_text(cells_list):
            for cells in cells_list:
                self.add_text_line(" ".join(c for c in cells if c))

        def flush():
            if len(run) >= MIN_TABLE_ROWS:
                self.tables.append(list(run))
            else:                          # одиночная «плотная» строка — это текст
                emit_text(run)
            run.clear()
            for row, _mapped in held:
                self.add_text_line(" ".join(c.text.replace("\n", " ") for c in row if c.text))
            held.clear()

        for row in rows:
            mapped = _map_row(row, columns) if columns else None
            if mapped is not None and _is_dense(row, columns):
                if held and len(run) == 1:
                    run.extend(m for _r, m in held)
                    held.clear()
                run.append(mapped)
                continue
            if mapped is not None and len(run) == 1 and len(held) < MAX_HEADER_GAP:
                held.append((row, mapped))
                continue
            flush()
            self.add_text_line(" ".join(c.text.replace("\n", " ") for c in row if c.text))
        flush()

    def build(self) -> ExtractedPage:
        return ExtractedPage(
            page_number=self.page_number,
            tables=[ExtractedTable(rows=rows) for rows in self.tables],
            text_lines=self.text_lines,
        )


def _logical_columns(rows: list[Row]) -> list[tuple[int, int]]:
    """Колонки таблицы = раскладка самой частой «многоячеечной» строки (строки товаров
    повторяются; на мелкой сетке 1С именно их объединения и задают настоящие колонки,
    а осколки шапки лежат внутри них). Плюс отдельной колонкой — каждое начало ячейки,
    которое в эту раскладку не попало: в простой таблице без объединений пустая ячейка
    просто отсутствует в XML, и самая частая строка может быть без «Артикула» — его
    колонку берём из шапки и других строк."""
    wide = [r for r in rows if len(r) >= MIN_TABLE_CELLS]
    if not wide:
        return []
    signatures = Counter(tuple((c.col, c.span) for c in r) for r in wide)
    pattern, repeats = signatures.most_common(1)[0]
    columns = [(col, col + span - 1) for col, span in pattern] if repeats >= 2 else []
    for start in sorted({c.col for r in wide for c in r}):
        if not any(lo <= start <= hi for lo, hi in columns):
            columns.append((start, start))
    return sorted(columns)


def _column_of(cell: Cell, columns: list[tuple[int, int]]) -> int:
    """Ячейку относим к колонке, в которой она НАЧИНАЕТСЯ (заголовок «Кількість» над
    количеством и единицей встаёт над количеством); вне всех колонок — к ближайшей."""
    for k, (lo, hi) in enumerate(columns):
        if lo <= cell.col <= hi:
            return k
    return min(range(len(columns)), key=lambda k: abs(columns[k][0] - cell.col))


def _map_row(row: Row, columns: list[tuple[int, int]]) -> list[str | None]:
    out: list[str | None] = [None] * len(columns)
    for cell in row:
        if not cell.text:
            continue
        k = _column_of(cell, columns)
        out[k] = cell.text if out[k] is None else f"{out[k]} {cell.text}"
    return out


def _is_dense(row: Row, columns: list[tuple[int, int]]) -> bool:
    """Доля колонок, которые покрывает строка (ячейка покрывает все колонки, на которые
    растянута). Пустая рамка тоже считается — как у pdfplumber: товарная строка с пустым
    «Артикулом» остаётся строкой таблицы."""
    if len(row) < MIN_TABLE_CELLS:
        return False
    covered = set()
    for cell in row:
        lo, hi = cell.col, cell.col + cell.span - 1
        covered.update(k for k, (a, b) in enumerate(columns) if a <= hi and b >= lo)
    return len(covered) / len(columns) >= ROW_DENSITY_THRESHOLD


# =====================================================================
# Word (.docx)
# =====================================================================

def _docx_text(node: ET.Element) -> str:
    """Текст узла: w:t как есть, табуляция -> пробел, перенос строки -> \\n.
    Абзацы внутри узла разделяются \\n (как многострочная ячейка у PDF)."""
    paragraphs = []
    for p in node.iter(f"{W}p"):
        parts = []
        for el in p.iter():
            if el.tag == f"{W}t" and el.text:
                parts.append(el.text)
            elif el.tag in (f"{W}tab", f"{W}ptab"):
                parts.append(" ")
            elif el.tag in (f"{W}br", f"{W}cr"):
                parts.append("\n")
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _int_attr(el: ET.Element | None, default: int = 1) -> int:
    if el is None:
        return default
    try:
        return int(el.get(f"{W}val", default))
    except ValueError:
        return default


def _docx_table_rows(tbl: ET.Element) -> list[Row]:
    rows: list[Row] = []
    for tr in tbl.findall(f"{W}tr"):
        col = _int_attr(tr.find(f"{W}trPr/{W}gridBefore"), 0)
        row: Row = []
        for tc in _children(tr, f"{W}tc"):
            tc_pr = tc.find(f"{W}tcPr")
            span = _int_attr(tc_pr.find(f"{W}gridSpan") if tc_pr is not None else None, 1)
            vmerge = tc_pr.find(f"{W}vMerge") if tc_pr is not None else None
            continued = vmerge is not None and vmerge.get(f"{W}val", "continue") != "restart"
            text = None if continued else (_docx_text(tc) or None)
            # Как в Excel: пустая ячейка без объединения — не «якорь» (Word-выгрузки 1С рисуют
            # строку из десятков пустых клеток сетки; считать их ячейками — значит принять
            # заголовок документа за таблицу). Пустая ячейка с объединением остаётся рамкой.
            if text is not None or span > 1:
                row.append(Cell(col=col, span=max(span, 1), text=text))
            col += max(span, 1)
        if any(c.text for c in row):     # строка без текста (отступ, пустые рамки) в таблицу не попадает
            rows.append(row)
    return rows


def _children(node: ET.Element, tag: str):
    """Прямые потомки с тегом tag, заглядывая внутрь обёрток (w:sdt, w:customXml)."""
    for child in node:
        if child.tag == tag:
            yield child
        elif child.tag in (f"{W}sdt", f"{W}customXml", f"{W}sdtContent"):
            yield from _children(child, tag)


def _docx_body_items(node: ET.Element):
    for child in node:
        if child.tag in (f"{W}p", f"{W}tbl"):
            yield child
        elif child.tag in (f"{W}sdt", f"{W}sdtContent", f"{W}customXml"):
            yield from _docx_body_items(child)


def extract_docx(file_bytes: bytes) -> ExtractedDocument:
    with _open(file_bytes) as zf:
        root = _xml(zf, "word/document.xml")
    body = root.find(f"{W}body")
    page = _Page(page_number=1)
    for item in _docx_body_items(body if body is not None else root):
        if item.tag == f"{W}tbl":
            page.add_grid(_docx_table_rows(item))
        else:
            for line in _docx_text(item).split("\n"):
                page.add_text_line(line)
    return ExtractedDocument.build(DocumentClass.OFFICE_DOCUMENT, [page.build()], extractor=EXTRACTOR)


# =====================================================================
# Excel (.xlsx)
# =====================================================================

_REF = re.compile(r"^([A-Z]+)(\d+)$")
_DATE_FMT_IDS = set(range(14, 23)) | {45, 46, 47}
_PERCENT_FMT_IDS = {9, 10}


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _parse_ref(ref: str) -> tuple[int, int] | None:
    m = _REF.match(ref.upper())
    if not m:
        return None
    return int(m.group(2)) - 1, _col_index(m.group(1))


def _format_number(v: str) -> str:
    """Число из xlsx -> текст как в печатной форме: десятичная ЗАПЯТАЯ, без разделителя
    тысяч. «6.792» с точкой FloatUtils прочёл бы как 6792 (точка + 3 цифры = тысячи),
    а «6,792» — однозначно 6.792. Хвост двоичной неточности (0.30000000000000004) режем."""
    try:
        x = float(v)
    except ValueError:
        return v
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    s = f"{round(x, 9):.9f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def _format_date(v: str) -> str:
    """Серийный номер даты Excel (1900, с ошибкой високосного 1900 года) -> ДД.ММ.ГГГГ."""
    from datetime import date, timedelta
    try:
        serial = int(float(v))
    except ValueError:
        return v
    return (date(1899, 12, 30) + timedelta(days=serial)).strftime("%d.%m.%Y")


def _format_percent(v: str) -> str:
    try:
        return f"{_format_number(str(float(v) * 100))}%"
    except ValueError:
        return v


def _is_date_format(code: str) -> bool:
    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code).lower()   # без литералов, цветов и экранирования
    return bool(re.search(r"[dy]", code) or re.search(r"(?<![hs:])m(?![s:])", code) and "0" not in code)


def _xlsx_styles(zf: zipfile.ZipFile) -> list[str]:
    """Для каждого стиля ячейки (атрибут s) — 'date', 'percent' или ''."""
    if "xl/styles.xml" not in zf.namelist():
        return []
    root = _xml(zf, "xl/styles.xml")
    custom = {}
    for nf in root.iter(f"{S}numFmt"):
        try:
            custom[int(nf.get("numFmtId"))] = nf.get("formatCode", "")
        except (TypeError, ValueError):
            pass
    kinds = []
    xfs = root.find(f"{S}cellXfs")
    for xf in (xfs if xfs is not None else []):
        try:
            fid = int(xf.get("numFmtId", "0"))
        except ValueError:
            fid = 0
        code = custom.get(fid, "")
        if fid in _DATE_FMT_IDS or (code and _is_date_format(code)):
            kinds.append("date")
        elif fid in _PERCENT_FMT_IDS or "%" in code:
            kinds.append("percent")
        else:
            kinds.append("")
    return kinds


def _xlsx_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = _xml(zf, "xl/sharedStrings.xml")
    return ["".join(t.text or "" for t in si.iter(f"{S}t")) for si in root.findall(f"{S}si")]


def _xlsx_sheet_paths(zf: zipfile.ZipFile) -> list[str]:
    """Видимые листы в порядке книги."""
    wb = _xml(zf, "xl/workbook.xml")
    rels = {}
    if "xl/_rels/workbook.xml.rels" in zf.namelist():
        for rel in _xml(zf, "xl/_rels/workbook.xml.rels").iter(f"{PKG_REL}Relationship"):
            target = rel.get("Target", "")
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            rels[rel.get("Id")] = path
    paths = []
    for sheet in wb.iter(f"{S}sheet"):
        if sheet.get("state") in ("hidden", "veryHidden"):
            continue
        path = rels.get(sheet.get(f"{R}id"))
        if path and path in zf.namelist():
            paths.append(path)
    return paths


def _xlsx_cell_text(c: ET.Element, shared: list[str], styles: list[str]) -> str | None:
    t = c.get("t", "n")
    if t == "inlineStr":
        text = "".join(x.text or "" for x in c.iter(f"{S}t"))
    else:
        v = c.find(f"{S}v")
        if v is None or v.text is None:
            return None
        raw = v.text
        if t == "s":
            try:
                text = shared[int(raw)]
            except (ValueError, IndexError):
                return None
        elif t in ("str", "e"):
            text = raw if t == "str" else ""
        elif t == "b":
            text = "TRUE" if raw == "1" else "FALSE"
        else:
            try:
                kind = styles[int(c.get("s", "0"))]
            except (ValueError, IndexError):
                kind = ""
            text = {"date": _format_date, "percent": _format_percent}.get(kind, _format_number)(raw)
    text = text.strip()
    return text or None


def _xlsx_sheet_rows(sheet: ET.Element, shared: list[str], styles: list[str]) -> list[Row]:
    """Лист -> строки якорей. Якорь — левая верхняя ячейка объединения (даже пустая:
    раскладку строки задаёт рамка) или любая непустая ячейка. Ячейки, накрытые
    объединением, пропускаются. Пустые строки листа не выводятся."""
    merges: dict[tuple[int, int], tuple[int, int]] = {}    # якорь -> (строк, колонок)
    covered: set[tuple[int, int]] = set()
    for mc in sheet.iter(f"{S}mergeCell"):
        a, _, b = (mc.get("ref") or "").partition(":")
        p, q = _parse_ref(a), _parse_ref(b or a)
        if not p or not q:
            continue
        (r0, c0), (r1, c1) = p, q
        merges[(r0, c0)] = (r1 - r0 + 1, c1 - c0 + 1)
        covered.update((r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1) if (r, c) != (r0, c0))

    values: dict[int, dict[int, str | None]] = {}
    data = sheet.find(f"{S}sheetData")
    next_row = 0
    for row_el in (data if data is not None else []):
        r_attr = row_el.get("r")
        r = int(r_attr) - 1 if r_attr and r_attr.isdigit() else next_row
        next_row = r + 1
        next_col = 0
        for c in row_el.findall(f"{S}c"):
            pos = _parse_ref(c.get("r", "")) or (r, next_col)
            next_col = pos[1] + 1
            values.setdefault(pos[0], {})[pos[1]] = _xlsx_cell_text(c, shared, styles)

    for (r, c) in merges:
        values.setdefault(r, {}).setdefault(c, None)

    rows: list[Row] = []
    for r in sorted(values):
        row: Row = []
        for c in sorted(values[r]):
            if (r, c) in covered:
                continue
            text = values[r][c]
            if text is None and (r, c) not in merges:
                continue
            span = merges.get((r, c), (1, 1))[1]
            row.append(Cell(col=c, span=span, text=text))
        if row:
            rows.append(row)
    return rows


def extract_xlsx(file_bytes: bytes) -> ExtractedDocument:
    pages = []
    with _open(file_bytes) as zf:
        shared = _xlsx_shared_strings(zf)
        styles = _xlsx_styles(zf)
        for number, path in enumerate(_xlsx_sheet_paths(zf), start=1):      # листы с 1
            page = _Page(page_number=number)
            page.add_grid(_xlsx_sheet_rows(_xml(zf, path), shared, styles))
            pages.append(page.build())
    return ExtractedDocument.build(DocumentClass.OFFICE_DOCUMENT, pages, extractor=EXTRACTOR)


# =====================================================================
# Двоичный .xls (Excel 97-2003, контейнер OLE2): xlrd
# =====================================================================

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MAX_XLS_BYTES = 50 * 1024 * 1024


def is_xls(file_bytes: bytes) -> bool:
    """OLE2-контейнер с книгой Excel (а не старый .doc/.ppt)."""
    if not file_bytes.startswith(OLE_MAGIC) or len(file_bytes) > MAX_XLS_BYTES:
        return False
    try:
        xlrd.open_workbook(file_contents=file_bytes, on_demand=True).release_resources()
        return True
    except Exception:
        return False


def has_xls_macros(file_bytes: bytes) -> bool:
    """В OLE-файле с макросами есть хранилище VBA (имена записей хранятся в UTF-16LE)."""
    return "_VBA_PROJECT".encode("utf-16-le") in file_bytes or "Macros".encode("utf-16-le") in file_bytes


def _xls_cell_text(book, sheet, r: int, c: int) -> str | None:
    cell = sheet.cell(r, c)
    t = cell.ctype
    if t in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return None
    if t == xlrd.XL_CELL_TEXT:
        return cell.value.strip() or None
    if t == xlrd.XL_CELL_NUMBER:
        fmt = ""
        try:
            fmt = book.format_map[book.xf_list[cell.xf_index].format_key].format_str
        except Exception:
            pass
        return _format_percent(str(cell.value)) if "%" in fmt else _format_number(str(cell.value))
    if t == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate.xldate_as_datetime(cell.value, book.datemode).strftime("%d.%m.%Y")
        except Exception:
            return str(cell.value)
    if t == xlrd.XL_CELL_BOOLEAN:
        return "1" if cell.value else "0"
    return None                                  # ошибки формул (#DIV/0!) - как пустая ячейка


def _xls_sheet_rows(book, sheet) -> list[Row]:
    """Лист -> строки якорей (так же, как для xlsx): левая верхняя ячейка объединения и непустые ячейки."""
    merges: dict[tuple[int, int], int] = {}          # якорь -> число колонок
    covered: set[tuple[int, int]] = set()
    for rlo, rhi, clo, chi in sheet.merged_cells:
        merges[(rlo, clo)] = chi - clo
        covered.update((r, c) for r in range(rlo, rhi) for c in range(clo, chi) if (r, c) != (rlo, clo))
    rows: list[Row] = []
    for r in range(sheet.nrows):
        row: Row = []
        for c in range(sheet.ncols):
            if (r, c) in covered:
                continue
            text = _xls_cell_text(book, sheet, r, c)
            if text is None and (r, c) not in merges:
                continue
            row.append(Cell(col=c, span=merges.get((r, c), 1), text=text))
        if row:
            rows.append(row)
    return rows


def extract_xls(file_bytes: bytes) -> ExtractedDocument:
    book = xlrd.open_workbook(file_contents=file_bytes, formatting_info=True)
    pages = []
    for number, sheet in enumerate(book.sheets(), start=1):
        if sheet.sheet_visible not in (0, 1) and sheet.nrows == 0:
            continue
        page = _Page(page_number=number)
        page.add_grid(_xls_sheet_rows(book, sheet))
        pages.append(page.build())
    return ExtractedDocument.build(DocumentClass.OFFICE_DOCUMENT, pages, extractor=EXTRACTOR)


class OfficeController:
    def extract(self, file_bytes: bytes) -> ExtractedDocument:
        """Файл -> контейнер. Синхронный: вызывать через asyncio.to_thread."""
        if is_docx(file_bytes):
            return extract_docx(file_bytes)
        if is_xlsx(file_bytes):
            return extract_xlsx(file_bytes)
        if is_xls(file_bytes):
            return extract_xls(file_bytes)
        raise ValueError("Not a docx/xlsx/xls file")
