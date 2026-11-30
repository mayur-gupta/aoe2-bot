"""Checking that the bot's keyboard and mouse input actually lands.

loopback    No game needed. Sends keys, a mouse move and a click through the software
            backend, watches them arrive in Windows' input stream with a low-level hook,
            and drops them there so nothing gets typed or clicked anywhere.
game_check  With a match running: queues one villager the normal way (select the Town
            Center, train) and checks that food fell by about 50, which proves the game
            itself accepted the input.
"""
import time
from dataclasses import dataclass

import cv2

from . import keys, win32
from .config import SNAPSHOT_DIR
from .controls import Controller

LOOPBACK_KEYS = ["h", "5", ".", "ctrl", "left"]  # a letter, a digit, punctuation, a modifier, an extended key
POINTER_TOLERANCE = 2  # pixels; absolute coordinates are rounded on the way through


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def loopback(controller: Controller) -> list[Check]:
    """Drive the backend's raw key/mouse methods and report what Windows received.

    This bypasses Safety on purpose: every event is swallowed by the probe, so there is
    nothing to protect, and it has to work without the game in focus.
    """
    target = win32.cursor_pos()  # move to where the pointer already is
    expected = 2 * len(LOOPBACK_KEYS) + 3  # down+up per key, then move, button down, button up
    with win32.InputProbe() as probe:
        for key in LOOPBACK_KEYS:
            controller._key(key, True)
            controller._key(key, False)
        controller._move(*target)
        controller._button("left", True)
        controller._button("left", False)
        events = probe.wait_for(expected)

    def injected(found):
        return "injected" if all(e.injected for e in found) else "NOT injected"

    checks = []
    for key in LOOPBACK_KEYS:
        scan, extended, _ = keys.scan_code(key)
        found = [e for e in events if e.device == "key" and e.scan == scan]
        actions = {e.action for e in found}
        ok = actions == {"down", "up"} and all(e.extended == extended for e in found)
        if ok:
            detail = f"scan 0x{scan:02X}{' extended' if extended else ''}, {injected(found)}"
        elif not found:
            detail = f"never arrived (expected scan 0x{scan:02X})"
        else:
            detail = (f"got {sorted(actions)} extended={[e.extended for e in found]}, "
                      f"expected down+up extended={extended}")
        checks.append(Check(f"key {key}", ok, detail))

    moves = [e for e in events if e.device == "mouse" and e.action == "move"]
    if moves:
        x, y = moves[0].pt
        ok = (abs(x - target[0]) <= POINTER_TOLERANCE and abs(y - target[1]) <= POINTER_TOLERANCE)
        detail = f"landed at ({x}, {y}), aimed at {target}, {injected(moves)}"
    else:
        ok, detail = False, "never arrived"
    checks.append(Check("mouse move", ok, detail))

    clicks = [e for e in events if e.device == "mouse" and e.button == "left"]
    actions = {e.action for e in clicks}
    ok = actions == {"down", "up"}
    detail = injected(clicks) if ok else f"got {sorted(actions) or 'nothing'}, expected down+up"
    checks.append(Check("left click", ok, detail))
    return checks


def print_checks(checks: list[Check]) -> None:
    for check in checks:
        print(f"  {check.name:<11} {'seen' if check.ok else 'FAILED':<7} {check.detail}")


def game_check(cfg: dict, calibration: dict, game: win32.GameWindow, countdown: int = 5) -> bool:
    """Queue one villager in the running match and check the food counter dropped."""
    from .brain import VILLAGER_FOOD, QueueVillager
    from .capture import ScreenCapture
    from .controls import Paused, Safety, make_controller
    from .executor import Executor
    from .hud import HudReader

    capture = ScreenCapture()
    hud = HudReader(calibration["regions"], calibration.get("text_height"))
    safety = Safety(game, cfg["input"]["pause_key"])
    controls = make_controller(cfg["input"], safety)
    executor = Executor(controls, cfg["hotkeys"], cfg["economy"], calibration, game)

    def look():
        frame = capture.grab(*game.client_rect())
        return frame, hud.read(frame, fields=("food",)).food

    print("Switch to AoE2: a match where your Town Center is free and you have 50+ food.")
    try:
        for remaining in range(countdown, 0, -1):
            print(f"  queuing one villager in {remaining}", end="\r", flush=True)
            time.sleep(1)
        print()
        if not game.is_foreground():
            print("  FAILED: the game isn't the focused window, so nothing was sent.")
            return False

        before_frame, before = look()
        if before is not None and before < VILLAGER_FOOD:
            print(f"  only {before} food; get to {VILLAGER_FOOD}+ and try again.")
            return False
        try:
            executor.run(QueueVillager())
        except Paused as reason:
            print(f"  interrupted ({reason}); nothing more was sent.")
            return False
        time.sleep(1.5)
        after_frame, after = look()
    finally:
        controls.close()
        safety.stop()

    SNAPSHOT_DIR.mkdir(exist_ok=True)
    cv2.imwrite(str(SNAPSHOT_DIR / "test_input_before.png"), before_frame)
    cv2.imwrite(str(SNAPSHOT_DIR / "test_input_after.png"), after_frame)
    hk = cfg["hotkeys"]
    print(f"  sent: {hk['select_tc']} (select Town Center), {hk['train_villager']} (train villager)")

    if before is None or after is None:
        print(f"  couldn't read food (before={before}, after={after}); run read-hud to fix the "
              f"calibration. Compare test_input_before.png and test_input_after.png in "
              f"{SNAPSHOT_DIR} by eye.")
        return False

    # Villagers gathering during the wait can add a few food, so accept "about 50".
    spent = before - after
    if spent >= 0.7 * VILLAGER_FOOD:
        print(f"  PASSED: food {before} -> {after}. Keys reached the game.")
        return True
    print(f"  FAILED: food {before} -> {after}; a villager would cost {VILLAGER_FOOD}.")
    print("  Likely causes, most likely first:")
    print("   - the hotkeys in config.toml don't match Options > Hotkeys in the game")
    print("   - the Town Center queue is full, or the TC was busy (researching Loom etc.)")
    print("   - the game runs as administrator: Windows silently drops input sent to it from a")
    print("     normal terminal. Start the game normally, or run the bot from an admin terminal.")
    print(f"  Before/after screenshots are in {SNAPSHOT_DIR}.")
    return False
