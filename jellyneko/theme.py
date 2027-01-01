"""Dark Mode: Farben, ttk-Stile, dunkle Titelleiste und dunkles Tray-Menü.

Bewusst ohne Zusatz-Bibliothek – nur das eingebaute ttk-Theme "clam", umgefärbt.
Farbe ändern? Einfach unten in C anpassen, alle Fenster-Teile holen sich die Werte von hier.
"""

import ctypes
import tkinter as tk
from tkinter import ttk

# Muted blue-violet palette; readable without a saturated accent everywhere.
C = {
    "bg": "#1e2029",
    "panel": "#292d3a",
    "raised": "#3b4052",
    "hover": "#4a5065",
    "field": "#151720",
    "line": "#454a5d",
    "text": "#dce0ec",
    "bright": "#f4f5fa",
    "muted": "#abb1c3",
    "dim": "#9298ad",
    "accent": "#7883bd",
    "green": "#23a55a",
    "red": "#f23f43",
    "red_bg": "#3b2326",
    "red_text": "#fa777c",
    "amber": "#f0b232",
}
FONT = ("Segoe UI", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_BOLD = ("Segoe UI Semibold", 10)
FONT_TITLE = ("Segoe UI Semibold", 12)
FONT_EMOJI = ("Segoe UI Emoji", 10)     # Zeilen mit Emojis (🎬 📺 🎞️) – sonst zeigt Tk Kästchen
FONT_MONO = ("Consolas", 9)


def state_color(ok: bool | None) -> str:
    """True = grün, False = rot, None = grau (aus / unbekannt)."""
    return {True: C["green"], False: C["red"]}.get(ok, C["dim"])


def apply(root: tk.Tk) -> None:
    root.configure(bg=C["bg"])
    root.option_add("*Font", FONT)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=C["bg"], foreground=C["text"], fieldbackground=C["field"],
                    bordercolor=C["line"], lightcolor=C["bg"], darkcolor=C["bg"], font=FONT,
                    troughcolor=C["bg"], focuscolor=C["accent"])
    style.configure("TFrame", background=C["bg"])
    style.configure("Panel.TFrame", background=C["panel"])
    style.configure("TLabel", background=C["bg"], foreground=C["text"])
    style.configure("Panel.TLabel", background=C["panel"])
    style.configure("Muted.TLabel", foreground=C["muted"], font=FONT_SMALL)
    style.configure("PanelMuted.TLabel", background=C["panel"], foreground=C["muted"], font=FONT_SMALL)
    style.configure("Section.TLabel", foreground=C["dim"], font=("Segoe UI", 8))
    style.configure("Title.TLabel", foreground=C["bright"], font=FONT_TITLE)

    style.configure("TButton", background=C["panel"], foreground=C["text"], borderwidth=0, padding=(10, 4))
    style.map("TButton", background=[("disabled", C["bg"]), ("active", C["raised"])],
              foreground=[("disabled", C["dim"])])
    style.configure("Accent.TButton", background=C["accent"], foreground="#ffffff")
    style.map("Accent.TButton", background=[("active", "#6873aa")])
    style.configure("Danger.TButton", background="#a8383c", foreground="#ffffff")
    style.map("Danger.TButton", background=[("active", "#c2454a")])
    # Buttons IN Karten: eine Stufe heller als die Karte, sonst sehen sie aus wie normaler Text
    style.configure("Panel.TButton", background=C["raised"], foreground=C["text"])
    style.map("Panel.TButton", background=[("disabled", C["panel"]), ("active", C["hover"])],
              foreground=[("disabled", C["dim"])])
    style.configure("Tab.TButton", background=C["panel"], foreground=C["muted"], padding=(10, 3))
    style.configure("TabOn.TButton", background=C["raised"], foreground=C["bright"], padding=(10, 3))
    style.map("Tab.TButton", background=[("active", C["raised"])])
    style.configure("Nav.TButton", background=C["bg"], foreground=C["muted"], anchor="w", padding=(8, 4))
    style.configure("NavOn.TButton", background=C["raised"], foreground=C["bright"], anchor="w", padding=(8, 4))
    style.map("Nav.TButton", background=[("active", C["panel"])])
    style.configure("Icon.TButton", background=C["panel"], padding=(4, 1))

    style.configure("TEntry", fieldbackground=C["bg"], foreground=C["text"], insertcolor=C["text"],
                    bordercolor=C["line"], lightcolor=C["line"], darkcolor=C["line"], padding=4)
    style.map("TEntry", bordercolor=[("focus", C["accent"])], lightcolor=[("focus", C["accent"])])
    style.configure("TCheckbutton", background=C["bg"], foreground=C["text"], indicatorbackground=C["field"],
                    indicatorforeground="#ffffff", upperbordercolor=C["line"], lowerbordercolor=C["line"])
    style.map("TCheckbutton", background=[("active", C["bg"])],
              indicatorbackground=[("selected", C["accent"]), ("", C["field"])])
    style.configure("Panel.TCheckbutton", background=C["panel"])
    style.map("Panel.TCheckbutton", background=[("active", C["panel"])])

    # Row highlighted while its help mark is hovered
    style.configure("Hot.TCheckbutton", background=C["raised"])
    style.map("Hot.TCheckbutton", background=[("active", C["raised"])])

    # Zahlenfeld und Auswahlliste (Einstellungen → Verhalten)
    field = dict(fieldbackground=C["field"], foreground=C["text"], background=C["raised"], arrowcolor=C["muted"],
                 bordercolor=C["line"], lightcolor=C["field"], darkcolor=C["field"], insertcolor=C["text"],
                 selectbackground=C["accent"], selectforeground="#ffffff", padding=(6, 3))
    style.configure("TSpinbox", **field)
    style.map("TSpinbox", bordercolor=[("focus", C["accent"])], background=[("active", C["hover"])],
              arrowcolor=[("active", C["bright"])])
    style.configure("TCombobox", **field)
    style.map("TCombobox", fieldbackground=[("disabled", C["panel"]), ("readonly", C["field"])],
              foreground=[("disabled", C["dim"]), ("readonly", C["text"])],
              selectbackground=[("readonly", C["field"])], selectforeground=[("readonly", C["text"])],
              bordercolor=[("focus", C["accent"])], background=[("active", C["hover"])],
              arrowcolor=[("disabled", C["line"]), ("active", C["bright"])])
    # Aufgeklappte Liste der Auswahl (ist ein klassisches Tk-Listbox-Fenster, kein ttk)
    root.option_add("*TCombobox*Listbox.background", C["field"])
    root.option_add("*TCombobox*Listbox.foreground", C["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", C["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", FONT_EMOJI)
    root.option_add("*TCombobox*Listbox.borderWidth", 0)
    style.configure("Link.TButton", background=C["panel"], foreground=C["accent"], padding=(4, 0), font=FONT_SMALL)
    style.map("Link.TButton", background=[("active", C["panel"])], foreground=[("active", C["bright"])])
    style.configure("Vertical.TScrollbar", background=C["panel"], troughcolor=C["field"], bordercolor=C["field"],
                    arrowcolor=C["muted"], lightcolor=C["panel"], darkcolor=C["panel"], gripcount=0)
    style.map("Vertical.TScrollbar", background=[("pressed", C["raised"]), ("active", C["raised"]), ("", C["panel"])],
              arrowcolor=[("disabled", C["dim"]), ("", C["muted"])])


# ---------- Windows-Extras (schlagen sie fehl, bleibt es einfach hell – kein Absturz) ----------

def dark_titlebar(root: tk.Tk) -> None:
    """Dunkle Titelleiste (Windows 10 2004+ / 11)."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attribute in (20, 19):   # DWMWA_USE_IMMERSIVE_DARK_MODE (neu, alt)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except (AttributeError, OSError):
        pass


def dark_menus() -> None:
    """Dunkle Kontextmenüs (Tray-Rechtsklick). Muss VOR dem Tray-Symbol aufgerufen werden.

    Nutzt die (undokumentierten, aber seit Jahren stabilen) Funktionen 135/136 aus uxtheme.dll,
    die auch der Windows-Explorer verwendet.
    """
    try:
        uxtheme = ctypes.WinDLL("uxtheme")
        set_preferred_app_mode = uxtheme[135]
        set_preferred_app_mode.argtypes = [ctypes.c_int]
        set_preferred_app_mode(2)    # 2 = ForceDark
        uxtheme[136]()               # FlushMenuThemes
    except (AttributeError, OSError):
        pass
