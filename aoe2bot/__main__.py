"""Command line: python -m aoe2bot {snapshot,calibrate,read-hud,test-input,run,ask,play}"""
import argparse
import time
from datetime import datetime
from pathlib import Path

import cv2

from . import win32
from .config import SNAPSHOT_DIR, load_calibration, load_config, save_calibration


def find_game(cfg) -> win32.GameWindow:
    game = win32.GameWindow.find(cfg["game"]["process_names"])
    if game is None:
        raise SystemExit("Age of Empires II isn't running (or its executable isn't in "
                         "process_names in config.toml).")
    return game


def grab_game_frame(cfg, delay: float):
    """Screenshot of the game area once the game is the window in front.

    The capture copies whatever is on screen where the game is, so another window or a
    terminal overlapping it would end up in the picture."""
    from .capture import ScreenCapture
    game = find_game(cfg)
    print("  Click into the game and keep the mouse off the top bar (tooltips cover numbers).")
    for remaining in range(int(delay), 0, -1):
        print(f"  capturing in {remaining}...", end="\r", flush=True)
        time.sleep(1)
    deadline = time.monotonic() + 10
    while not game.is_foreground():
        if time.monotonic() > deadline:
            raise SystemExit("\nAoE2 never came to the front, so the screenshot would include "
                             "whatever covers it. Click into the game during the countdown.")
        print("  waiting for the game to be the window in front...", end="\r", flush=True)
        time.sleep(0.2)
    time.sleep(0.3)  # let it redraw after coming to the front
    print()
    return ScreenCapture().grab(*game.client_rect())


def print_reading(state) -> None:
    for name, text in state.raw.items():
        problem = state.problems.get(name)
        print(f"  {name:>5}: OCR saw {text!r:<8}" + (f"  -> unreadable: {problem}" if problem else ""))
    print(f"Parsed: {state.summary()}")


def load_image(path: Path):
    frame = cv2.imread(str(path))
    if frame is None:
        raise SystemExit(f"Couldn't read image {path}")
    return frame


def cmd_snapshot(cfg, args):
    frame = grab_game_frame(cfg, args.delay)
    SNAPSHOT_DIR.mkdir(exist_ok=True)
    path = SNAPSHOT_DIR / f"snap_{datetime.now():%Y%m%d_%H%M%S}.png"
    cv2.imwrite(str(path), frame)
    print(f"Saved {path}")


def cmd_calibrate(cfg, args):
    from .calibrate import calibrate
    from .hud import HudReader
    if args.image:
        frame = load_image(args.image)
    else:
        print("In the game, press your select-Town-Center hotkey so the camera is on your TC.")
        frame = grab_game_frame(cfg, delay=5)
    calibration, preview = calibrate(frame)
    save_calibration(calibration)
    SNAPSHOT_DIR.mkdir(exist_ok=True)
    cv2.imwrite(str(SNAPSHOT_DIR / "calibration_check.png"), preview)
    if not args.image:
        cv2.imwrite(str(SNAPSHOT_DIR / "calibration_frame.png"), frame)
    print(f"Saved calibration.json (preview in {SNAPSHOT_DIR / 'calibration_check.png'})")

    # Read the same screenshot back: a wrong value here means a box needs redrawing.
    if calibration["text_height"] is None:
        print("  !! no digits found in any box; check the preview and calibrate again")
        return
    reader = HudReader(calibration["regions"], calibration["text_height"])
    print(f"Reading the calibration screenshot back (digits are "
          f"{calibration['text_height'] * frame.shape[0]:.0f} px tall):")
    print_reading(reader.read(frame, fields=list(reader.regions)))
    print("If those match the game, next:  python -m aoe2bot read-hud")


def cmd_read_hud(cfg, args):
    from .hud import HudReader
    calibration = load_calibration()
    frame = load_image(args.image) if args.image else grab_game_frame(cfg, delay=3)
    debug_dir = SNAPSHOT_DIR / "hud"
    debug_dir.mkdir(parents=True, exist_ok=True)
    if not args.image:
        cv2.imwrite(str(debug_dir / "frame.png"), frame)
    if calibration.get("text_height") is None:
        print("  (calibration.json predates the covered-number check; run calibrate again to "
              "enable it)")
    reader = HudReader(calibration["regions"], calibration.get("text_height"))
    print_reading(reader.read(frame, fields=list(reader.regions), debug_dir=debug_dir))
    print(f"Crops and cleaned-up images are in {debug_dir}")
    if not args.image:
        print(f"To re-read this exact screenshot:  python -m aoe2bot read-hud --image "
              f"{debug_dir / 'frame.png'}")


def cmd_test_input(cfg, args):
    from . import selftest
    if args.game:
        ok = selftest.game_check(cfg, load_calibration(), find_game(cfg))
    else:
        if cfg["input"]["backend"] != "software":
            raise SystemExit("The loopback test only covers the software backend: a Pico's input "
                             "comes from a real USB device and would type into the focused "
                             "window. Use  test-input --game  instead.")
        from .controls import SoftwareController
        print("Sending test keys and a click; they're caught before reaching any window.")
        checks = selftest.loopback(SoftwareController(None, 0))
        selftest.print_checks(checks)
        ok = all(check.ok for check in checks)
        if ok:
            print("Virtual keyboard and mouse work. Next, with a match running:  "
                  "python -m aoe2bot test-input --game")
    raise SystemExit(0 if ok else 1)


def cmd_run(cfg, args):
    from .brain import Brain
    from .capture import ScreenCapture
    from .controls import Paused, Safety, make_controller
    from .executor import Executor
    from .hud import HudReader

    calibration = load_calibration()
    game = find_game(cfg)
    capture = ScreenCapture()
    hud = HudReader(calibration["regions"], calibration.get("text_height"))
    brain = Brain(cfg["economy"], cfg["game"]["game_speed"])
    safety = Safety(game, cfg["input"]["pause_key"])
    controls = executor = None
    if not args.dry_run:
        controls = make_controller(cfg["input"], safety)
        executor = Executor(controls, cfg["hotkeys"], cfg["economy"], calibration, game)

    pause = safety.pause_key.upper()
    print(f"Running{' (dry run: no input will be sent)' if args.dry_run else ''}.")
    print(f"  Before starting: select one villager and press ctrl+{cfg['hotkeys']['select_builder']} "
          f"(the builder).")
    print(f"  {pause} pauses/resumes. The bot also waits whenever the game isn't focused. "
          f"Ctrl+C here quits.")

    tick = cfg["game"]["tick_seconds"]
    last_summary = None
    blind_ticks = 0
    try:
        while game.exists():
            started = time.monotonic()
            if safety.paused.is_set() or not game.is_foreground():
                time.sleep(0.25)
                continue

            state = hud.read(capture.grab(*game.client_rect()))
            blind_ticks = blind_ticks + 1 if state.pop is None else 0
            if blind_ticks == 10:
                print(f"  !! couldn't read the population for 10 ticks "
                      f"({state.problems.get('pop', 'unknown reason')}); run read-hud to debug")

            actions = brain.step(state, started)
            summary = state.summary()
            if actions or summary != last_summary:
                todo = ", ".join(map(str, actions)) or "-"
                print(f"[{datetime.now():%H:%M:%S}] {summary:<40} -> {todo}")
                last_summary = summary

            if executor is not None:
                for i, action in enumerate(actions):
                    try:
                        executor.run(action)
                    except Paused as reason:
                        print(f"  interrupted ({reason}); will retry")
                        for skipped in actions[i:]:
                            brain.rollback(skipped)
                        controls.release_all()
                        break

            time.sleep(max(0.0, tick - (time.monotonic() - started)))
        print("Game closed.")
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        safety.stop()
        if controls is not None:
            controls.close()


def print_turn(decision, outcomes, spent: float) -> None:
    print(f"  sees:  {decision.observation}")
    print(f"  notes: {decision.notes}")
    for i, (action, outcome) in enumerate(zip(decision.actions, outcomes), 1):
        print(f"  {i}. {action} -> {outcome}")
    if not decision.actions:
        print("  (no actions)")
    print(f"  cost ${decision.cost:.3f} this turn, ${spent:.2f} so far")


def make_claude(cfg, calibration, controls, client_rect):
    from .commander import Commander, Layout
    from .menu import Menu
    from .vision import ClaudeBrain
    menu = Menu.from_config(cfg["claude"])
    commander = Commander(controls, cfg["hotkeys"], menu, Layout(calibration), client_rect)
    return ClaudeBrain(cfg["claude"], menu), commander


def cmd_ask(cfg, args):
    """One turn on one screenshot: shows what Claude would do, sends no input."""
    from .hud import HudReader
    from .vision import TurnFailed
    calibration = load_calibration()
    frame = load_image(args.image) if args.image else grab_game_frame(cfg, delay=3)
    h, w = frame.shape[:2]
    state = HudReader(calibration["regions"], calibration.get("text_height")).read(
        frame, fields=list(calibration["regions"]))
    brain, commander = make_claude(cfg, calibration, None, lambda: (0, 0, w, h))
    print(f"Asking {brain.model} (resources read: {state.summary()})...")
    try:
        decision = brain.decide(frame, state, elapsed=0)
    except TurnFailed as e:
        raise SystemExit(f"No decision: {e}")
    outcomes = commander.run(decision.actions, decision.image_size, brain.max_actions)
    print_turn(decision, outcomes, brain.spent)
    print(f"Positions above are pixels of the {w}x{h} screenshot. Nothing was sent to the game.")


def cmd_play(cfg, args):
    import json
    from .capture import ScreenCapture
    from .controls import Safety, make_controller
    from .hud import HudReader
    from .vision import TurnFailed

    calibration = load_calibration()
    game = find_game(cfg)
    claude_cfg = cfg["claude"]
    capture = ScreenCapture()
    hud = HudReader(calibration["regions"], calibration.get("text_height"))
    safety = Safety(game, cfg["input"]["pause_key"])
    controls = None if args.dry_run else make_controller(cfg["input"], safety)
    brain, commander = make_claude(cfg, calibration, controls, game.client_rect)
    budget = args.budget if args.budget is not None else claude_cfg["max_dollars"]

    log_dir = SNAPSHOT_DIR / "play" / f"{datetime.now():%Y%m%d_%H%M%S}"
    log_dir.mkdir(parents=True, exist_ok=True)
    pause = safety.pause_key.upper()
    print(f"Claude ({brain.model}, effort {brain.effort}) is playing"
          f"{' (dry run: no input will be sent)' if args.dry_run else ''}. "
          f"Budget ${budget:.2f}.")
    print(f"  {pause} pauses/resumes; nothing is sent to Claude (or billed) while paused or "
          f"while the game isn't focused. Ctrl+C here quits.")
    print(f"  Turns are logged to {log_dir}")

    started = time.monotonic()
    try:
        while game.exists():
            if brain.spent >= budget:
                print(f"Budget of ${budget:.2f} reached (spent ${brain.spent:.2f}); stopping. "
                      f"Raise [claude] max_dollars or pass --budget to play longer.")
                break
            if safety.paused.is_set() or not game.is_foreground():
                time.sleep(0.25)
                continue

            turn_start = time.monotonic()
            toggles = safety.toggles
            frame = capture.grab(*game.client_rect())
            state = hud.read(frame, fields=list(hud.regions))
            print(f"[{datetime.now():%H:%M:%S}] turn {brain.turn + 1}  {state.summary()}")
            try:
                decision = brain.decide(frame, state, turn_start - started)
            except TurnFailed as e:
                print(f"  no decision: {e}; trying again")
                time.sleep(e.retry_after)
                continue

            if safety.toggles != toggles or safety.paused.is_set() or not game.is_foreground():
                # The view may have changed while Claude was thinking.
                outcomes = ["not run: the game was paused or lost focus while you were thinking"] \
                    * len(decision.actions)
            else:
                outcomes = commander.run(decision.actions, decision.image_size, brain.max_actions)
            brain.record(decision, outcomes, state)
            print_turn(decision, outcomes, brain.spent)

            with open(log_dir / "turns.jsonl", "a", encoding="utf-8") as log:
                log.write(json.dumps({
                    "turn": brain.turn, "time": datetime.now().isoformat(timespec="seconds"),
                    "resources": state.summary(), "observation": decision.observation,
                    "notes": decision.notes, "actions": [str(a) for a in decision.actions],
                    "outcomes": outcomes, "cost": round(decision.cost, 4)}) + "\n")
            if args.save_frames:
                cv2.imwrite(str(log_dir / f"turn_{brain.turn:04d}.jpg"), frame)

            time.sleep(max(0.0, claude_cfg["min_turn_seconds"] - (time.monotonic() - turn_start)))
        else:
            print("Game closed.")
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        safety.stop()
        if controls is not None:
            controls.close()
        print(f"Claude played {brain.turn} turns for about ${brain.spent:.2f}.")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m aoe2bot",
                                     description="An Age of Empires II bot that reads the "
                                                 "screen and sends keyboard/mouse input.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("snapshot", help="save a screenshot of the game")
    p.add_argument("--delay", type=float, default=5, help="seconds to switch to the game")
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("calibrate", help="mark the HUD regions and Town Center")
    p.add_argument("--image", type=Path, help="use a saved screenshot instead of the live game")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("read-hud", help="read the resource bar once and show what OCR saw")
    p.add_argument("--image", type=Path, help="use a saved screenshot instead of the live game")
    p.set_defaults(func=cmd_read_hud)

    p = sub.add_parser("test-input", help="check that the virtual keyboard and mouse work")
    p.add_argument("--game", action="store_true",
                   help="queue one villager in a running match and check food drops by 50")
    p.set_defaults(func=cmd_test_input)

    p = sub.add_parser("run", help="play the opening with simple rules (villagers and houses)")
    p.add_argument("--dry-run", action="store_true", help="read and decide, but send no input")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("ask", help="show what Claude would do on one screenshot (one paid turn)")
    p.add_argument("--image", type=Path, help="use a saved screenshot instead of the live game")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("play", help="let Claude play the whole game from screenshots (paid)")
    p.add_argument("--dry-run", action="store_true",
                   help="ask Claude every turn but send no input (still paid)")
    p.add_argument("--budget", type=float, help="stop after this many dollars (default: "
                                                "[claude] max_dollars)")
    p.add_argument("--save-frames", action="store_true",
                   help="also save each turn's screenshot next to the log")
    p.set_defaults(func=cmd_play)

    args = parser.parse_args(argv)
    win32.make_dpi_aware()
    args.func(load_config(), args)


if __name__ == "__main__":
    main()
