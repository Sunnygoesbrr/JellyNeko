"""Tests für JellyNeko. Laufen automatisch bei jedem build.py – oder von Hand im source-Ordner:

    .venv\\Scripts\\python.exe -m unittest

Kein Test braucht Jellyfin, Discord oder Internet: alles wird nachgebaut. Deine config.toml,
credentials.dat und der Cache werden nie verändert (die Tests arbeiten mit Kopien im Temp-Ordner).
"""

import ctypes
import logging
import tkinter as tk
from ctypes import wintypes

# Warnungen aus dem Programm (z. B. "Server antwortet nicht" im Aussetzer-Test) nicht in die Ausgabe kippen
logging.getLogger("jellyneko").addHandler(logging.NullHandler())


def second_screen() -> tuple[int, int] | None:
    """Top left corner of a monitor that is not the main one (the main one contains 0, 0)."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def add(_monitor, _dc, rect, _data):
        if (rect.contents.left, rect.contents.top) != (0, 0):
            found.append((rect.contents.left, rect.contents.top))
        return True

    ctypes.windll.user32.EnumDisplayMonitors(None, None, add, 0)
    return found[0] if found else None


def _open_on_second_screen() -> None:
    """Test windows must not cover the monitor somebody is working on."""
    original = tk.Tk.__init__

    def start(self, *args, **kwargs):
        original(self, *args, **kwargs)
        if corner := second_screen():
            self.geometry(f"+{corner[0] + 60}+{corner[1] + 60}")

    tk.Tk.__init__ = start


_open_on_second_screen()
