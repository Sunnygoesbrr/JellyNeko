"""Keeps small windows on the same monitor as the window they belong to.

Tkinter only knows the size of the main monitor. A monitor to the left of it or above it has negative coordinates.
"""

import ctypes
import tkinter as tk
from ctypes import wintypes


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


_user32 = ctypes.WinDLL("user32")
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo)]


def work_area(widget: tk.Misc) -> tuple[int, int, int, int]:
    """Left, top, right and bottom of the monitor that shows `widget`, without the taskbar."""
    info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
    monitor = _user32.MonitorFromWindow(widget.winfo_toplevel().winfo_id(), 2)   # 2 = the nearest one
    if not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()
    return info.work.left, info.work.top, info.work.right, info.work.bottom


def place(window: tk.Toplevel, x: int, y: int, near: tk.Misc, size: tuple[int, int] | None = None) -> None:
    """Move `window` to x, y, but keep it completely on the monitor that shows `near`."""
    left, top, right, bottom = work_area(near)
    width, height = size or (window.winfo_reqwidth(), window.winfo_reqheight())
    x = max(left, min(x, right - width - 8))
    y = max(top, min(y, bottom - height - 8))
    window.geometry(f"+{x}+{y}")   # "+-300" is how Tk writes a position left of the main monitor
