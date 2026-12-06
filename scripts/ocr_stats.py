"""Статистика распознавания снимков: python -m scripts.ocr_stats ПАПКА [--ref эталон.csv] [--out отчёт.csv]

Без эталона считает внутренние показатели, по которым видно качество чтения:
доля строк, где «количество × цена = сумма» сходится, строки без числа, время.
С эталоном (CSV: file;line;quantity;price;amount — то, что оператор подтвердил в 1С)
дополнительно считает долю строк с верными количеством, ценой и суммой.
Снимки не копируются и не отправляются никуда: чтение локальное.
"""
import argparse, csv, glob, os, sys, time
import cv2

from app.controllers.ocr_image import OcrImageController, is_image
from app.pipeline import parse_extracted

EXT = ("*.jpg", "*.jpeg", "*.png", "*.tif", "*.tiff", "*.bmp", "*.webp")


def arithmetic_ok(line) -> bool | None:
    if None in (line.quantity, line.price, line.amount):
        return None
    return abs(line.quantity * line.price - line.amount) <= max(0.02, 0.005 * abs(line.amount))


def load_ref(path):
    ref = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            ref.setdefault(r["file"], {})[int(r["line"])] = tuple(
                float(r[k].replace(",", ".")) if r[k] else None for k in ("quantity", "price", "amount"))
    return ref


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder"); ap.add_argument("--ref"); ap.add_argument("--out")
    a = ap.parse_args()
    ref = load_ref(a.ref) if a.ref else {}
    files = sorted({p for e in EXT for p in glob.glob(os.path.join(a.folder, e))})
    ocr, rows, tot = OcrImageController(), [], dict(files=0, lines=0, arith=0, arith_bad=0, no_num=0, empty=0, q=0, p=0, s=0, ref=0)
    for path in files:
        data = open(path, "rb").read()
        if not is_image(data):
            continue
        t = time.time()
        try:
            res = parse_extracted(ocr.extract(data))
        except Exception as e:                      # снимок не читается — тоже статистика
            print(f"{os.path.basename(path)}: ОШИБКА {e}"); tot["empty"] += 1; continue
        dt = time.time() - t
        name = os.path.basename(path); tot["files"] += 1
        if not res.lines:
            tot["empty"] += 1
        r = ref.get(name, {})
        for ln in res.lines:
            tot["lines"] += 1
            ok = arithmetic_ok(ln)
            tot["no_num"] += ok is None; tot["arith"] += ok is True; tot["arith_bad"] += ok is False
            if ln.line_number in r:
                q, p, s = r[ln.line_number]; tot["ref"] += 1
                tot["q"] += ln.quantity == q; tot["p"] += ln.price == p; tot["s"] += ln.amount == s
            rows.append([name, ln.line_number, ln.raw_name, ln.quantity, ln.price, ln.amount, ok, f"{dt:.1f}"])
        print(f"{name}: строк {len(res.lines)}, {dt:.0f} с")
    L = max(tot["lines"], 1)
    print(f"\nСнимков: {tot['files']} (без строк: {tot['empty']}); строк: {tot['lines']}")
    print(f"Арифметика сходится: {tot['arith']} ({tot['arith']/L:.0%}); не сходится: {tot['arith_bad']}; без числа: {tot['no_num']}")
    if tot["ref"]:
        R = tot["ref"]
        print(f"По эталону ({R} строк): кол-во {tot['q']/R:.0%}, цена {tot['p']/R:.0%}, сумма {tot['s']/R:.0%}")
    if a.out:
        with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";"); w.writerow(["file", "line", "name", "qty", "price", "amount", "arith_ok", "sec"]); w.writerows(rows)


if __name__ == "__main__":
    sys.exit(main())
