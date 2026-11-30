"""Turning the brain's decisions into hotkeys and clicks."""
import math

from . import keys
from .brain import BuildHouse, QueueVillager
from .controls import Controller
from .win32 import GameWindow


def house_points(calibration: dict, client: tuple[int, int, int, int],
                 rings: list[float], per_ring: int = 8) -> list[tuple[int, int]]:
    """Candidate screen points for houses: rings around the Town Center.

    Assumes the camera is centred on the TC (pressing the select-TC hotkey does that),
    which is how the TC box was calibrated. Points that would land on the HUD
    (top resource bar, bottom panel, screen edges) are dropped so clicks never hit UI.
    """
    left, top, width, height = client
    tx, ty, tw, th = calibration["tc"]
    cx, cy = left + (tx + tw / 2) * width, top + (ty + th / 2) * height
    tc_w, tc_h = tw * width, th * height

    top_bar_bottom = max(y + h for _, y, _, h in calibration["regions"].values())
    y_min = top + top_bar_bottom * height + 0.3 * tc_h
    y_max = top + calibration["panel"][1] * height - 0.3 * tc_h
    x_min, x_max = left + 0.02 * width, left + 0.98 * width

    points = []
    for radius in rings:
        for i in range(per_ring):
            angle = 2 * math.pi * i / per_ring
            x = cx + radius * math.cos(angle) * tc_w
            y = cy + radius * math.sin(angle) * tc_h
            if x_min < x < x_max and y_min < y < y_max:
                points.append((round(x), round(y)))
    return points


class Executor:
    def __init__(self, controls: Controller, hotkeys: dict, economy: dict,
                 calibration: dict, game: GameWindow):
        self.c = controls
        self.hk = hotkeys
        self.calibration = calibration
        self.game = game
        self.rings = economy["house_rings"]
        self.tries = economy["house_tries"]
        # Fail now on a typo in config.toml, not halfway through a game.
        for hotkey in [hotkeys["select_tc"], hotkeys["train_villager"],
                       hotkeys["select_builder"], hotkeys["cancel"], *hotkeys["build_house"]]:
            keys.parse_chord(hotkey)

    def run(self, action) -> None:
        if isinstance(action, QueueVillager):
            self.c.tap(self.hk["select_tc"])
            self.c.tap(self.hk["train_villager"])
        elif isinstance(action, BuildHouse):
            self._build_house(action.spot)
        else:
            raise TypeError(f"don't know how to do {action!r}")

    def _build_house(self, start: int) -> None:
        points = house_points(self.calibration, self.game.client_rect(), self.rings)
        if not points:
            print("  no house spots fit on screen; check the calibration")
            return
        self.c.tap(self.hk["select_tc"])        # centre the camera on the TC
        self.c.tap(self.hk["select_builder"])   # select the builder without moving the camera
        for key in self.hk["build_house"]:
            self.c.tap(key)
        # Click candidate spots in turn. A blocked spot leaves the house blueprint on the
        # cursor, so the next click tries again; once one lands, placement mode ends and
        # any remaining clicks are plain clicks on the map.
        for i in range(self.tries):
            self.c.click(*points[(start + i) % len(points)])
        self.c.tap(self.hk["cancel"])
