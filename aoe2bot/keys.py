"""Key names used in config.toml, and how each input backend spells them.

A hotkey is written like "h", ".", "f12" or "ctrl+5": optional modifiers, then one
key, joined with "+".
"""
from functools import lru_cache

from .win32 import user32

MODIFIERS = ("ctrl", "shift", "alt")

# Windows virtual-key codes for keys that aren't a single printable character.
NAMED_VK = {
    "ctrl": 0xA2, "shift": 0xA0, "alt": 0xA4,
    "esc": 0x1B, "enter": 0x0D, "space": 0x20, "tab": 0x09, "backspace": 0x08,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}
# These share scan codes with numpad keys; the "extended" flag picks the real key.
EXTENDED = {"insert", "delete", "home", "end", "pageup", "pagedown", "left", "up", "right", "down"}
ALIASES = {"control": "ctrl", "escape": "esc", "return": "enter", "del": "delete"}

# adafruit_hid Keycode attribute names, for the Pico backend.
PICO_NAMES = {
    ".": "PERIOD", ",": "COMMA", "/": "FORWARD_SLASH", ";": "SEMICOLON", "'": "QUOTE",
    "[": "LEFT_BRACKET", "]": "RIGHT_BRACKET", "-": "MINUS", "=": "EQUALS",
    "`": "GRAVE_ACCENT", "\\": "BACKSLASH",
    "0": "ZERO", "1": "ONE", "2": "TWO", "3": "THREE", "4": "FOUR",
    "5": "FIVE", "6": "SIX", "7": "SEVEN", "8": "EIGHT", "9": "NINE",
    "ctrl": "LEFT_CONTROL", "shift": "LEFT_SHIFT", "alt": "LEFT_ALT",
    "esc": "ESCAPE", "enter": "ENTER", "space": "SPACEBAR", "tab": "TAB",
    "backspace": "BACKSPACE", "insert": "INSERT", "delete": "DELETE", "home": "HOME",
    "end": "END", "pageup": "PAGE_UP", "pagedown": "PAGE_DOWN",
    "left": "LEFT_ARROW", "up": "UP_ARROW", "right": "RIGHT_ARROW", "down": "DOWN_ARROW",
}


def normalize(key: str) -> str:
    key = ALIASES.get(key.strip().lower(), key.strip().lower())
    if len(key) != 1 and key not in NAMED_VK:
        raise ValueError(f"unknown key {key!r}")
    return key


def parse_chord(hotkey: str) -> tuple[list[str], str]:
    """'ctrl+5' -> (['ctrl'], '5')"""
    *mods, key = [normalize(part) for part in hotkey.split("+")]
    for mod in mods:
        if mod not in MODIFIERS:
            raise ValueError(f"{mod!r} in {hotkey!r} isn't a modifier (ctrl, shift or alt)")
    return mods, key


def virtual_key(key: str) -> tuple[int, bool]:
    """(virtual-key code, needs shift) on the current keyboard layout."""
    if key in NAMED_VK:
        return NAMED_VK[key], False
    result = user32.VkKeyScanW(key)
    if result == -1:
        raise ValueError(f"{key!r} isn't on the current keyboard layout")
    return result & 0xFF, bool(result & 0x100)


@lru_cache
def scan_code(key: str) -> tuple[int, bool, bool]:
    """(scan code, extended, needs shift) for SendInput."""
    vk, needs_shift = virtual_key(key)
    return user32.MapVirtualKeyW(vk, 0), key in EXTENDED, needs_shift


def pico_name(key: str) -> str:
    if len(key) == 1 and key.isalpha():
        return key.upper()
    if key.startswith("f") and key[1:].isdigit():
        return key.upper()
    try:
        return PICO_NAMES[key]
    except KeyError:
        raise ValueError(f"no Pico keycode for {key!r}") from None
