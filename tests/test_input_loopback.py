import pytest

from aoe2bot import selftest, win32
from aoe2bot.controls import SoftwareController


def test_software_backend_input_reaches_windows():
    # Same coordinate space for GetCursorPos, the virtual screen and the hook's pointer.
    win32.make_dpi_aware()
    try:
        checks = selftest.loopback(SoftwareController(None, 0))
    except OSError as error:  # no interactive desktop (locked screen, service session)
        pytest.skip(f"can't send or watch input here: {error}")
    failed = [check for check in checks if not check.ok]
    assert not failed, failed
    assert len(checks) == len(selftest.LOOPBACK_KEYS) + 2
