"""Прогон ЛЮБЫХ реальных PDF из локальной папки tests/fixtures/sample_documents/
(и её подпапки pack/; папка в .gitignore: в репозитории реальных документов нет).
Нет папки или файлов — тест пропускается. Проверяем только то, что сервис гарантирует: в документе найдены строки.

Арифметику (количество * цена = сумма, итог документа) НЕ проверяем жёстко: расхождения бывают
законными — печатная форма не всегда повторяет учёт в системе (требования ДСТУ к размерности),
НДС применяют в общей сумме или построчно, некоторые системы «размазывают» ошибки округления
по позициям. Числа отдаём как напечатаны; сверка — дело 1С и человека. Расхождение
выводится предупреждением, чтобы было видно при разборе новой пачки, но тест не роняет."""
import warnings
from pathlib import Path

import pytest

from app.controllers.pdf_digital import PdfDigitalController
from app.models import DocumentKind
from app.pipeline import parse_extracted

ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "sample_documents"
FILES = sorted(p for p in ROOT.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf") if ROOT.exists() else []


@pytest.mark.skipif(not FILES, reason="нет локальных PDF в tests/fixtures/sample_documents")
@pytest.mark.parametrize("path", FILES, ids=[str(p.relative_to(ROOT)) for p in FILES])
def test_local_document_invariants(path):
    parsed = parse_extracted(PdfDigitalController().extract(path.read_bytes()))
    assert parsed.lines, "строки товарной таблицы не найдены"
    if parsed.kind == DocumentKind.TTN:       # в ТТН количество в местах, а цена за штуку: арифметика не применима
        return
    for ln in parsed.lines:
        if ln.quantity is not None and ln.price is not None and ln.amount is not None:
            if abs(ln.quantity * ln.price - ln.amount) > max(0.05, 0.001 * abs(ln.amount)):
                warnings.warn(f"{path.name}, строка {ln.line_number}: {ln.quantity} * {ln.price} != {ln.amount} "
                              f"(возможно, НДС/округление в документе)")
