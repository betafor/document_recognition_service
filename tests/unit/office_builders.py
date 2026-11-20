"""Сборка минимальных docx/xlsx прямо из XML — для тестов офисного контроллера.
Без openpyxl/python-docx: проверяем именно разбор XML, который пишут Word/Excel/1С."""
from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _zip(parts: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, xml in parts.items():
            zf.writestr(name, xml)
    return buf.getvalue()


# ---------------------------------------------------------------- docx

def _w_par(text: str) -> str:
    lines = text.split("\n")
    runs = "<w:r><w:br/></w:r>".join(f'<w:r><w:t xml:space="preserve">{escape(x)}</w:t></w:r>' for x in lines)
    return f"<w:p>{runs}</w:p>"


def docx_table(rows: list[list]) -> str:
    """rows: ячейки — строка, None (пустая) или dict(text=..., span=N, vmerge='restart'|'continue')."""
    out = []
    for row in rows:
        cells = []
        for cell in row:
            if not isinstance(cell, dict):
                cell = {"text": cell}
            pr = ""
            if cell.get("span", 1) > 1:
                pr += f'<w:gridSpan w:val="{cell["span"]}"/>'
            if cell.get("vmerge") == "restart":
                pr += '<w:vMerge w:val="restart"/>'
            elif cell.get("vmerge") == "continue":
                pr += "<w:vMerge/>"
            text = cell.get("text")
            cells.append(f"<w:tc><w:tcPr>{pr}</w:tcPr>{_w_par(text) if text else '<w:p/>'}</w:tc>")
        out.append(f"<w:tr>{''.join(cells)}</w:tr>")
    return f"<w:tbl>{''.join(out)}</w:tbl>"


def make_docx(blocks: list[str]) -> bytes:
    """blocks: строка — абзац; результат docx_table(...) (начинается с <w:tbl>) — таблица."""
    body = "".join(b if b.startswith("<w:tbl>") else _w_par(b) for b in blocks)
    document = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{_W_NS}"><w:body>{body}</w:body></w:document>'
    return _zip({
        "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "word/document.xml": document,
    })


# ---------------------------------------------------------------- xlsx

def _col_letters(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        s = chr(65 + rem) + s
    return s


def make_xlsx(sheets: list[dict]) -> bytes:
    """sheets: dict(name=..., rows={номер_строки_с_1: [(колонка_с_0, ширина, значение), ...]},
    hidden=False, styles={(строка, колонка): 'date'|'percent'}). Строки -> sharedStrings,
    числа -> числовые ячейки; ширина > 1 -> объединение по горизонтали."""
    shared: list[str] = []
    sheet_xml, wb_sheets, rels = [], [], []
    style_ids = {"": 0, "date": 1, "percent": 2}
    for n, sheet in enumerate(sheets, start=1):
        rows_xml, merges = [], []
        styles = sheet.get("styles", {})
        for r in sorted(sheet["rows"]):
            cells = []
            for col, width, value in sorted(sheet["rows"][r], key=lambda x: x[0]):
                ref = f"{_col_letters(col)}{r}"
                if width > 1:
                    merges.append(f'<mergeCell ref="{ref}:{_col_letters(col + width - 1)}{r}"/>')
                s = style_ids[styles.get((r, col), "")]
                if value is None:
                    cells.append(f'<c r="{ref}" s="{s}"/>')
                elif isinstance(value, (int, float)):
                    cells.append(f'<c r="{ref}" s="{s}"><v>{value!r}</v></c>')
                else:
                    shared.append(str(value))
                    cells.append(f'<c r="{ref}" t="s" s="{s}"><v>{len(shared) - 1}</v></c>')
            rows_xml.append(f'<row r="{r}">{"".join(cells)}</row>')
        merge_xml = f'<mergeCells count="{len(merges)}">{"".join(merges)}</mergeCells>' if merges else ""
        sheet_xml.append(f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{_S_NS}">'
                         f'<sheetData>{"".join(rows_xml)}</sheetData>{merge_xml}</worksheet>')
        state = ' state="hidden"' if sheet.get("hidden") else ""
        wb_sheets.append(f'<sheet name="{escape(sheet.get("name", f"Sheet{n}"))}" sheetId="{n}"{state} r:id="rId{n}"/>')
        rels.append(f'<Relationship Id="rId{n}" Type="{_R_NS}/worksheet" Target="worksheets/sheet{n}.xml"/>')

    parts = {
        "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "xl/workbook.xml": f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{_S_NS}" xmlns:r="{_R_NS}">'
                           f'<sheets>{"".join(wb_sheets)}</sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships '
                                      'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      f'{"".join(rels)}</Relationships>',
        "xl/sharedStrings.xml": f'<?xml version="1.0" encoding="UTF-8"?><sst xmlns="{_S_NS}">'
                                f'{"".join(f"<si><t>{escape(s)}</t></si>" for s in shared)}</sst>',
        "xl/styles.xml": f'<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="{_S_NS}">'
                         '<numFmts count="1"><numFmt numFmtId="164" formatCode="dd.mm.yyyy"/></numFmts>'
                         '<cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="9"/></cellXfs>'
                         '</styleSheet>',
    }
    for n, xml in enumerate(sheet_xml, start=1):
        parts[f"xl/worksheets/sheet{n}.xml"] = xml
    return _zip(parts)
