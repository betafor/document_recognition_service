"""Предобработка изображений: синтетический лист с текстом, портим как телефонное фото
(фон, перспектива, наклон, тень, шум) и проверяем, что лист находится и выравнивается.
Реальных документов нет."""
import cv2
import numpy as np
import pytest

from app.imaging import preprocess_page
from app.imaging.preprocess import estimate_skew, find_page_quad

PAGE_W, PAGE_H = 1240, 1754


def make_page(seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    page = np.full((PAGE_H, PAGE_W), 255, np.uint8)
    y = 140
    while y < PAGE_H - 140:
        x = 100
        while x < PAGE_W - 160:
            w = int(rng.integers(60, 220))
            cv2.putText(page, "Tovar 12,50" if rng.random() < 0.5 else "Item 1 234", (x, y),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2, cv2.LINE_AA)
            x += w + 250
        y += 46
    cv2.rectangle(page, (60, 100), (PAGE_W - 60, PAGE_H - 100), 0, 2)
    return page


def photograph(page: np.ndarray, angle: float = 0.0, tilt: float = 0.0, shadow: bool = False,
               noise: float = 0.0, seed: int = 1) -> np.ndarray:
    """Лист на тёмном столе: поворот, лёгкая перспектива, градиент света, шум."""
    rng = np.random.default_rng(seed)
    h, w = page.shape
    canvas_w, canvas_h = int(w * 1.45), int(h * 1.3)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    c = np.array([canvas_w / 2, canvas_h / 2])
    rot = cv2.getRotationMatrix2D((0, 0), angle, 1.0)[:, :2]
    pts = (src - np.array([w / 2, h / 2])) @ rot.T + c
    pts[:, 0] += np.array([-tilt, tilt, -tilt * 0.3, tilt * 0.3]) * w * 0.02
    pts[:, 1] += np.array([tilt, -tilt, tilt * 0.4, -tilt * 0.4]) * h * 0.02
    m = cv2.getPerspectiveTransform(src, pts.astype(np.float32))
    bg = np.full((canvas_h, canvas_w), 60, np.uint8)
    out = cv2.warpPerspective(page, m, (canvas_w, canvas_h), dst=bg, borderMode=cv2.BORDER_TRANSPARENT).astype(np.float32)
    if shadow:
        gx = np.linspace(0.55, 1.05, canvas_w, dtype=np.float32)[None, :]
        out = out * gx
    if noise:
        out = out + rng.normal(0, noise, out.shape)
    return np.clip(out, 0, 255).astype(np.uint8)


def test_clean_page_is_left_alone():
    res = preprocess_page(make_page())
    assert not res.report.page_found and not res.report.rotated_90
    assert abs(res.report.skew_deg) < 0.3 and not res.report.low_quality


@pytest.mark.parametrize("angle", [-8.0, -3.0, 2.5, 7.0, 12.0])
def test_photo_on_table_is_found_and_straightened(angle):
    photo = photograph(make_page(), angle=angle, tilt=1.0, shadow=True, noise=6.0)
    assert find_page_quad(photo) is not None
    res = preprocess_page(photo)
    assert res.report.page_found
    residual, reliable = estimate_skew(res.gray)
    assert reliable and abs(residual) < 0.8, (angle, residual)
    assert not res.report.low_quality


def test_shadow_does_not_destroy_binary():
    flat = preprocess_page(photograph(make_page(), angle=0, shadow=False))
    shaded = preprocess_page(photograph(make_page(), angle=0, shadow=True))
    assert abs(flat.report.ink_ratio - shaded.report.ink_ratio) < 0.02


def test_sideways_page_is_rotated_back():
    sideways = cv2.rotate(make_page(), cv2.ROTATE_90_CLOCKWISE)
    res = preprocess_page(sideways)
    assert res.report.rotated_90
    h, w = res.gray.shape
    assert w > h * 0.6          # снова «портрет», а не лежащая на боку страница


def test_blank_and_blurred_are_flagged_low_quality():
    blank = np.full((1200, 900), 255, np.uint8)
    assert preprocess_page(blank).report.low_quality
    blurred = cv2.GaussianBlur(make_page(), (0, 0), 9)
    assert preprocess_page(blurred).report.low_quality


def test_upside_down_page_gets_flip_suggestion_but_is_not_flipped():
    res = preprocess_page(cv2.rotate(make_page(), cv2.ROTATE_180))
    assert res.report.flip_suggested and (res.report.orientation_score or 0) < 0
    assert "flip180" not in res.report.steps
    assert preprocess_page(make_page()).report.flip_suggested is False


def test_flipped_gives_second_hypothesis():
    res = preprocess_page(cv2.rotate(make_page(), cv2.ROTATE_180))
    other = res.flipped()
    assert other.report.flip_suggested is False and "flip180" in other.report.steps
    assert other.gray.shape == res.gray.shape and not np.array_equal(other.gray, res.gray)


def test_sideways_page_either_direction_is_turned_to_horizontal_lines():
    for code in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
        res = preprocess_page(cv2.rotate(make_page(), code))
        assert res.report.rotated_90
        again = preprocess_page(res.gray)
        assert not again.report.rotated_90          # строки уже горизонтальны; сторону (0°/180°) решает OCR
