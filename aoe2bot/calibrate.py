"""Mark the screen regions the bot needs by dragging boxes on a screenshot.

Everything is saved as fractions of the game area, so it keeps working if the window
size changes. It does depend on your UI scale and camera zoom: recalibrate if you
change either.
"""
import cv2
import numpy as np

from . import win32
from .hud import measure_text_height

WINDOW = "AoE2 calibration"

TARGETS = [
    # (key, what to drag around, required)
    ("food", "the FOOD stockpile number (only the big number)", True),
    ("wood", "the WOOD stockpile number", True),
    ("gold", "the GOLD stockpile number (optional: press C to skip)", False),
    ("stone", "the STONE stockpile number (optional: press C to skip)", False),
    ("pop", "the POPULATION counter, e.g. 4/5", True),
    ("tc", "your TOWN CENTER (the whole building)", True),
    ("panel", "the bottom HUD panel, from its top edge to the bottom of the screen", True),
    ("minimap", "the MINIMAP in the bottom-right corner (optional, used by `play`: press C to "
                "skip)", False),
]


def calibrate(frame: np.ndarray) -> tuple[dict, np.ndarray]:
    """Returns (calibration, annotated preview image)."""
    h, w = frame.shape[:2]
    screen_w, screen_h = win32.primary_screen_size()
    scale = min(1.0, 0.85 * screen_w / w, 0.85 * screen_h / h)
    shown = cv2.resize(frame, None, fx=scale, fy=scale) if scale < 1 else frame.copy()

    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    cv2.setWindowProperty(WINDOW, cv2.WND_PROP_TOPMOST, 1)

    boxes = {}
    for key, description, required in TARGETS:
        while True:
            prompt = f"Drag a box around {description}, then press ENTER"
            print(prompt)
            cv2.setWindowTitle(WINDOW, prompt)
            x, y, bw, bh = cv2.selectROI(WINDOW, shown, showCrosshair=False, fromCenter=False)
            if bw and bh:
                boxes[key] = [x / scale / w, y / scale / h, bw / scale / w, bh / scale / h]
                cv2.rectangle(shown, (x, y), (x + bw, y + bh), (0, 255, 255), 2)
                cv2.putText(shown, key, (x, y + bh + 16), cv2.FONT_HERSHEY_SIMPLEX,
                            0.5, (0, 255, 255), 1, cv2.LINE_AA)
                break
            if not required:
                print(f"  skipped {key}")
                break
            print(f"  {key} is required; try again")
    cv2.destroyAllWindows()

    regions = {k: boxes[k] for k in ("food", "wood", "gold", "stone", "pop") if k in boxes}
    calibration = {
        "frame_size": [w, h],
        "regions": regions,
        # Digit height as a fraction of the frame, like the boxes. Lets the reader spot a
        # number that's partly covered (shorter than this) instead of misreading it.
        "text_height": measure_text_height(frame, regions),
        "tc": boxes["tc"],
        "panel": boxes["panel"],
    }
    if "minimap" in boxes:
        calibration["minimap"] = boxes["minimap"]
    return calibration, shown
