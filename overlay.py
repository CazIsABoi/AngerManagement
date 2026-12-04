"""A small always-on-top rage meter to keep on top of a game (borderless/windowed) or capture in OBS."""

from __future__ import annotations

import sys
import tkinter as tk

W, H = 250, 78
BG, PANEL, FG, DIM = "#1e1f24", "#2a2c33", "#e8e8ea", "#9a9ca5"
GREEN, YELLOW, RED = "#3ecf6e", "#f2c94c", "#eb5757"
FLASH = "#5a1a1e"


def _mix(a: str, b: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def _color(score: float) -> str:
    return _mix(GREEN, YELLOW, score / 50) if score < 50 else _mix(YELLOW, RED, (score - 50) / 40)


class Overlay(tk.Toplevel):
    """Drag it with the left mouse button; right-click for a menu. When locked, clicks go through it."""

    def __init__(self, root: tk.Misc, pos: str, on_moved, on_menu_lock, on_menu_hide):
        super().__init__(root)
        self.title("Anger Management overlay")
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        try:
            self.attributes("-alpha", 0.88)
        except tk.TclError:
            pass
        self.configure(bg=BG)
        self.on_moved = on_moved
        self.c = tk.Canvas(self, width=W, height=H, bg=BG, highlightthickness=1, highlightbackground="#3a3d46")
        self.c.pack()
        self._status = self.c.create_text(10, 13, anchor="w", fill=FG, font=("Segoe UI", 11, "bold"), text="Not listening")
        self._score = self.c.create_text(W - 10, 13, anchor="e", fill=FG, font=("Segoe UI", 11, "bold"), text="")
        self.c.create_rectangle(10, 28, W - 10, 44, fill=PANEL, outline="")
        self._bar = self.c.create_rectangle(10, 28, 10, 44, fill=GREEN, outline="")
        self._thr = self.c.create_line(0, 25, 0, 47, fill=FG, width=2)
        self._info = self.c.create_text(10, 62, anchor="w", fill=DIM, font=("Segoe UI", 9), text="")
        self._drag = None
        self.locked = False
        for w in (self, self.c):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._do_drag)
            w.bind("<ButtonRelease-1>", self._end_drag)
            w.bind("<Button-3>", self._menu_popup)
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Lock in place (clicks go through)", command=on_menu_lock)
        self.menu.add_command(label="Hide overlay", command=on_menu_hide)
        self._place(pos)
        self._topmost_tick()

    def _place(self, pos: str) -> None:
        try:
            x, y = (int(v) for v in pos.split(","))
        except Exception:
            x, y = self.winfo_screenwidth() - W - 30, 30
        x = max(0, min(self.winfo_screenwidth() - 40, x))
        y = max(0, min(self.winfo_screenheight() - 40, y))
        self.geometry(f"{W + 2}x{H + 2}+{x}+{y}")

    def _start_drag(self, e) -> None:
        self._drag = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _do_drag(self, e) -> None:
        if self._drag:
            self.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _end_drag(self, e) -> None:
        if self._drag:
            self._drag = None
            self.on_moved(f"{self.winfo_x()},{self.winfo_y()}")

    def _menu_popup(self, e) -> None:
        self.menu.tk_popup(e.x_root, e.y_root)

    def _topmost_tick(self) -> None:
        """Games sometimes push it down; put it back on top every couple of seconds (doesn't take focus)."""
        try:
            self.attributes("-topmost", True)
            self.after(2000, self._topmost_tick)
        except tk.TclError:
            pass

    def set_locked(self, locked: bool) -> None:
        """Locked: mouse clicks pass through to the game underneath (Windows only)."""
        self.locked = locked
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.winfo_id()) or self.winfo_id()
            GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = -20, 0x80000, 0x20, 0x80
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_LAYERED | WS_EX_TOOLWINDOW
            style = (style | WS_EX_TRANSPARENT) if locked else (style & ~WS_EX_TRANSPARENT)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        except Exception:
            pass

    def show(self, status: str, score: float | None, thr: float, alarming: bool, flash: bool, info: str,
             status_color: str = FG) -> None:
        c = self.c
        bg = FLASH if flash else BG
        if c.cget("bg") != bg:
            c.configure(bg=bg)
            self.configure(bg=bg)
        c.itemconfigure(self._status, text=status, fill=status_color)
        x0, x1 = 10, W - 10
        if score is None:
            c.itemconfigure(self._score, text="")
            c.coords(self._bar, x0, 28, x0, 44)
        else:
            c.itemconfigure(self._score, text=f"{score:.0f}", fill=_color(score))
            c.coords(self._bar, x0, 28, x0 + (x1 - x0) * score / 100, 44)
            c.itemconfigure(self._bar, fill=_color(score))
        tx = x0 + (x1 - x0) * thr / 100
        c.coords(self._thr, tx, 25, tx, 47)
        c.itemconfigure(self._info, text=info)
