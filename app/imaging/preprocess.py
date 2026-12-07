"""Предобработка страницы: найти лист на снимке и выпрямить перспективу, убрать тень,
выровнять наклон и поворот на 90°, бинаризовать, оценить качество.

Слепая: ничего не знает ни о документе, ни о языке. Каждый шаг не обязателен: если
уверенности нет (лист не найден, наклон не определяется), картинка остаётся как была,
а в отчёт попадает пометка. Так плохой снимок не портится «исправлением»."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import cv2
import numpy as np

ANALYSIS_LONG_SIDE = 1200      # поиск листа и наклона идёт на уменьшенной копии
OUTPUT_LONG_SIDE = 2400        # итоговый размер по длинной стороне (достаточно для OCR при печати 10–12 pt)
MIN_PAGE_AREA_RATIO = 0.30     # лист должен занимать не меньше трети кадра
UPSIDE_DOWN_MIN_SCORE = 0.10   # ниже порога подсказки «перевернуть» нет
MAX_SKEW_DEG = 20.0            # больший наклон считаем «не наклоном, а поворотом» и не трогаем


@dataclass
class PreprocessReport:
    page_found: bool = False           # найден четырёхугольник листа и выпрямлена перспектива
    skew_deg: float = 0.0              # применённый поворот (градусы, + против часовой)
    rotated_90: bool = False           # страница была повёрнута на 90° и возвращена
    orientation_score: float | None = None   # >0 текст похоже стоит ровно, <0 похоже вверх ногами; None — не определить
    flip_suggested: bool = False       # подсказка: вероятно вверх ногами. Сами НЕ переворачиваем: на формах с рамками
                                       # эвристика ошибается; решает OCR (пробует обе ориентации по уверенности)
    sharpness: float = 0.0             # дисперсия лапласиана итогового серого (чем больше, тем резче)
    contrast: float = 0.0              # разброс яркости (p95 - p5) до бинаризации, 0..255
    ink_ratio: float = 0.0             # доля «чернил» в бинарной картинке
    low_quality: bool = False          # снимок вероятно не прочитается: размыт, пуст или без контраста
    steps: list[str] = field(default_factory=list)


@dataclass
class PreprocessResult:
    gray: np.ndarray       # выровненная, без теней, серая (для OCR-движков, которые бинаризуют сами)
    binary: np.ndarray     # чёрный текст на белом, 0/255
    report: PreprocessReport

    def flipped(self) -> "PreprocessResult":
        """Та же страница, перевёрнутая на 180°: вторая гипотеза для этапа OCR, если первая дала низкую уверенность."""
        return PreprocessResult(gray=cv2.rotate(self.gray, cv2.ROTATE_180), binary=cv2.rotate(self.binary, cv2.ROTATE_180),
                                report=replace(self.report, flip_suggested=not self.report.flip_suggested,
                                               orientation_score=None if self.report.orientation_score is None
                                               else -self.report.orientation_score,
                                               steps=[*self.report.steps, "flip180"]))


def _to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return img
    if img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def _resize_long_side(img: np.ndarray, long_side: int) -> tuple[np.ndarray, float]:
    h, w = img.shape[:2]
    scale = long_side / max(h, w)
    if abs(scale - 1.0) < 0.02:
        return img, 1.0
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    return cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=interp), scale


def _order_corners(pts: np.ndarray) -> np.ndarray:
    """top-left, top-right, bottom-right, bottom-left."""
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype="float32")


def find_page_quad(gray: np.ndarray) -> np.ndarray | None:
    """Четырёхугольник листа на снимке или None. Лист светлее фона, поэтому порог по Оцу
    на размытой копии, закрытие дыр (текст) и самый большой контур с четырьмя углами."""
    small, scale = _resize_long_side(gray, 800)
    blur = cv2.GaussianBlur(small, (7, 7), 0)
    _, mask = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (25, 25)))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    area_total = small.shape[0] * small.shape[1]
    cnt = max(contours, key=cv2.contourArea)
    if cv2.contourArea(cnt) < MIN_PAGE_AREA_RATIO * area_total:
        return None
    hull = cv2.convexHull(cnt)
    quad = None
    peri = cv2.arcLength(hull, True)
    for eps in (0.01, 0.02, 0.03, 0.05):
        approx = cv2.approxPolyDP(hull, eps * peri, True)
        if len(approx) == 4:
            quad = approx.reshape(4, 2).astype("float32")
            break
    if quad is None:
        return None
    h, w = small.shape[:2]
    ordered = _order_corners(quad / scale)
    return ordered if _quad_is_trustworthy(ordered, gray.shape, cv2.contourArea(hull) / (scale * scale)) else None


def _quad_is_trustworthy(quad: np.ndarray, shape: tuple[int, ...], hull_area: float) -> bool:
    """Отсекает вырожденные и «обрезанные кадром» четырёхугольники: выпрямлять по ним нельзя,
    картинка только испортится. Лучше оставить снимок как есть."""
    h, w = shape[:2]
    sides = [float(np.linalg.norm(quad[i] - quad[(i + 1) % 4])) for i in range(4)]
    if min(sides) < 0.25 * max(h, w):                      # две вершины слиплись или лист слишком мал
        return False
    area = cv2.contourArea(quad.astype("float32"))
    if area < MIN_PAGE_AREA_RATIO * h * w or area < 0.9 * hull_area:
        return False
    if not cv2.isContourConvex(quad.astype("float32").reshape(-1, 1, 2)):
        return False
    margin = 0.01 * max(h, w)                              # угол на краю кадра: лист обрезан, настоящий угол не виден
    if any(x < margin or y < margin or x > w - margin or y > h - margin for x, y in quad):
        return False
    return True


def warp_to_rect(img: np.ndarray, quad: np.ndarray) -> np.ndarray:
    tl, tr, br, bl = quad
    width = int(round(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl))))
    height = int(round(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl))))
    dst = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype="float32")
    matrix = cv2.getPerspectiveTransform(quad, dst)
    return cv2.warpPerspective(img, matrix, (width, height), flags=cv2.INTER_CUBIC,
                               borderMode=cv2.BORDER_REPLICATE)


def flatten_illumination(gray: np.ndarray) -> np.ndarray:
    """Убирает тени и неравномерный свет: делим на оценку фона (закрытие крупным ядром + размытие)."""
    k = max(31, (min(gray.shape[:2]) // 12) | 1)
    background = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    background = cv2.GaussianBlur(background, (k | 1, k | 1), 0)
    flat = cv2.divide(gray, np.maximum(background, 1), scale=255)
    return np.clip(flat, 0, 255).astype(np.uint8)


def _ink_mask(gray: np.ndarray) -> np.ndarray:
    """Тёмное на светлом, 1 там, где «чернила» (для измерения направления строк)."""
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    mask = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    return (mask > 0).astype(np.float32)


def _profile_score(mask: np.ndarray, angle: float) -> float:
    """Чем ровнее строки лежат горизонтально, тем резче «зубцы» профиля по строкам."""
    h, w = mask.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    rotated = cv2.warpAffine(mask, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=0)
    profile = rotated.sum(axis=1)
    return float(np.sum(np.diff(profile) ** 2))


def estimate_skew(gray: np.ndarray, limit: float = MAX_SKEW_DEG) -> tuple[float, bool]:
    """Угол наклона строк (градусы) и признак, что он надёжен: перебор профиля проекций,
    грубо 1° и затем точнее. Ненадёжен, когда лучший угол почти не лучше соседних (мало текста)."""
    small, _ = _resize_long_side(gray, 900)
    mask = _ink_mask(small)
    if mask.mean() < 0.005:
        return 0.0, False
    coarse = np.arange(-limit, limit + 0.01, 1.0)
    scores = np.array([_profile_score(mask, a) for a in coarse])
    best = coarse[int(np.argmax(scores))]
    fine = np.arange(best - 1.0, best + 1.01, 0.1)
    fine_scores = np.array([_profile_score(mask, a) for a in fine])
    angle = float(fine[int(np.argmax(fine_scores))])
    reliable = float(fine_scores.max()) > 1.05 * float(np.median(scores))
    return angle, reliable


def _rotate(img: np.ndarray, angle: float, fill: int) -> np.ndarray:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=fill)


def _without_long_lines(mask: np.ndarray) -> np.ndarray:
    """Убирает рамки и линии таблиц: они длинные и перекашивают оценку ориентации текста."""
    h, w = mask.shape
    m8 = (mask * 255).astype(np.uint8)
    horiz = cv2.morphologyEx(m8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(w // 6, 20), 1)))
    vert = cv2.morphologyEx(m8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(h // 6, 20))))
    lines = cv2.dilate(cv2.bitwise_or(horiz, vert), np.ones((3, 3), np.uint8))
    return cv2.bitwise_and(m8, cv2.bitwise_not(lines))


def _is_sideways(gray: np.ndarray) -> bool:
    """Страница лежит на боку: строки текста идут вертикально. Размазываем «чернила» по горизонтали и
    по вертикали и считаем куски: у горизонтального текста горизонтальное размазывание склеивает буквы
    в слова и строки (кусков мало), а вертикальное оставляет буквы отдельными (кусков много)."""
    small, _ = _resize_long_side(gray, 900)
    mask = _without_long_lines(_ink_mask(small))
    if mask.mean() * 255 < 0.003 * 255:
        return False
    # размер размазывания берём от размера самих знаков: примерно половина высоты буквы
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    sizes = [max(st[cv2.CC_STAT_WIDTH], st[cv2.CC_STAT_HEIGHT]) for st in stats[1:]
             if 3 <= st[cv2.CC_STAT_WIDTH] <= 80 and 3 <= st[cv2.CC_STAT_HEIGHT] <= 80]
    if len(sizes) < 20:
        return False
    k = max(3, int(round(0.5 * float(np.median(sizes)))))
    h_smear = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (k, 1)))
    v_smear = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (1, k)))
    n_h = cv2.connectedComponents(h_smear)[0]
    n_v = cv2.connectedComponents(v_smear)[0]
    return n_h > 1.3 * n_v


def upside_down_score(gray: np.ndarray) -> float | None:
    """Положительное — текст стоит ровно, отрицательное — вверх ногами, None — не определить.
    У латиницы и кириллицы выносных элементов вверху больше (заглавные, б, д, к, l, t), чем внизу
    (р, у, g, q), поэтому хвост «чернил» над плотной полосой строки тяжелее хвоста под ней.
    Мера = (вверху - внизу) / (вверху + внизу) по всем строкам; без OCR, годится как подсказка."""
    small, _ = _resize_long_side(gray, 1400)
    mask = _without_long_lines(_ink_mask(small)) > 0
    profile = mask.sum(axis=1).astype(np.float64)
    if profile.sum() < 500:
        return None
    k = 3
    smooth = np.convolve(profile, np.ones(k) / k, mode="same")
    threshold = 0.12 * smooth.max()
    above_total = below_total = 0.0
    y, n = 0, len(smooth)
    while y < n:
        if smooth[y] <= threshold:
            y += 1
            continue
        start = y
        while y < n and smooth[y] > threshold:
            y += 1
        end = y                                           # строка: [start, end)
        if end - start < 6:
            continue
        seg = profile[start:end]
        core = seg >= 0.5 * seg.max()
        idx = np.flatnonzero(core)
        top, bottom = idx[0], idx[-1] + 1
        above_total += float(seg[:top].sum())
        below_total += float(seg[bottom:].sum())
    total = above_total + below_total
    if total < 200:
        return None
    return (above_total - below_total) / total


def binarize(gray_flat: np.ndarray) -> np.ndarray:
    blur = cv2.GaussianBlur(gray_flat, (3, 3), 0)
    return cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 41, 12)


MIN_TABLE_AREA_RATIO = 0.015     # таблица для выпрямления: не меньше 1,5% кадра и не уже 6% его ширины
PERSPECTIVE_MIN_LEN_RATIO = 0.01   # противоположные стороны таблицы различаются по длине больше чем на 1,5%
PERSPECTIVE_MIN_ANGLE_DEG = 0.3     # или не параллельны больше чем на 0,3°
MIN_TABLE_WIDTH_RATIO = 0.3          # верх и низ таблицы не уже 30% ширины кадра
MIN_QUAD_AREA_RATIO = 0.04           # и вся она не меньше 4% площади кадра
MAX_LEN_DIFF = 0.25                  # стороны отличаются не больше чем на 25%: дальше уже не фото листа под углом
MAX_ANGLE_DIFF_DEG = 12.0
MAX_WARP_SPAN = 2.0                  # образ кадра после выпрямления не больше чем вдвое шире и выше исходного
MAX_CANVAS_GROWTH = 1.6             # выпрямленный кадр не больше чем в 1,6 раза по стороне


def find_table_quad(gray: np.ndarray) -> np.ndarray | None:
    """Четыре угла самой большой таблицы с линиями сетки (TL, TR, BR, BL) или None.
    Таблица на фото, снятом под углом, - трапеция: по ней и выпрямляем кадр."""
    h, w = gray.shape
    ink = cv2.bitwise_not(binarize(gray))
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(w // 25, 40), 1)))
    vert = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(h // 60, 30))))
    glued = cv2.dilate(cv2.bitwise_or(horiz, vert), cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)))
    contours, _ = cv2.findContours(glued, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_area = None, 0.0
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if bw * bh < MIN_TABLE_AREA_RATIO * w * h or bw < 0.06 * w:
            continue
        # настоящая таблица: несколько длинных горизонталей и хотя бы пара вертикалей (рамки листа и подчёркивания не в счёт)
        hy = np.flatnonzero((horiz[y:y + bh, x:x + bw] > 0).sum(axis=1) >= 0.5 * bw)
        vx = np.flatnonzero((vert[y:y + bh, x:x + bw] > 0).sum(axis=0) >= 0.25 * bh)
        if len(np.unique(hy // 6)) < 4 or len(np.unique(vx // 6)) < 3:
            continue
        hull = cv2.convexHull(cnt)
        area = cv2.contourArea(hull)
        if area > best_area:
            best, best_area = hull.reshape(-1, 2).astype(np.float32), area
    if best is None:
        return None
    s, d = best.sum(axis=1), best[:, 0] - best[:, 1]
    return np.array([best[s.argmin()], best[d.argmax()], best[s.argmax()], best[d.argmin()]], dtype=np.float32)


def _edge(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    v = b - a
    return float(np.hypot(*v)), float(np.degrees(np.arctan2(v[1], v[0])))


def rectify_by_table(gray: np.ndarray) -> tuple[np.ndarray, bool]:
    """Если таблица снята с перспективой (стороны не параллельны), выпрямляет кадр так, чтобы таблица стала
    прямоугольником. Нет таблицы или перекос мал - возвращает кадр как есть."""
    quad = find_table_quad(gray)
    if quad is None:
        return gray, False
    tl, tr, br, bl = quad
    top, top_a = _edge(tl, tr); bot, bot_a = _edge(bl, br)
    left, left_a = _edge(tl, bl); right, right_a = _edge(tr, br)
    len_diff = max(abs(top - bot) / max(top, bot), abs(left - right) / max(left, right))
    angle_diff = max(abs(top_a - bot_a), abs(left_a - right_a))
    if len_diff < PERSPECTIVE_MIN_LEN_RATIO and angle_diff < PERSPECTIVE_MIN_ANGLE_DEG:
        return gray, False
    h, w = gray.shape
    # «таблица» должна быть похожа на таблицу: заметной частью кадра, без дикого перекоса. Иначе это клавиатура,
    # полосы или рамка листа, и выпрямление по ним портит снимок, а не исправляет.
    if (min(top, bot) < MIN_TABLE_WIDTH_RATIO * w or cv2.contourArea(quad) < MIN_QUAD_AREA_RATIO * w * h
            or len_diff > MAX_LEN_DIFF or angle_diff > MAX_ANGLE_DIFF_DEG):
        return gray, False
    tw, th = (top + bot) / 2, (left + right) / 2
    target = np.array([[tl[0], tl[1]], [tl[0] + tw, tl[1]], [tl[0] + tw, tl[1] + th], [tl[0], tl[1] + th]], dtype=np.float32)
    H = cv2.getPerspectiveTransform(quad, target)
    corners = cv2.perspectiveTransform(np.array([[[0, 0], [w, 0], [w, h], [0, h]]], dtype=np.float32), H)[0]
    # холст по образам углов кадра, но не больше разумного: сильное растяжение краёв не нужно, лист в кадре, а не весь кадр
    span = corners.max(axis=0) - corners.min(axis=0)
    if span[0] > MAX_WARP_SPAN * w or span[1] > MAX_WARP_SPAN * h:      # кадр растягивается безумно: преобразование негодное
        return gray, False
    x0, y0 = np.maximum(corners.min(axis=0), [-0.15 * w, -0.15 * h])
    x1, y1 = np.minimum(corners.max(axis=0), [1.15 * w, 1.15 * h])
    out_w, out_h = int(min(x1 - x0, MAX_CANVAS_GROWTH * w)), int(min(y1 - y0, MAX_CANVAS_GROWTH * h))
    shift = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], dtype=np.float64)
    return cv2.warpPerspective(gray, shift @ H, (out_w, out_h), flags=cv2.INTER_CUBIC, borderValue=255), True


def preprocess_page(img: np.ndarray, output_long_side: int = OUTPUT_LONG_SIDE) -> PreprocessResult:
    """Картинка (BGR/серая/BGRA, uint8) -> выровненная серая + бинарная и отчёт."""
    report = PreprocessReport()
    gray = _to_gray(img)

    quad = find_page_quad(gray)
    if quad is not None:
        gray = warp_to_rect(gray, quad)
        report.page_found = True
        report.steps.append("perspective")

    gray, _ = _resize_long_side(gray, output_long_side)
    gray = flatten_illumination(gray)
    report.steps.append("illumination")

    if _is_sideways(gray):
        gray = cv2.rotate(gray, cv2.ROTATE_90_COUNTERCLOCKWISE)
        report.rotated_90 = True
        report.steps.append("rotate90")

    angle, reliable = estimate_skew(gray)
    if reliable and abs(angle) >= 0.2:
        gray = _rotate(gray, angle, fill=255)
        gray, _ = _resize_long_side(gray, output_long_side)
        report.skew_deg = angle
        report.steps.append("deskew")

    gray, rectified = rectify_by_table(gray)
    if rectified:
        gray, _ = _resize_long_side(gray, output_long_side)
        report.steps.append("table_perspective")

    score = upside_down_score(gray)
    report.orientation_score = score
    report.flip_suggested = score is not None and score < -UPSIDE_DOWN_MIN_SCORE

    binary = binarize(gray)
    ink = binary == 0
    report.ink_ratio = float(ink.mean())
    if ink.sum() >= 200:
        # резкость и контраст считаем только там, где есть текст: пустые поля листа их не разбавляют
        near_ink = cv2.dilate(ink.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        report.sharpness = float(cv2.Laplacian(gray, cv2.CV_64F)[near_ink].var())
        report.contrast = float(np.median(gray[~ink]) - np.median(gray[ink]))
    report.low_quality = report.sharpness < 50 or report.contrast < 60 or report.ink_ratio < 0.003
    return PreprocessResult(gray=gray, binary=binary, report=report)
