"""The handful of Windows APIs the bot needs, called through ctypes (no pywin32)."""
import ctypes
import threading
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def make_dpi_aware() -> None:
    """Use physical pixels everywhere, so window rects, screen captures and clicks agree."""
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor aware v2
    except AttributeError:  # Windows older than 10 (1703)
        ctypes.windll.shcore.SetProcessDpiAwareness(2)


def key_is_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def virtual_screen() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the desktop spanning every monitor."""
    return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))


def primary_screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def cursor_pos() -> tuple[int, int]:
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def to_absolute(x, y, left, top, width, height, scale) -> tuple[int, int]:
    """Map a screen pixel onto the 0..scale range that absolute pointer input uses."""
    nx = round((x - left) * scale / max(width - 1, 1))
    ny = round((y - top) * scale / max(height - 1, 1))
    return min(max(nx, 0), scale), min(max(ny, 0), scale)


# --- finding the game window -------------------------------------------------

def process_name(hwnd) -> str | None:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        return Path(buf.value).name
    finally:
        kernel32.CloseHandle(handle)


class GameWindow:
    """The game's top-level window. Matching on the executable name (not the title)
    means a browser tab called "Age of Empires II ..." can never be mistaken for it."""

    def __init__(self, hwnd: int):
        self.hwnd = hwnd

    @classmethod
    def find(cls, process_names: list[str]) -> "GameWindow | None":
        wanted = {name.lower() for name in process_names}
        found = []

        @WNDENUMPROC
        def visit(hwnd, _):
            try:
                if (user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd)
                        and (process_name(hwnd) or "").lower() in wanted):
                    found.append(hwnd)
                    return False  # stop enumerating
            except Exception:
                pass
            return True

        user32.EnumWindows(visit, 0)
        return cls(found[0]) if found else None

    def exists(self) -> bool:
        return bool(user32.IsWindow(self.hwnd))

    def is_foreground(self) -> bool:
        return user32.GetForegroundWindow() == self.hwnd

    def client_rect(self) -> tuple[int, int, int, int]:
        """(left, top, width, height) of the game's drawable area, in screen pixels."""
        rect = wintypes.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(rect))
        origin = wintypes.POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(origin))
        return origin.x, origin.y, rect.right, rect.bottom


# --- SendInput: synthesising keyboard and mouse events -------------------------

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x0001, 0x0002, 0x0008
MOUSEEVENTF_MOVE, MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_ABSOLUTE = 0x0001, 0x4000, 0x8000
MOUSE_BUTTON_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010),
                      "middle": (0x0020, 0x0040)}

# Rides along in dwExtraInfo on every event the bot sends, so InputProbe can tell the
# bot's own input apart from yours. Games ignore this field.
BOT_MARKER = 0xA0E2B07


def _send(event: INPUT) -> None:
    if user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
        raise ctypes.WinError(ctypes.get_last_error())


def send_key(scan: int, extended: bool = False, up: bool = False) -> None:
    # Scan codes (physical keys) rather than virtual keys: games that read raw
    # keyboard input see these exactly like a real key press.
    flags = (KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if extended else 0)
             | (KEYEVENTF_KEYUP if up else 0))
    _send(INPUT(type=INPUT_KEYBOARD,
                u=_INPUTUNION(ki=KEYBDINPUT(0, scan, flags, 0, BOT_MARKER))))


def send_mouse_move(x: int, y: int) -> None:
    nx, ny = to_absolute(x, y, *virtual_screen(), scale=65535)
    flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    _send(INPUT(type=INPUT_MOUSE,
                u=_INPUTUNION(mi=MOUSEINPUT(nx, ny, 0, flags, 0, BOT_MARKER))))


def send_mouse_button(button: str, up: bool = False) -> None:
    down_flag, up_flag = MOUSE_BUTTON_FLAGS[button]
    flags = up_flag if up else down_flag
    _send(INPUT(type=INPUT_MOUSE,
                u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, flags, 0, BOT_MARKER))))


# --- low-level hooks: watching input on its way into Windows -------------------

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                               wintypes.UINT, wintypes.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM]
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

WH_KEYBOARD_LL, WH_MOUSE_LL, HC_ACTION, WM_QUIT = 13, 14, 0, 0x0012
LLKHF_EXTENDED, LLKHF_INJECTED, LLKHF_UP = 0x01, 0x10, 0x80
LLMHF_INJECTED = 0x01
MOUSE_MESSAGES = {0x0200: ("move", None),
                  0x0201: ("down", "left"), 0x0202: ("up", "left"),
                  0x0204: ("down", "right"), 0x0205: ("up", "right"),
                  0x0207: ("down", "middle"), 0x0208: ("up", "middle")}


@dataclass(frozen=True)
class ProbedEvent:
    device: str                  # "key" or "mouse"
    action: str                  # "down", "up" or "move"
    injected: bool               # Windows flags input that came from SendInput, not a device
    scan: int = 0                # keys only
    extended: bool = False       # keys only
    button: str | None = None    # mouse buttons only
    pt: tuple[int, int] | None = None  # mouse only: where Windows puts the pointer


class InputProbe:
    """Catches the bot's own input on its way into Windows, before any window sees it.

    Inside `with InputProbe() as probe:` every event the bot sends (tagged with
    BOT_MARKER) is recorded in probe.events and then dropped, so a self-test can press
    keys and click without typing into whatever has focus. Your own typing and mouse
    movement pass straight through.
    """

    def __init__(self):
        self.events: list[ProbedEvent] = []
        self._arrived = threading.Condition()
        self._ready = threading.Event()
        self._error: OSError | None = None
        self._thread_id = 0
        # Keep references, or the callbacks get garbage-collected while still installed.
        self._key_proc = HOOKPROC(self._on_key)
        self._mouse_proc = HOOKPROC(self._on_mouse)

    def __enter__(self) -> "InputProbe":
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(5):
            raise OSError("input hook thread didn't start")
        if self._error is not None:
            raise self._error
        return self

    def __exit__(self, *exc) -> None:
        user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self._thread.join(5)

    def wait_for(self, count: int, timeout: float = 2.0) -> list[ProbedEvent]:
        """Wait until `count` events have arrived (or the timeout passes); return them all."""
        with self._arrived:
            self._arrived.wait_for(lambda: len(self.events) >= count, timeout)
            return list(self.events)

    def _run(self) -> None:
        # Low-level hooks are called through the installing thread's message loop,
        # so this thread installs them and then pumps messages until WM_QUIT.
        self._thread_id = kernel32.GetCurrentThreadId()
        module = kernel32.GetModuleHandleW(None)
        hooks = []
        for kind, proc in ((WH_KEYBOARD_LL, self._key_proc), (WH_MOUSE_LL, self._mouse_proc)):
            hook = user32.SetWindowsHookExW(kind, proc, module, 0)
            if not hook:
                self._error = ctypes.WinError(ctypes.get_last_error())
                break
            hooks.append(hook)
        msg = wintypes.MSG()
        try:
            if self._error is None:
                # Create this thread's message queue before __exit__ can post WM_QUIT to it.
                user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
                self._ready.set()
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    pass
        finally:
            for hook in hooks:
                user32.UnhookWindowsHookEx(hook)
            self._ready.set()

    def _record(self, event: ProbedEvent) -> None:
        with self._arrived:
            self.events.append(event)
            self._arrived.notify_all()

    def _on_key(self, code, wparam, lparam):
        if code == HC_ACTION:
            info = KBDLLHOOKSTRUCT.from_address(lparam)
            if info.dwExtraInfo == BOT_MARKER:
                self._record(ProbedEvent(
                    "key", "up" if info.flags & LLKHF_UP else "down",
                    injected=bool(info.flags & LLKHF_INJECTED),
                    scan=info.scanCode, extended=bool(info.flags & LLKHF_EXTENDED)))
                return 1  # swallow it
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _on_mouse(self, code, wparam, lparam):
        if code == HC_ACTION and wparam in MOUSE_MESSAGES:
            info = MSLLHOOKSTRUCT.from_address(lparam)
            if info.dwExtraInfo == BOT_MARKER:
                action, button = MOUSE_MESSAGES[wparam]
                self._record(ProbedEvent(
                    "mouse", action, injected=bool(info.flags & LLMHF_INJECTED),
                    button=button, pt=(info.pt.x, info.pt.y)))
                return 1
        return user32.CallNextHookEx(None, code, wparam, lparam)
