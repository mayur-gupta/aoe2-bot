import ctypes

import pytest

from aoe2bot import keys, win32


def test_parse_chord():
    assert keys.parse_chord("h") == ([], "h")
    assert keys.parse_chord("H") == ([], "h")
    assert keys.parse_chord("ctrl+5") == (["ctrl"], "5")
    assert keys.parse_chord("Control+Shift+F1") == (["ctrl", "shift"], "f1")
    assert keys.parse_chord("escape") == ([], "esc")


@pytest.mark.parametrize("bad", ["ctrl+", "banana", "h+5", ""])
def test_parse_chord_rejects_bad_hotkeys(bad):
    with pytest.raises(ValueError):
        keys.parse_chord(bad)


def test_scan_codes():
    scan, extended, shift = keys.scan_code("h")
    assert scan == 0x23 and not extended and not shift   # H is scan code 0x23 on every layout
    assert keys.scan_code("left")[1] is True              # arrows need the extended flag
    assert keys.scan_code("ctrl")[0] == 0x1D
    assert keys.scan_code("f12")[0] == 0x58


def test_pico_names():
    assert keys.pico_name("h") == "H"
    assert keys.pico_name(".") == "PERIOD"
    assert keys.pico_name("5") == "FIVE"
    assert keys.pico_name("ctrl") == "LEFT_CONTROL"
    assert keys.pico_name("f12") == "F12"
    with pytest.raises(ValueError):
        keys.pico_name("?")


def test_input_struct_matches_windows_layout():
    assert ctypes.sizeof(win32.INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


def test_to_absolute():
    assert win32.to_absolute(0, 0, 0, 0, 1920, 1080, 65535) == (0, 0)
    assert win32.to_absolute(1919, 1079, 0, 0, 1920, 1080, 65535) == (65535, 65535)
    assert win32.to_absolute(960, 540, 0, 0, 1920, 1080, 32767)[0] == pytest.approx(16392, abs=2)
    # monitors left of the primary have negative coordinates
    assert win32.to_absolute(-1920, 0, -1920, 0, 3840, 1080, 65535) == (0, 0)
    assert win32.to_absolute(99999, -5, 0, 0, 1920, 1080, 65535) == (65535, 0)


def test_find_game_window_returns_none_when_not_running():
    assert win32.GameWindow.find(["definitely-not-a-game.exe"]) is None
