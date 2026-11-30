"""Perception: reading the resource bar with OCR.

Each field is cropped from a box you mark once with `calibrate`. Inside the box:

1. Find the glyphs: bright blobs on the dark bar. Blobs touching the box edge are
   dropped; they're frame lines or bits of the neighbouring icon, and they derail OCR.
   The number is the biggest group of blobs sharing one row at a similar height; the
   bar's decorative lines and specks around it are ignored.
2. Refuse the field if the glyphs look wrong: shorter than the text height measured at
   calibration means something (a window, a tooltip) covers part of the number; a
   digit-sized blob on the box edge means the box clips the number.
3. Crop tight around the glyphs, enlarge 4x, and let Tesseract read it, restricted to
   digits (and '/'). The number of characters read must match how many the glyphs'
   widths add up to, which catches a dropped or invented digit.

A field that can't be read reliably comes back as None with a reason in `problems`,
never as a guess: food=2 from a half-hidden "200" is worse than not knowing.
"""
import re
import shutil
import statistics
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
import pytesseract

RESOURCES = ("food", "wood", "gold", "stone")
TESSERACT_DEFAULT = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")

MIN_GLYPH_AREA = 4      # pixels; smaller blobs are specks
MIN_TEXT_HEIGHT = 5     # pixels; shorter blobs are the bar's decoration, not digits
SAME_HEIGHT = 0.6       # digits of one number are within this height ratio of each other
COVERED_RATIO = 0.8     # glyphs shorter than this share of the text height are cut off
EDGE_SLACK = 2          # pixels; how closely a clipped digit lines up with the others
DIGIT_WIDTH = 0.75      # a digit's width as a share of the text height
SCALE = 4               # enlargement before OCR: Tesseract likes text ~40 px tall
MARGIN = 2              # pixels kept around the glyphs before enlarging
PAD = 20                # white border added around the enlarged text


@dataclass
class HudState:
    food: int | None = None
    wood: int | None = None
    gold: int | None = None
    stone: int | None = None
    pop: int | None = None
    pop_cap: int | None = None
    raw: dict[str, str] = field(default_factory=dict)       # what the OCR literally saw
    problems: dict[str, str] = field(default_factory=dict)  # why a field is None

    def summary(self) -> str:
        def show(value):
            return "?" if value is None else str(value)
        parts = [f"{name}={show(getattr(self, name))}" for name in RESOURCES if name in self.raw]
        if "pop" in self.raw:
            parts.append(f"pop={show(self.pop)}/{show(self.pop_cap)}")
        return " ".join(parts)


@dataclass(frozen=True)
class Glyph:
    x: int
    y: int
    w: int
    h: int
    label: int  # its id in the connected-components image


def parse_resource(text: str | None) -> int | None:
    digits = re.sub(r"\D", "", text or "")
    if not digits or len(digits) > 5:
        return None
    return int(digits)


def parse_pop(text: str | None) -> tuple[int, int] | None:
    match = re.search(r"(\d+)\s*/\s*(\d+)", text or "")
    if not match:
        return None
    pop, cap = int(match[1]), int(match[2])
    if cap == 0 or cap > 1000 or pop > 1000:
        return None  # OCR garbage
    return pop, cap


def crop(frame: np.ndarray, box: list[float]) -> np.ndarray:
    """Cut out a region given as fractions (x, y, w, h) of the frame."""
    h, w = frame.shape[:2]
    x0, y0 = round(box[0] * w), round(box[1] * h)
    x1, y1 = round((box[0] + box[2]) * w), round((box[1] + box[3]) * h)
    return frame[y0:y1, x0:x1]


def brightness(img: np.ndarray) -> np.ndarray:
    """Brightest channel per pixel: white and coloured (e.g. red) text both stand out."""
    return img.max(axis=2) if img.ndim == 3 else img


def find_glyphs(region: np.ndarray) -> tuple[list[Glyph], list[Glyph], np.ndarray]:
    """(blobs inside the box, blobs touching its edge, the components label image)."""
    _, mask = cv2.threshold(brightness(region), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    h, w = mask.shape
    inside, edge = [], []
    for label, (x, y, bw, bh, area) in enumerate(stats):
        if label == 0 or area < MIN_GLYPH_AREA:
            continue
        glyph = Glyph(int(x), int(y), int(bw), int(bh), label)
        touches = x == 0 or y == 0 or x + bw == w or y + bh == h
        (edge if touches else inside).append(glyph)
    return inside, edge, labels


def _overlap(a: Glyph, b: Glyph) -> int:
    """How many rows two blobs share."""
    return min(a.y + a.h, b.y + b.h) - max(a.y, b.y)


def find_number(inside: list[Glyph], text_height: float | None = None) -> list[Glyph]:
    """The blobs that make up the number, left to right.

    A number's digits sit on one row at about the same height, while the bar's
    decoration is thin lines and specks above and below it. So: the biggest group of
    blobs that share a row and have similar heights. text_height (pixels), when known,
    rules out anything far too tall to be text and breaks ties.
    """
    candidates = [g for g in inside if g.h >= MIN_TEXT_HEIGHT
                  and (text_height is None or g.h <= 1.5 * text_height)]

    def rank(group):
        closeness = -abs(statistics.median(g.h for g in group) - text_height) if text_height else 0
        return len(group), closeness, sum(g.w * g.h for g in group)

    best: list[Glyph] = []
    for seed in candidates:
        group = [g for g in candidates
                 if _overlap(g, seed) >= 0.5 * min(g.h, seed.h)
                 and SAME_HEIGHT <= g.h / seed.h <= 1 / SAME_HEIGHT]
        if not best or rank(group) > rank(best):
            best = group
    return sorted(best, key=lambda g: g.x)


def select_text(inside: list[Glyph], edge: list[Glyph],
                text_height: float | None) -> tuple[list[Glyph], str | None]:
    """Pick the glyphs that make up the number, or say why the field can't be trusted.

    text_height is in pixels of this frame; None (old calibrations) skips the checks
    that need it.
    """
    number = find_number(inside, text_height)
    if not number:
        return [], ("no number found: something covers it, or the box cuts through it "
                    "(redraw the box with some space around the number)")
    ref = text_height or statistics.median(g.h for g in number)
    shortest = min(g.h for g in number)
    if text_height and shortest < COVERED_RATIO * text_height:
        return [], (f"partly covered: digits are {shortest} px tall, expected "
                    f"{text_height:.0f}. Is a window or tooltip over the top bar?")

    top = min(g.y for g in number)
    bottom = max(g.y + g.h for g in number)
    left = min(g.x for g in number)
    right = max(g.x + g.w for g in number)
    # Something short on the digits' row, right beside them: a digit that's mostly hidden.
    beside = [g for g in inside if g not in number and g.h >= 3
              and g.y < bottom and g.y + g.h > top
              and g.x < right + ref and g.x + g.w > left - ref]
    if beside:
        return [], "partly covered: there's a fragment beside the digits. Is something over them?"

    clipped = [g for g in edge
               if abs(g.y - top) <= EDGE_SLACK and abs(g.y + g.h - bottom) <= EDGE_SLACK
               and g.w <= 1.2 * ref]
    if clipped:
        return [], "a digit touches the box edge: redraw the box with some space around the number"
    return number, None


def expected_chars(glyphs: list[Glyph], text_height: float) -> int:
    """How many characters the glyphs hold. Usually one each, but at small sizes
    neighbouring digits can touch and form one wide blob, so count by width."""
    return sum(max(1, round(g.w / (DIGIT_WIDTH * text_height))) for g in glyphs)


def prepare_for_ocr(region: np.ndarray, glyphs: list[Glyph], labels: np.ndarray) -> np.ndarray:
    """Dark text on white, cropped tight around the glyphs and enlarged."""
    keep = np.isin(labels, [g.label for g in glyphs]).astype(np.uint8)
    keep = cv2.dilate(keep, np.ones((3, 3), np.uint8))  # keep the anti-aliased edges
    bright = np.where(keep > 0, brightness(region), 0).astype(np.uint8)
    h, w = bright.shape
    x0 = max(min(g.x for g in glyphs) - MARGIN, 0)
    y0 = max(min(g.y for g in glyphs) - MARGIN, 0)
    x1 = min(max(g.x + g.w for g in glyphs) + MARGIN, w)
    y1 = min(max(g.y + g.h for g in glyphs) + MARGIN, h)
    big = cv2.resize(bright[y0:y1, x0:x1], None, fx=SCALE, fy=SCALE,
                     interpolation=cv2.INTER_CUBIC)
    _, bw = cv2.threshold(big, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return cv2.copyMakeBorder(bw, PAD, PAD, PAD, PAD, cv2.BORDER_CONSTANT, value=255)


def measure_text_height(frame: np.ndarray, regions: dict[str, list[float]]) -> float | None:
    """Median digit height across the boxes, as a fraction of the frame height.

    Only the numbers' own glyphs count (see find_number): a generous box also holds the
    bar's decoration, which is much shorter and would drag the median down."""
    heights = [g.h for box in regions.values()
               for g in find_number(find_glyphs(crop(frame, box))[0])]
    if not heights:
        return None
    return statistics.median(heights) / frame.shape[0]


def find_tesseract() -> str | None:
    if shutil.which("tesseract"):
        return "tesseract"
    if TESSERACT_DEFAULT.exists():
        return str(TESSERACT_DEFAULT)
    return None


class HudReader:
    def __init__(self, regions: dict[str, list[float]], text_height: float | None = None):
        """text_height: from calibration.json, a fraction of the frame height like the boxes."""
        self.regions = regions
        self.text_height = text_height
        cmd = find_tesseract()
        if cmd is None:
            raise SystemExit("Tesseract OCR isn't installed. Install it with:\n"
                             "  winget install UB-Mannheim.TesseractOCR")
        pytesseract.pytesseract.tesseract_cmd = cmd

    def read(self, frame: np.ndarray, fields=("food", "wood", "pop"),
             debug_dir: Path | None = None) -> HudState:
        text_px = self.text_height * frame.shape[0] if self.text_height else None
        raw, problems = {}, {}
        for name in fields:
            if name not in self.regions:
                continue
            region = crop(frame, self.regions[name])
            if debug_dir is not None:
                cv2.imwrite(str(debug_dir / f"{name}_crop.png"), region)
            inside, edge, labels = find_glyphs(region)
            glyphs, problem = select_text(inside, edge, text_px)
            if problem:
                raw[name], problems[name] = "", problem
                continue
            clean = prepare_for_ocr(region, glyphs, labels)
            if debug_dir is not None:
                cv2.imwrite(str(debug_dir / f"{name}_ocr.png"), clean)
            chars = "0123456789/" if name == "pop" else "0123456789"
            text = pytesseract.image_to_string(
                clean, config=f"--psm 7 -c tessedit_char_whitelist={chars}").strip()
            raw[name] = text
            read = re.sub(r"\s", "", text)
            expected = expected_chars(glyphs, text_px or statistics.median(g.h for g in glyphs))
            if len(read) != expected:
                problems[name] = (f"OCR read {text!r} ({len(read)} characters) but the number "
                                  f"looks {expected} characters long")
            elif name == "pop" and parse_pop(text) is None:
                problems[name] = f"OCR read {text!r}, which isn't a population like 4/5"
            elif name != "pop" and parse_resource(text) is None:
                problems[name] = f"OCR read {text!r}, which isn't a number"

        def value(name):
            return None if name in problems else raw.get(name)

        pop = parse_pop(value("pop"))
        return HudState(
            **{name: parse_resource(value(name)) for name in RESOURCES},
            pop=pop[0] if pop else None,
            pop_cap=pop[1] if pop else None,
            raw=raw,
            problems=problems,
        )
