"""Action output: pressing keys and clicking, through one of two backends.

SoftwareController  Windows SendInput. No hardware needed.
PicoController      A Raspberry Pi Pico plugged in over USB, acting as a real HID
                    keyboard + mouse. The PC tells it what to press over serial.

Both share the same safety rule: before every key press or click, check that the
user hasn't paused the bot and that the game is still the focused window.
"""
import threading
import time

from . import keys, win32

HOLD = 0.03  # how long a key or button stays down
DRAG_STEPS = 8  # intermediate pointer moves in a drag, so the game sees a box being drawn


class Paused(Exception):
    """Raised before an input would be sent while the bot shouldn't be acting."""


class Safety:
    def __init__(self, game: win32.GameWindow, pause_key: str = "f12"):
        self.game = game
        self.pause_key = keys.normalize(pause_key)
        self._vk, _ = keys.virtual_key(self.pause_key)
        self.paused = threading.Event()
        self.toggles = 0  # counts pause/resume presses, to notice a pause that's already over
        self._stop = threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        was_down = False
        while not self._stop.wait(0.03):
            down = win32.key_is_down(self._vk)
            if down and not was_down:
                self.toggles += 1
                if self.paused.is_set():
                    self.paused.clear()
                    print(f"\n>> resumed ({self.pause_key.upper()} to pause)")
                else:
                    self.paused.set()
                    print(f"\n>> paused ({self.pause_key.upper()} to resume)")
            was_down = down

    def check(self):
        if self.paused.is_set():
            raise Paused(f"paused with {self.pause_key.upper()}")
        if not self.game.is_foreground():
            raise Paused("game window lost focus")

    def stop(self):
        self._stop.set()


class Controller:
    def __init__(self, safety: Safety, key_delay: float):
        self.safety = safety
        self.key_delay = key_delay
        self._held: list[str] = []

    # Backends implement these three.
    def _key(self, key: str, down: bool): raise NotImplementedError
    def _move(self, x: int, y: int): raise NotImplementedError
    def _button(self, button: str, down: bool): raise NotImplementedError

    def tap(self, hotkey: str):
        """Press and release a hotkey such as 'h' or 'ctrl+5'."""
        mods, key = keys.parse_chord(hotkey)
        self.safety.check()
        try:
            for k in (*mods, key):
                self._key(k, True)
                self._held.append(k)
            time.sleep(HOLD)
        finally:
            self.release_all()
        time.sleep(self.key_delay)

    def click(self, x: int, y: int, button: str = "left"):
        self.safety.check()
        self._move(x, y)
        time.sleep(HOLD)
        self._button(button, True)
        try:
            time.sleep(HOLD)
        finally:
            self._button(button, False)
        time.sleep(self.key_delay)

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left"):
        """Hold the button down from (x1, y1) to (x2, y2), e.g. to box-select units."""
        self.safety.check()
        self._move(x1, y1)
        time.sleep(HOLD)
        self._button(button, True)
        try:
            for i in range(1, DRAG_STEPS + 1):
                self._move(round(x1 + (x2 - x1) * i / DRAG_STEPS),
                           round(y1 + (y2 - y1) * i / DRAG_STEPS))
                time.sleep(0.01)
            time.sleep(HOLD)
        finally:
            self._button(button, False)
        time.sleep(self.key_delay)

    def release_all(self):
        while self._held:
            self._key(self._held.pop(), False)

    def close(self):
        self.release_all()


class SoftwareController(Controller):
    def _key(self, key, down):
        scan, extended, needs_shift = keys.scan_code(key)
        if needs_shift and down:
            win32.send_key(keys.scan_code("shift")[0])
        win32.send_key(scan, extended, up=not down)
        if needs_shift and not down:
            win32.send_key(keys.scan_code("shift")[0], up=True)

    def _move(self, x, y):
        win32.send_mouse_move(x, y)

    def _button(self, button, down):
        win32.send_mouse_button(button, up=not down)


class PicoController(Controller):
    """Speaks the line protocol in firmware/pico/code.py."""
    BUTTONS = {"left": 1, "right": 2, "middle": 4}

    def __init__(self, safety, key_delay, port: str):
        super().__init__(safety, key_delay)
        import serial
        self.serial = serial.Serial(port, 115200, timeout=1)
        self.screen_w, self.screen_h = win32.primary_screen_size()

    def _send(self, line: str):
        self.serial.write((line + "\n").encode())

    def _key(self, key, down):
        self._send(f"{'kd' if down else 'ku'} {keys.pico_name(key)}")

    def _move(self, x, y):
        # The Pico is an absolute mouse spanning the primary monitor, 0..32767 per axis.
        nx, ny = win32.to_absolute(x, y, 0, 0, self.screen_w, self.screen_h, scale=32767)
        self._send(f"mv {nx} {ny}")

    def _button(self, button, down):
        self._send(f"{'md' if down else 'mu'} {self.BUTTONS[button]}")

    def release_all(self):
        super().release_all()
        self._send("ra")

    def close(self):
        self.release_all()
        self.serial.close()


def make_controller(input_cfg: dict, safety: Safety) -> Controller:
    backend = input_cfg["backend"]
    if backend == "software":
        return SoftwareController(safety, input_cfg["key_delay"])
    if backend == "pico":
        return PicoController(safety, input_cfg["key_delay"], input_cfg["pico_port"])
    raise SystemExit(f"Unknown input backend {backend!r}; use 'software' or 'pico'.")
