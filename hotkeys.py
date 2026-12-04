"""Global hotkeys (work while another app, like a game, has focus) via Windows RegisterHotKey."""

from __future__ import annotations

import sys
import threading

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

MODIFIERS = {
    "ctrl+alt": MOD_CONTROL | MOD_ALT,
    "ctrl+shift": MOD_CONTROL | MOD_SHIFT,
    "alt+shift": MOD_ALT | MOD_SHIFT,
    "ctrl+alt+shift": MOD_CONTROL | MOD_ALT | MOD_SHIFT,
}
MODIFIER_LABELS = {"ctrl+alt": "Ctrl+Alt", "ctrl+shift": "Ctrl+Shift", "alt+shift": "Alt+Shift",
                   "ctrl+alt+shift": "Ctrl+Alt+Shift"}


def digit_keys(slot: int) -> list[int]:
    """Virtual-key codes for a slot 0..9: the number row and the numpad."""
    return [0x30 + slot, 0x60 + slot]


class HotkeyThread(threading.Thread):
    """Registers hotkeys on its own thread and calls callback(hotkey_id) from it when one is pressed.

    keys: {hotkey_id: (modifiers, virtual_key)}. After start(), `failed` lists ids that another
    program already uses."""

    def __init__(self, keys: dict[int, tuple[int, int]], callback, log=None):
        super().__init__(daemon=True, name="hotkeys")
        self.keys = keys
        self.callback = callback
        self.log = log
        self.failed: list[int] = []
        self.ready = threading.Event()
        self._tid = 0

    def run(self) -> None:
        if sys.platform != "win32":
            self.failed = list(self.keys)
            self.ready.set()
            return
        import ctypes
        from ctypes import wintypes as wt
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
        user32.GetMessageW.restype = wt.BOOL
        user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
        user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
        user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
        msg = wt.MSG()
        registered = []
        try:
            self._tid = kernel32.GetCurrentThreadId()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)     # create this thread's message queue
            for hid, (mods, vk) in self.keys.items():
                if user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
                    registered.append(hid)
                else:
                    self.failed.append(hid)
        finally:
            self.ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    try:
                        self.callback(int(msg.wParam))
                    except Exception:
                        if self.log:
                            self.log.exception("Hotkey action failed")
        finally:
            for hid in registered:
                user32.UnregisterHotKey(None, hid)

    def stop(self) -> None:
        if sys.platform != "win32" or not self.is_alive():
            return
        self.ready.wait(2)
        if self._tid:
            import ctypes
            from ctypes import wintypes as wt
            post = ctypes.windll.user32.PostThreadMessageW
            post.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
            post(self._tid, WM_QUIT, 0, 0)
        self.join(timeout=2)
