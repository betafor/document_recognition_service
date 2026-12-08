"""Контроллер сканов и фото: изображение -> контейнер drs.document (как PdfDigitalController).

Шаги: предобработка (app/imaging) -> OCR слов (Tesseract) -> таблицы по сетке линий -> слова вне таблиц
в строки текста. Дальше работает тот же разбор, что и для цифрового PDF: контейнер у них общий.

Таблицы без линий сетки пока не восстанавливаются (на таких снимках товарной таблицы в контейнере не
будет, задача завершится «таблица не найдена», а не неверными числами)."""
from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass

import cv2
import numpy as np

from app.geometry import cluster_words_into_lines
from app.imaging import PreprocessResult, preprocess_page
from app.imaging import number_ocr
from app.imaging.word_table import build_word_table
from app.models import DocumentClass, ExtractedDocument, ExtractedPage, ExtractedTable, Word

OCR_LANGS = os.environ.get("OCR_LANGS", "ukr+rus+eng+pol")
PAGE_SHORT_SIDE_PT = 595.0           # координаты слов приводим к «точкам» A4 (короткая сторона 595 pt)
WORD_TABLES = os.environ.get("OCR_WORD_TABLES", "1") == "1"   # таблица по словам; 0 - только по линиям сетки
MIN_TEXT_WORD_CONF = 0.30            # в строки текста (вне таблиц) берём слова с уверенностью не ниже 30%
MIN_WORD_CONF = 0                    # слова с отрицательной уверенностью Tesseract выкидываем
MIN_TABLE_AREA_RATIO = 0.015
MIN_TABLE_HLINES, MIN_TABLE_VLINES = 3, 2


@dataclass
class GridTable:
    x0: int
    y0: int
    x1: int
    y1: int
    row_lines: list[int]      # y-координаты горизонтальных линий (сверху вниз)
    col_lines: list[int]      # x-координаты вертикальных линий (слева направо)
    seps: list[list[bool]] | None = None   # seps[строка][линия]: в этой строке на этой вертикальной линии есть разделитель;
                                           # нет разделителя = колонки слева и справа объединены в одну ячейку


def is_image(file_bytes: bytes) -> bool:
    head = file_bytes[:12]
    return (head.startswith(b"\xff\xd8\xff") or head.startswith(b"\x89PNG\r\n\x1a\n")
            or head[:4] in (b"II*\x00", b"MM\x00*") or head[:2] == b"BM"
            or (head[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP"))


def decode_image(file_bytes: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(file_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Cannot decode the image")
    return img


def _merge_positions(values: list[int], gap: int) -> list[int]:
    out: list[list[int]] = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return [int(round(sum(g) / len(g))) for g in out]


EDGE_MERGE_GAP = 14      # линия рядом с краем рамки на фото - тот же край (рамка чуть не прямая), а не отдельная колонка


def _merge_edges(positions: list[int]) -> list[int]:
    """Крайняя линия и край рамки, которые отстоят меньше EDGE_MERGE_GAP, сливаем в одну."""
    pos = list(positions)
    if len(pos) > 2 and pos[1] - pos[0] <= EDGE_MERGE_GAP:
        pos[:2] = [int(round((pos[0] + pos[1]) / 2))]
    if len(pos) > 2 and pos[-1] - pos[-2] <= EDGE_MERGE_GAP:
        pos[-2:] = [int(round((pos[-2] + pos[-1]) / 2))]
    return pos


def line_masks(binary: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Горизонтальные и вертикальные линии (255 там, где линия) на чёрно-белой странице."""
    h, w = binary.shape
    ink = cv2.bitwise_not(binary)
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(w // 25, 40), 1)))
    vert = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(h // 60, 30))))
    return horiz, vert


def _drop_shells(tables: list[GridTable]) -> list[GridTable]:
    """На фото линии листа и подчёркивания заголовка склеиваются с настоящей таблицей в одну «большую таблицу»,
    которая забирает слова шапки. Такую оболочку выкидываем: она содержит другую таблицу, а в её строках вне
    этой таблицы вертикальных разделителей нет."""
    def shell(outer: GridTable) -> bool:
        for inner in tables:
            if inner is outer or not (outer.x0 <= inner.x0 and outer.y0 <= inner.y0
                                      and inner.x1 <= outer.x1 and inner.y1 <= outer.y1):
                continue
            if (inner.x1 - inner.x0) * (inner.y1 - inner.y0) >= (outer.x1 - outer.x0) * (outer.y1 - outer.y0):
                continue
            if outer.seps is None:
                continue
            inner_cols = max(len(outer.col_lines) - 2, 1)
            outside = [r for r in range(len(outer.row_lines) - 1)
                       if outer.row_lines[r + 1] <= inner.y0 + 4 or outer.row_lines[r] >= inner.y1 - 4]
            if not any(sum(outer.seps[r][1:-1]) >= 0.5 * inner_cols for r in outside):
                return True
        return False
    return [t for t in tables if not shell(t)]


def find_grid_tables(binary: np.ndarray) -> tuple[list[GridTable], np.ndarray]:
    """Таблицы с линиями сетки и маска всех линий (чтобы стереть её перед OCR)."""
    h, w = binary.shape
    horiz, vert = line_masks(binary)
    # линии почти соприкасаются в углах: склеиваем для поиска границ таблицы
    glued = cv2.dilate(cv2.bitwise_or(horiz, vert), cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)))
    contours, _ = cv2.findContours(glued, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    tables: list[GridTable] = []
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if bw * bh < MIN_TABLE_AREA_RATIO * w * h or bw < 0.06 * w:
            continue
        # настоящая линия таблицы тянется через большую часть её ширины/высоты; короткие обрывки (дуги печати,
        # подчёркивания, рамки штампов) в сетку не берём
        hy = np.flatnonzero((horiz[y:y + bh, x:x + bw] > 0).sum(axis=1) >= 0.5 * bw)
        # вертикали на фото чуть наклонены: за высоту таблицы линия уходит на десятки пикселей и ни в одном столбце
        # не набирает нужной длины. Размазываем маску по горизонтали на величину возможного наклона (~1,5°)
        slant = max(int(0.025 * bh) | 1, 3)
        vsmear = cv2.dilate(vert[y:y + bh, x:x + bw], np.ones((1, slant), np.uint8))
        vx = np.flatnonzero((vsmear > 0).sum(axis=0) >= 0.35 * bh)
        # края рамки тоже границы: у продолжения таблицы на следующей странице верхняя линия первой строки
        # может быть не нарисована, а вертикальные линии уходят выше первой горизонтальной
        rows = _merge_edges(_merge_positions([y + v for v in hy] + [y, y + bh - 1], 6))
        cols = _merge_edges(_merge_positions([x + v for v in vx] + [x, x + bw - 1], 6))
        if len(rows) < MIN_TABLE_HLINES or len(cols) < MIN_TABLE_VLINES:
            continue
        if len(cols) == 2 and bw > 0.3 * w:        # широкая «таблица» из одной колонки: рамка штампа или печати, не таблица
            continue
        seps = [[float((vert[rows[r]:rows[r + 1] + 1, max(c - 2, 0):c + 3] > 0).any(axis=1).mean()) >= 0.5
                 for c in cols] for r in range(len(rows) - 1)]
        tables.append(GridTable(x, y, x + bw, y + bh, rows, cols, seps))
    tables = _drop_shells(tables)
    tables.sort(key=lambda t: t.y0)
    return tables, cv2.dilate(cv2.bitwise_or(horiz, vert), np.ones((3, 3), np.uint8))


def ocr_words(gray: np.ndarray, page_number: int, scale: float) -> list[Word]:
    import pytesseract
    data = pytesseract.image_to_data(gray, lang=OCR_LANGS, config="--psm 6", output_type=pytesseract.Output.DICT)
    words: list[Word] = []
    for text, conf, left, top, width, height in zip(data["text"], data["conf"], data["left"], data["top"],
                                                    data["width"], data["height"]):
        text = (text or "").strip()
        if not text or float(conf) < MIN_WORD_CONF:
            continue
        words.append(Word(text=text, x0=left * scale, top=top * scale, x1=(left + width) * scale,
                          bottom=(top + height) * scale, page_number=page_number,
                          confidence=max(0.0, min(1.0, float(conf) / 100.0))))
    return words


_NUMERIC_CELL = re.compile(r"[\d\s.,]+")
_THOUSANDS_TAIL = re.compile(r"(?:^|\s)(\d{1,3}(?:\s\d{3})*(?:[.,]\d+)?)\s*$")


def clean_cell_text(text: str | None) -> str | None:
    """Мусор OCR в ячейке: строки без единой буквы или цифры («—», «|» от линий и галочек) выкидываем; в числовой
    ячейке лишние цифры слева от группы тысяч («4239 7 242,99» -> «7 242,99») отбрасываем: число не может начинаться
    с группы из четырёх цифр, когда дальше идут тройки."""
    if not text:
        return text
    lines = [ln.strip(" |") for ln in text.split("\n") if any(ch.isalnum() for ch in ln)]
    out = "\n".join(ln for ln in lines if ln) or None
    if out and _NUMERIC_CELL.fullmatch(out) and len(out.split()) >= 2:
        m = _THOUSANDS_TAIL.search(out)
        if m and m.group(1) != out:
            head = out[:m.start(1)].split()
            if head and all(h.isdigit() for h in head):
                out = m.group(1)
    return out


def _cell_text(cell_words: list[Word]) -> str | None:
    if not cell_words:
        return None
    ordered = sorted(cell_words, key=lambda w: (w.top, w.x0))
    lines = cluster_words_into_lines(ordered)
    return clean_cell_text("\n".join(" ".join(w.text for w in line) for line in lines) or None)


REOCR_CONF = 85.0        # ячейка с уверенностью ниже этой (в %) распознаётся ещё раз крупнее
REOCR_SCALE = 2


def _mean_conf(words: list[Word]) -> float:
    return 100.0 * sum(w.confidence for w in words) / len(words) if words else 0.0


def reocr_cell(gray: np.ndarray, x0: int, y0: int, x1: int, y1: int, page_number: int, scale: float) -> list[Word]:
    """Одна ячейка отдельно: вырезка с отступом внутрь (чтобы не захватить линии), увеличение в 2 раза и поля.
    Слова возвращаются в координатах страницы (pt), как у основного прохода."""
    import pytesseract
    pad = 3
    crop = gray[y0 + pad:y1 - pad, x0 + pad:x1 - pad]
    if crop.size == 0 or min(crop.shape) < 6:
        return []
    big = cv2.resize(crop, None, fx=REOCR_SCALE, fy=REOCR_SCALE, interpolation=cv2.INTER_CUBIC)
    big = cv2.copyMakeBorder(big, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255)
    data = pytesseract.image_to_data(big, lang=OCR_LANGS, config="--psm 6", output_type=pytesseract.Output.DICT)
    out: list[Word] = []
    for text, conf, left, top, width, height in zip(data["text"], data["conf"], data["left"], data["top"],
                                                    data["width"], data["height"]):
        text = (text or "").strip()
        if not text or float(conf) < MIN_WORD_CONF:
            continue
        lx, ty = (left - 10) / REOCR_SCALE + x0 + pad, (top - 10) / REOCR_SCALE + y0 + pad
        out.append(Word(text=text, x0=lx * scale, top=ty * scale,
                        x1=(lx + width / REOCR_SCALE) * scale, bottom=(ty + height / REOCR_SCALE) * scale,
                        page_number=page_number, confidence=max(0.0, min(1.0, float(conf) / 100.0))))
    return out


def table_rows(table: GridTable, words: list[Word], scale: float, gray: np.ndarray | None = None,
               page_number: int = 1) -> tuple[list[list[str | None]], list[Word]]:
    """Ячейки по пересечениям линий; слово относится к ячейке по левому краю (как у объединённой
    ячейки заголовка: текст «Кількість» над двумя колонками принадлежит первой из них), по вертикали
    по центру. Ячейки шапки и с низкой уверенностью (если передана картинка gray) перечитываются крупнее.
    Возвращает строки таблицы и слова, не попавшие ни в одну ячейку."""
    ys = [y * scale for y in table.row_lines]
    xs = [x * scale for x in table.col_lines]
    ncols = len(xs) - 1
    # объединённые ячейки: в строке между колонками нет разделителя -> текст принадлежит первой колонке группы
    starts: list[list[int]] = []                 # для каждой строки: первая колонка группы для каждой колонки
    for ri in range(len(ys) - 1):
        row_start, cur = [], 0
        for ci in range(ncols):
            if ci > 0 and (table.seps is None or table.seps[ri][ci]):
                cur = ci
            row_start.append(cur)
        starts.append(row_start)
    grid: list[list[list[Word]]] = [[[] for _ in range(ncols)] for _ in range(len(ys) - 1)]
    outside: list[Word] = []
    for w in words:
        cx, cy = w.x0 + 1.0, (w.top + w.bottom) / 2
        ri = next((i for i in range(len(ys) - 1) if ys[i] <= cy < ys[i + 1]), None)
        ci = next((i for i in range(ncols) if xs[i] <= cx < xs[i + 1]), None)
        if ri is None or ci is None:
            outside.append(w)
        else:
            grid[ri][starts[ri][ci]].append(w)
    if gray is not None:
        first_filled = next((i for i, row in enumerate(grid) if any(row)), 0)
        for ri, row in enumerate(grid):
            for ci, cell in enumerate(row):
                if starts[ri][ci] != ci:
                    continue                                    # хвост объединённой ячейки
                end = ci + 1
                while end < ncols and starts[ri][end] == ci:
                    end += 1
                if not cell and ri != first_filled:
                    continue
                if cell and ri != first_filled and _mean_conf(cell) >= REOCR_CONF:
                    continue
                again = reocr_cell(gray, table.col_lines[ci], table.row_lines[ri], table.col_lines[end],
                                   table.row_lines[ri + 1], page_number, scale)
                if again and (not cell or _mean_conf(again) > _mean_conf(cell) + 3):
                    grid[ri][ci] = again
    rows = [[_cell_text(c) for c in row] for row in grid]
    return [r for r in rows if any(r)], outside


def extract_page(img_gray: np.ndarray, img_binary: np.ndarray, page_number: int) -> ExtractedPage:
    h, w = img_gray.shape
    scale = PAGE_SHORT_SIDE_PT / min(h, w)
    tables, lines_mask = find_grid_tables(img_binary)
    clean = img_gray.copy()
    clean[lines_mask > 0] = 255                      # линии сетки мешают распознаванию букв рядом
    words = ocr_words(clean, page_number, scale)
    if number_ocr.available():
        words = number_ocr.merge_numbers(words, number_ocr.number_words(clean, page_number, scale))

    table_rows_out: list[tuple[int, ExtractedTable]] = []
    leftover: list[Word] = list(words)
    for t in sorted(tables, key=lambda t: (t.x1 - t.x0) * (t.y1 - t.y0)):   # сначала внутренние: они не должны терять слова
        inside = [wd for wd in leftover
                  if t.x0 * scale <= (wd.x0 + wd.x1) / 2 <= t.x1 * scale and t.y0 * scale <= (wd.top + wd.bottom) / 2 <= t.y1 * scale]
        rows, _ = table_rows(t, inside, scale, gray=clean, page_number=page_number)
        if rows:
            table_rows_out.append((t.y0, ExtractedTable(rows=rows)))
        ids = {id(x) for x in inside}
        leftover = [wd for wd in leftover if id(wd) not in ids]

    # Две версии таблицы: по линиям сетки и по словам. На фото линии ненадёжны, а слова точны, но не всегда хватает
    # опоры - берём ту, где больше строк сходится арифметически (количество * цена = сумма).
    word_variant = None
    if WORD_TABLES and tables:
        area = [t for t in tables if (t.x1 - t.x0) * (t.y1 - t.y0) >= 0.04 * h * w]
        if area:
            bbox = (min(t.x0 for t in area) * scale, min(t.y0 for t in area) * scale,
                    max(t.x1 for t in area) * scale, max(t.y1 for t in area) * scale)
            inside_all = [wd for wd in words if bbox[0] <= (wd.x0 + wd.x1) / 2 <= bbox[2] and bbox[1] <= (wd.top + wd.bottom) / 2 <= bbox[3]]
            built = build_word_table(inside_all, bbox)
            if built:
                wrows, used = built
                ids = {id(x) for x in used}
                word_variant = ([wd for wd in words if id(wd) not in ids], [(bbox[1], ExtractedTable(rows=wrows))])

    def page_of(left: list[Word], tbls: list[tuple[float, ExtractedTable]]) -> ExtractedPage:
        # слова вне таблиц с очень низкой уверенностью - стол, тени, края соседних листов: в строках шапки они только мешают
        left = [wd for wd in left if wd.confidence >= MIN_TEXT_WORD_CONF]
        lines = [" ".join(wd.text for wd in ln) for ln in cluster_words_into_lines(left)]
        return ExtractedPage(page_number=page_number, tables=[tb for _, tb in sorted(tbls, key=lambda x: x[0])], text_lines=lines, words=left)

    grid_page = page_of(leftover, table_rows_out)
    if word_variant is None:
        return grid_page
    word_page = page_of(*word_variant)
    return word_page if _consistent_lines(word_page) > _consistent_lines(grid_page) else grid_page


def _consistent_lines(page: ExtractedPage) -> int:
    """Сколько строк страницы читаются целиком и сходятся: количество * цена = сумма."""
    from app.pipeline import parse_extracted
    try:
        doc = ExtractedDocument.build(DocumentClass.SCANNED_IMAGE, [page], extractor="tesseract")
        lines = parse_extracted(doc).lines
    except Exception:                                                     # noqa: BLE001
        return 0
    return sum(1 for ln in lines if None not in (ln.quantity, ln.price, ln.amount) and abs(ln.quantity * ln.price - ln.amount) <= max(0.02, 0.0005 * abs(ln.amount)))


class OcrImageController:
    def extract_image(self, img: np.ndarray, page_number: int = 1) -> tuple[ExtractedPage, PreprocessResult]:
        pre = preprocess_page(img)
        return extract_page(pre.gray, pre.binary, page_number), pre

    def extract_images(self, images: list[np.ndarray]) -> ExtractedDocument:
        """Страницы-изображения (по порядку) -> один контейнер."""
        pages = [self.extract_image(img, number)[0] for number, img in enumerate(images, start=1)]
        return ExtractedDocument.build(DocumentClass.SCANNED_IMAGE, pages, extractor="tesseract")

    def extract(self, file_bytes: bytes) -> ExtractedDocument:
        """Файл-изображение -> контейнер. Синхронный и тяжёлый: вызывать через asyncio.to_thread."""
        return self.extract_images([decode_image(file_bytes)])
