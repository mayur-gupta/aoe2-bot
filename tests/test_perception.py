from pathlib import Path

import cv2
import numpy as np
import pytest

from aoe2bot.executor import house_points
from aoe2bot.hud import (Glyph, HudReader, crop, expected_chars, find_glyphs, find_tesseract,
                         measure_text_height, parse_pop, parse_resource)

FIXTURES = Path(__file__).parent / "fixtures"
needs_tesseract = pytest.mark.skipif(find_tesseract() is None, reason="Tesseract not installed")
WHOLE = [0, 0, 1, 1]   # a box covering the whole image
BAR = (27, 26, 25)     # BGR of AoE2 DE's top bar


def test_parse_pop():
    assert parse_pop("4/5") == (4, 5)
    assert parse_pop(" 12 / 15 ") == (12, 15)
    assert parse_pop("45") is None        # slash misread: refuse rather than guess
    assert parse_pop("") is None
    assert parse_pop(None) is None
    assert parse_pop("3/0") is None


def test_parse_resource():
    assert parse_resource("200") == 200
    assert parse_resource(" 1 50 ") == 150
    assert parse_resource("") is None
    assert parse_resource("1234567") is None


def test_crop_uses_fractions():
    frame = np.zeros((100, 200, 3), np.uint8)
    assert crop(frame, [0.5, 0.5, 0.25, 0.1]).shape == (10, 50, 3)


CALIBRATION = {
    "regions": {"food": [0.0, 0.0, 0.05, 0.03], "pop": [0.3, 0.0, 0.05, 0.03]},
    "tc": [0.45, 0.42, 0.1, 0.12],
    "panel": [0.0, 0.8, 1.0, 0.2],
}


def test_house_points_stay_off_the_hud():
    client = (0, 0, 1920, 1080)
    points = house_points(CALIBRATION, client, rings=[1.0, 1.5, 2.0, 4.0])
    assert points
    for x, y in points:
        assert 0.03 * 1080 < y < 0.8 * 1080
        assert 0 < x < 1920


def test_house_points_follow_the_window_position():
    shifted = house_points(CALIBRATION, (100, 50, 1920, 1080), rings=[1.0])
    base = house_points(CALIBRATION, (0, 0, 1920, 1080), rings=[1.0])
    assert [(x - 100, y - 50) for x, y in shifted] == base


def number_image(text: str, left: int = 10) -> np.ndarray:
    img = np.full((32, 80, 3), BAR, np.uint8)
    cv2.putText(img, text, (left, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (240, 240, 240), 2)
    return img


def read_one(img: np.ndarray, text_height_px: float | None = None):
    text_height = text_height_px / img.shape[0] if text_height_px else None
    return HudReader({"wood": WHOLE}, text_height).read(img, fields=["wood"])


def test_measure_text_height_on_real_game_pixels():
    img = cv2.imread(str(FIXTURES / "wood_200_frame_line.png"))
    assert measure_text_height(img, {"wood": WHOLE}) * img.shape[0] == 10


@pytest.mark.parametrize("fixture", ["stone_200_big_box.png", "pop_4of5_big_box.png"])
def test_measure_text_height_ignores_the_bars_decoration(fixture):
    # Real crops from generous boxes: they hold the bar's 1-2 px lines and specks too.
    # Counting those made the measured height 2 px instead of 10.
    img = cv2.imread(str(FIXTURES / fixture))
    assert measure_text_height(img, {"x": WHOLE}) * img.shape[0] == 10


def test_touching_digits_count_by_width():
    single = Glyph(0, 0, 7, 10, 1)
    pair = Glyph(10, 0, 16, 10, 2)   # two digits whose 1 px gap closed
    assert expected_chars([single, single, single], 10) == 3
    assert expected_chars([single, pair], 10) == 3
    assert expected_chars([Glyph(0, 0, 3, 10, 1)], 10) == 1  # a narrow "1"


@needs_tesseract
def test_reads_real_number_next_to_a_frame_line():
    # Real crop from the game: "200" with the bar's frame line inside the box.
    state = read_one(cv2.imread(str(FIXTURES / "wood_200_frame_line.png")), 10)
    assert state.wood == 200 and not state.problems


@needs_tesseract
def test_refuses_real_number_with_its_bottom_covered():
    # Real crop: "200" with a window covering its bottom 3 rows. Plain OCR read it as nothing
    # or a lone digit; the reader must say "don't know", never a wrong number.
    state = read_one(cv2.imread(str(FIXTURES / "stone_200_covered.png")), 10)
    assert state.wood is None
    assert "covered" in state.problems["wood"]


@needs_tesseract
def test_reads_real_numbers_from_generous_boxes():
    for fixture, field, expected in [("stone_200_big_box.png", "stone", 200),
                                     ("pop_4of5_big_box.png", "pop", 4)]:
        img = cv2.imread(str(FIXTURES / fixture))
        state = HudReader({field: WHOLE}, 10 / img.shape[0]).read(img, fields=[field])
        assert getattr(state, field) == expected and not state.problems, state.problems
        if field == "pop":
            assert state.pop_cap == 5


@needs_tesseract
def test_decoration_around_the_number_is_ignored():
    img = np.full((48, 80, 3), BAR, np.uint8)
    cv2.putText(img, "250", (10, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (240, 240, 240), 2)
    img[6, 8:60] = img[40, 5:70] = (150, 150, 150)       # thin lines above and below
    img[3:6, 40:44] = img[43:46, 20:23] = (200, 200, 200)  # small specks
    text_height = measure_text_height(img, {"wood": WHOLE}) * img.shape[0]
    assert text_height >= 10
    assert read_one(img, text_height).wood == 250


@needs_tesseract
def test_frame_line_at_box_edge_is_ignored():
    img = number_image("250")
    img[:, 2] = (200, 200, 200)  # bright vertical line from top to bottom
    assert read_one(img).wood == 250


@needs_tesseract
def test_partly_covered_number_is_refused():
    img = number_image("250")
    text_height = measure_text_height(img, {"wood": WHOLE}) * img.shape[0]
    glyphs, _, _ = find_glyphs(img)
    bottom = max(g.y + g.h for g in glyphs)
    img[bottom - round(0.35 * text_height):, :] = BAR  # cover the lower third of the digits
    state = read_one(img, text_height)
    assert state.wood is None and "covered" in state.problems["wood"]


@needs_tesseract
def test_digit_clipped_by_the_box_is_refused():
    text_height = measure_text_height(number_image("250"), {"wood": WHOLE}) * 32
    state = read_one(number_image("250", left=-5), text_height)  # the 2 hangs off the left edge
    assert state.wood is None and "edge" in state.problems["wood"]


@needs_tesseract
def test_ocr_reads_light_digits_on_a_dark_bar():
    img = np.full((30, 90, 3), (25, 45, 70), np.uint8)  # dark brown, BGR
    cv2.putText(img, "1234", (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (235, 235, 235), 2)
    frame = np.zeros((300, 900, 3), np.uint8)
    frame[0:30, 0:90] = img
    state = HudReader({"wood": [0, 0, 0.1, 0.1]}).read(frame, fields=["wood"])
    assert state.wood == 1234
