"""Das Fenster (Klick aufs Tray-Symbol): Status, Zuordnung, Einstellungen, Protokoll. X versteckt es nur im Tray.

Dark Mode – Farben & Schriften kommen aus theme.py. Bewusst schlicht (nur tkinter, keine Bilder
aus dem Netz) und sparsam: aktualisiert wird nur, solange das Fenster offen ist, und nur die
Seite, die man gerade sieht.

Erweitern:
  - neue Seite oben (wie „Protokoll“):            in PAGES eintragen + _build_<name>-Methode
  - neuer Bereich in den Einstellungen:           in SETTINGS eintragen + _build_<name>-Methode
  - neuer Dienst mit Zugangsdaten:                credentials.py (FIELDS/GROUP_INFO) + apitest.py –
                                                  das Fenster baut die Zeile dann von selbst
  - neuer Schalter unter „Verhalten“/„Meldungen“: options.py (OPTIONS) – baut sich auch von selbst
  - neue Status-Kachel:                           in _services() eine Zeile ergänzen
"""

import os
import re
import threading
import time
import calendar
import json
from datetime import datetime
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageOps, ImageTk

import requests

from . import arten, autostart, backup, dialogs, prefs, screen, status_icons, theme
from .apitest import run_all
from .config import APP_DIR, CACHE_DIR, CONFIG_PATH, LOG_PATH, MISSING_LOG_PATH
from .emoji_editor import EmojiEditor
from .credentials import DISCORD_APPLICATION_ID, FIELDS, GROUP_INFO
from .media import tmdb_poster
from .jellyfin import JellyfinClient
from .icon import draw_icon
from .options import OPTIONS, Option
from .problems import PROBLEM
from .setup_wizard import SetupWizard
from .server_url import normalize_server_url
from .template import ENGLISH_PLACEHOLDERS, EmojiSet, english_template_text, render_line
from .theme import C, FONT, FONT_BOLD, FONT_EMOJI, FONT_MONO, FONT_SMALL
from .updates import DOWNLOAD_URL, VERSION, daily_time, newer_version

PAGES = (("status", "Status"), ("zuordnung", "Problems"),
         ("einstellungen", "Settings"), ("protokoll", "Log"))
SETTINGS = (("allgemein", "General"), ("credentials", "Connections"),
            ("bibliotheken", "Libraries"), ("media_types", "Discord display"),
            ("verhalten", "Playback"), ("meldungen", "Notifications"),
            ("reset", "Reset & backups"), ("sources", "Data & sources"))
LIBRARY_KINDS = {"tvshows": "TV shows", "movies": "Movies", "music": "Music", "musicvideos": "Music videos",
                 "homevideos": "Home videos", "boxsets": "Collections", "books": "Books", "mixed": "Mixed"}
RECENT_LINES = 12            # so viele Einträge zeigt „Letzte Meldungen“ auf der Status-Seite
PENDING = "Not connected yet"
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)  (\w+)\s+(.*)$", re.DOTALL)
LEVEL_COLORS = {"WARNING": "amber", "ERROR": "red", "CRITICAL": "red"}


# ---------- kleine Bausteine ----------

def label(parent, text="", fg="text", bg="bg", font=FONT, **kw) -> tk.Label:
    return tk.Label(parent, text=text, fg=C[fg], bg=C[bg], font=font,
                    anchor=kw.pop("anchor", "w"), justify=kw.pop("justify", "left"), **kw)


def card(parent, title: str | None = None) -> tk.Frame:
    """Dunkle Karte, optional mit kleiner Überschrift."""
    frame = tk.Frame(parent, bg=C["panel"], padx=12, pady=10)
    if title:
        label(frame, title.upper(), fg="dim", bg="panel", font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(0, 4))
    return frame


def _set_highlight(widget: tk.Widget, on: bool) -> None:
    """Tint a setting row (labels, frames and check boxes); input fields keep their own colour."""
    if isinstance(widget, ttk.Checkbutton):
        widget.configure(style="Hot.TCheckbutton" if on else "Panel.TCheckbutton")
    elif isinstance(widget, (tk.Frame, tk.Label)) and not isinstance(widget, ttk.Widget):
        widget.configure(bg=C["raised" if on else "panel"])
        if getattr(widget, "_help_row", False):
            widget.configure(highlightbackground=C["accent" if on else "panel"])
    for child in widget.winfo_children():
        if not isinstance(child, tk.Toplevel):
            _set_highlight(child, on)


def help_button(parent, title: str, explanation: str, targets: list[tk.Widget] | None = None) -> tk.Label:
    """Round help mark. Hovering explains the setting and highlights the rows in `targets`."""
    badge = tk.Label(parent, image=status_icons.photo(parent, "help", 20), bg=C["panel"], cursor="question_arrow",
                     borderwidth=0)
    popup = None

    def hide(_event=None) -> None:
        nonlocal popup
        if popup is not None:
            popup.destroy()
            popup = None
            if _event is None or _event.type != tk.EventType.Destroy:
                badge.configure(image=status_icons.photo(badge, "help", 20))
                for row in targets or ():
                    _set_highlight(row, False)

    def show(_event=None) -> None:
        nonlocal popup
        if popup is not None:
            return
        badge.configure(image=status_icons.photo(badge, "help_active", 20))
        for row in targets or ():
            _set_highlight(row, True)
        popup = tk.Toplevel(badge)
        popup.withdraw()   # show it only at its final place
        popup.wm_overrideredirect(True)
        popup.attributes("-topmost", True)
        popup.configure(bg=C["accent"], padx=1, pady=1)
        body = tk.Frame(popup, bg=C["field"], padx=12, pady=9)
        body.pack()
        label(body, title, fg="bright", bg="field", font=FONT_BOLD).pack(fill="x", pady=(0, 3))
        label(body, explanation, bg="field", wraplength=320).pack(fill="x")
        popup.update_idletasks()
        # Below the mark and right-aligned, so the highlighted setting stays visible.
        x = badge.winfo_rootx() + badge.winfo_width() - popup.winfo_reqwidth()
        y = badge.winfo_rooty() + badge.winfo_height() + 8
        if y + popup.winfo_reqheight() > screen.work_area(badge)[3] - 8:
            y = badge.winfo_rooty() - popup.winfo_reqheight() - 8
        screen.place(popup, x, y, near=badge)
        popup.deiconify()

    badge.bind("<Enter>", show)
    badge.bind("<Leave>", hide)
    badge.bind("<Destroy>", hide)
    badge._help_show = show
    badge._help_hide = hide
    return badge


def hover_text(widget: tk.Widget, get_text) -> None:
    """Show the actual Discord hover text beside a preview element."""
    popup = None

    def hide(_event=None) -> None:
        nonlocal popup
        if popup is not None:
            popup.destroy()
            popup = None

    def show(_event=None) -> None:
        nonlocal popup
        message = get_text()
        if popup is not None or not message:
            return
        popup = tk.Toplevel(widget)
        popup.withdraw()   # show it only at its final place
        popup.wm_overrideredirect(True)
        popup.configure(bg=C["accent"], padx=1, pady=1)
        label(popup, message, bg="panel", padx=9, pady=7, wraplength=320).pack()
        popup.update_idletasks()
        screen.place(popup, widget.winfo_rootx() + widget.winfo_width() + 8, widget.winfo_rooty(), near=widget)
        popup.deiconify()

    widget.bind("<Enter>", show, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<Destroy>", hide, add="+")
    widget._hover_show = show
    widget._hover_hide = hide


def original_cover_url(image_url: str | None) -> str | None:
    """The uncropped poster behind a square cover, to display it locally."""
    if not image_url:
        return None
    try:
        parsed = urlsplit(image_url)
        hostname = parsed.hostname
    except ValueError:
        return image_url
    if hostname not in ("wsrv.nl", "www.wsrv.nl"):
        return tmdb_poster(image_url) or image_url
    original = parse_qs(parsed.query).get("url", [None])[0]
    return original if original and original.startswith(("http://", "https://")) else image_url


def log_view(parent, height: int, wrap: str) -> tk.Text:
    text = tk.Text(parent, height=height, wrap=wrap, font=FONT_MONO, bg=C["field"], fg=C["text"], relief="flat",
                   borderwidth=0, padx=8, pady=6, highlightthickness=0, insertbackground=C["text"], cursor="arrow")
    for level, color in LEVEL_COLORS.items():
        text.tag_configure(level, foreground=C[color])
    text.tag_configure("time", foreground=C["dim"])
    text.configure(state="disabled")
    return text


def short(text: str, limit: int = 40) -> str:
    """Kurzform für Kacheln: "verbunden (http://…)" -> "verbunden", lange Fehler gekürzt."""
    text = text.split(" (")[0] if text.startswith("Connected") else text
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clock_time(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


class StatusWindow:
    def __init__(self, root: tk.Tk, worker, log_lines, on_toggle_sharing, on_toggle_autostart,
                 on_test_alert=lambda: None, on_restart=lambda: None, on_quit=lambda: None) -> None:
        self.root = root
        self.worker = worker
        self.problems = worker.problems     # Zuordnungs-Meldungen (problems.ProblemStore)
        self.on_test_alert = on_test_alert
        self.on_restart = on_restart
        self._problems_drawn = -1           # Stand (version) beim letzten Zeichnen der Seite „Zuordnung“
        self.config = worker.config
        self.log_lines = log_lines          # MemoryLog mit den letzten Log-Zeilen
        self.on_toggle_sharing = on_toggle_sharing
        self.on_toggle_autostart = on_toggle_autostart
        self.on_quit = on_quit
        self.page = ""
        self.section = ""
        self.wizard: SetupWizard | None = None
        self.update_version: str | None = None   # from app.py: newer version, "" = up to date, None = not known
        self.on_check_updates = lambda: None
        self.on_update_time = lambda: None
        self._job = None                    # geplanter _refresh (nur solange sichtbar)
        self._drawn: dict = {}              # Text-Widget -> Log-Zähler beim letzten Zeichnen
        self._tests: dict[str, tuple[bool | None, str]] = {}   # letzte Ergebnisse von „Testen“

        theme.apply(root)
        root.title("JellyNeko")
        root.minsize(660, 540)
        self._icon = ImageTk.PhotoImage(draw_icon(64))
        root.iconphoto(True, self._icon)
        root.protocol("WM_DELETE_WINDOW", self.close)   # the X button
        self._build()
        self._fit()

    # ---------- Grundgerüst ----------

    def _build(self) -> None:
        head = tk.Frame(self.root, bg=C["bg"])
        head.pack(fill="x", padx=16, pady=(12, 10))
        label(head, "(=◕ᆽ◕=)  JellyNeko", fg="bright", font=theme.FONT_TITLE).pack(side="left")
        tabs = tk.Frame(head, bg=C["panel"], padx=3, pady=3)
        tabs.pack(side="right")
        self.tab_buttons = {}
        for name, title in PAGES:
            button = ttk.Button(tabs, text=title, style="Tab.TButton", takefocus=False, command=lambda n=name: self.select(n))
            button.pack(side="left", padx=1)
            self.tab_buttons[name] = button

        foot = tk.Frame(self.root, bg=C["bg"])
        foot.pack(side="bottom", fill="x", padx=16, pady=(0, 8))
        self.version_note = label(foot, "", fg="dim", font=FONT_SMALL, compound="left")
        self.version_note.pack(side="right")
        self.version_note.bind("<Button-1>", lambda _event: self.update_version and _open_url(DOWNLOAD_URL))
        hover_text(self.version_note, lambda: "Open download page" if self.update_version else "")
        self._show_version()
        self.close_note = label(foot, "", fg="dim", font=FONT_SMALL)
        self.close_note.pack(side="left")
        self._show_close_note()

        self.pages = {}
        for name, _ in PAGES:
            page = tk.Frame(self.root, bg=C["bg"])
            getattr(self, f"_build_{name}")(page)
            self.pages[name] = page
        self.select("status")

    def _fit(self) -> None:
        """Groß genug für alles, aber nie größer als der Bildschirm."""
        self.root.update_idletasks()
        width = min(800, self.root.winfo_screenwidth() - 80)
        height = min(720, self.root.winfo_screenheight() - 80)
        self.root.geometry(f"{width}x{height}")

    def select(self, page: str) -> None:
        if page != self.page:
            if self.page:
                self.pages[self.page].pack_forget()
            self.pages[page].pack(fill="both", expand=True)
            for name, button in self.tab_buttons.items():
                button.configure(style="TabOn.TButton" if name == page else "Tab.TButton")
            self.page = page
        self._refresh_now()

    def open_setup(self, welcome: bool = False) -> None:
        """Guided setup in its own window (setup_wizard.py)."""
        if self.wizard is not None and self.wizard.winfo_exists():
            self.wizard.lift()
            return
        self.wizard = SetupWizard(self.root, self.config, self._setup_finished, self._setup_manually, welcome)

    def _setup_finished(self) -> None:
        prefs.set("setup_skipped", False)
        for f in FIELDS:
            self.cred_vars[f.id].set(self._own_value(f))
        self.cred_msg.configure(text="")
        self._server_libs, self._server_libs_for, self._lib_drawn = [], None, None
        self.worker.wake()
        self.select("status")

    def _setup_manually(self) -> None:
        prefs.set("setup_skipped", True)   # do not ask again on every start
        self.select("einstellungen")
        self.select_section("credentials")

    def _own_value(self, f) -> str:
        """Value for an entry box. JellyNeko's own Discord application is not shown as if the user had entered it."""
        value = self.config.value(f.section, f.key)
        return "" if f.id == "discord.application_id" and value == DISCORD_APPLICATION_ID else value

    # ---------- Seite: Status ----------

    def _build_status(self, page: tk.Frame) -> None:
        # Problem-Banner – nur sichtbar, wenn etwas nicht stimmt
        self.banner = tk.Frame(page, bg=C["red_bg"], padx=12, pady=8, highlightthickness=1, highlightbackground=C["red"])
        self.banner_text = label(self.banner, "", fg="red_text", bg="red_bg", font=FONT_BOLD, wraplength=560)
        self.banner_text.pack(side="left", fill="x", expand=True)
        self.banner_btn = ttk.Button(self.banner, text="Settings", takefocus=False)
        self.banner_btn.pack(side="right", padx=(10, 0))

        self.tiles_frame = tk.Frame(page, bg=C["bg"])
        self.tiles_frame.pack(fill="x", padx=16, pady=(0, 10))
        self.tiles: dict[str, tuple[tk.Label, tk.Label]] = {}

        # Zuordnungs-Meldungen – nur sichtbar, wenn es welche gibt
        self.update_bar = tk.Frame(page, bg=C["panel"], padx=12, pady=6, highlightthickness=1,
                                   highlightbackground=C["accent"])
        self.update_text = label(self.update_bar, "", fg="bright", bg="panel", font=FONT_BOLD)
        self.update_text.pack(side="left", fill="x", expand=True)
        ttk.Button(self.update_bar, text="Open download page", style="Panel.TButton", takefocus=False,
                   command=lambda: _open_url(DOWNLOAD_URL)).pack(side="right")

        self.problem_bar = tk.Frame(page, bg=C["panel"], padx=12, pady=6, highlightthickness=1,
                                    highlightbackground=C["amber"])
        self.problem_text = label(self.problem_bar, "", fg="amber", bg="panel", font=FONT_BOLD)
        self.problem_text.pack(side="left", fill="x", expand=True)
        ttk.Button(self.problem_bar, text="View →", style="Link.TButton", takefocus=False,
                   command=lambda: self.select("zuordnung")).pack(side="right")

        now = card(page)
        now.pack(fill="x", padx=16, pady=(0, 10))
        preview_header = tk.Frame(now, bg=C["panel"])
        preview_header.pack(fill="x", pady=(0, 4))
        label(preview_header, "DISCORD PREVIEW", fg="dim", bg="panel",
              font=("Segoe UI Semibold", 8)).pack(side="left")
        self.preview_app = label(now, "JellyNeko", fg="muted", bg="panel", font=FONT_SMALL)
        self.preview_app.pack(fill="x", pady=(0, 4))
        top = tk.Frame(now, bg=C["panel"])
        top.pack(fill="x")
        cover_frame = tk.Frame(top, bg=C["raised"], width=108, height=148)
        cover_frame.pack(side="left", anchor="n", padx=(0, 10))
        cover_frame.pack_propagate(False)
        self.preview_cover = label(cover_frame, "No\ncover", bg="raised", fg="muted", font=FONT_SMALL,
                                   anchor="center", cursor="hand2")
        self.preview_cover.pack(fill="both", expand=True)
        self.preview_cover.bind("<Button-1>", lambda _event: self._open_full_cover())
        self._cover_hover_text = ""
        hover_text(self.preview_cover, lambda: self._cover_hover_text)
        self.preview_small_icon = label(cover_frame, "", bg="panel", fg="bright", font=FONT_EMOJI,
                                        anchor="center")
        hover_text(self.preview_small_icon, lambda: self._small_hover_text)
        self._small_hover_text = ""
        self._small_url = None
        self._small_photo = None
        self._small_result = None
        self._small_loading = False
        self._small_retry_at = 0.0
        self._cover_url = None
        self._cover_photo = None
        self._cover_full = None
        self._cover_result = None
        self._cover_loading = False
        self._cover_retry_at = 0.0
        preview_text = tk.Frame(top, bg=C["panel"])
        preview_text.pack(side="left", fill="both", expand=True)
        self.line_1 = label(preview_text, "", fg="bright", bg="panel", font=(FONT_EMOJI[0], 11, "bold"),
                            wraplength=420)
        self.line_1.pack(fill="x")
        self.line_2 = label(preview_text, "", bg="panel", font=FONT_EMOJI, wraplength=420)
        self.line_2.pack(fill="x", pady=(2, 0))
        self.preview_progress = ttk.Progressbar(preview_text, maximum=100, mode="determinate")
        self.preview_time = label(preview_text, "", fg="dim", bg="panel", font=FONT_SMALL)
        self.preview_time.pack(fill="x")
        preview_footer = tk.Frame(now, bg=C["panel"])
        preview_footer.pack(fill="x", pady=(6, 0))
        self.share_btn = ttk.Button(preview_footer, text="", style="Panel.TButton", takefocus=False,
                                    command=self.on_toggle_sharing)
        self.share_btn.pack(side="right", padx=(10, 0))
        self.preview_buttons = tk.Frame(preview_footer, bg=C["panel"])
        self._preview_buttons_data = ()
        self.info = label(preview_footer, "", fg="muted", bg="panel", font=FONT_SMALL, wraplength=540)
        self.info.pack(side="left", fill="x", expand=True)

        server = card(page, "On your server")
        server.pack(fill="x", padx=16, pady=(0, 10))
        self.sessions = label(server, "", bg="panel", font=FONT_SMALL, wraplength=700)
        self.sessions.pack(fill="x")

        recent = card(page)
        recent.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        title = tk.Frame(recent, bg=C["panel"])
        title.pack(fill="x", pady=(0, 4))
        label(title, "RECENT EVENTS", fg="dim", bg="panel", font=("Segoe UI Semibold", 8)).pack(side="left")
        ttk.Button(title, text="View all →", style="Link.TButton", takefocus=False,
                   command=lambda: self.select("protokoll")).pack(side="right")
        self.recent_log = log_view(recent, RECENT_LINES, wrap="none")   # eine Zeile = ein Eintrag
        self.recent_log.pack(fill="both", expand=True)

    def _services(self, st) -> list[tuple[str, bool | None, str, str]]:
        """Kacheln: (Name, ok, Kurztext, ganzer Text). ok: True grün, False rot, None grau."""
        ready = st.config == "OK"

        def state(ok: bool, text: str) -> bool | None:
            return None if not ready or text == PENDING else ok

        items = [
            ("Jellyfin", state(st.jellyfin_ok, st.jellyfin), short(st.jellyfin), st.jellyfin),
            ("Discord", state(st.discord_ok, st.discord), short(st.discord), st.discord),
        ]
        for name, ok, text, role in st.anime:
            if ok is None:   # not contacted yet, or no client ID
                text = "Ready when you play anime" if text == "Ready" else "Off (optional)"
                items.append((name, ok, text, text))
            else:
                items.append((name, ok, f"{role} · {text}" if role else text, text))
        items.append(("Sharing", True if st.sharing else None, "On" if st.sharing else "Paused", ""))
        return items

    @staticmethod
    def _symbol(ok: bool | None, text: str) -> str:
        """Which symbol fits: working, problem, waiting until needed, or switched off."""
        if ok is not None:
            return status_icons.OK if ok else status_icons.ERROR
        return status_icons.OFF if text.startswith(("Off", "Paused")) or "· Off" in text else status_icons.STANDBY

    def _tile(self, name: str) -> tuple[tk.Label, tk.Label]:
        """Kachel holen – neue Namen bekommen automatisch eine neue Spalte."""
        if name not in self.tiles:
            column = len(self.tiles)
            tile = tk.Frame(self.tiles_frame, bg=C["panel"], padx=10, pady=8)
            tile.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 8, 0))
            self.tiles_frame.columnconfigure(column, weight=1, uniform="tile")
            top = tk.Frame(tile, bg=C["panel"])
            top.pack(fill="x")
            dot = tk.Label(top, bg=C["panel"], borderwidth=0)
            dot.pack(side="left")
            label(top, name, fg="bright", bg="panel", font=FONT_BOLD).pack(side="left", padx=(7, 0))
            text = label(tile, "", fg="muted", bg="panel", font=FONT_SMALL, wraplength=118)
            text.pack(fill="x", pady=(5, 0))
            self.tiles[name] = (dot, text)
        return self.tiles[name]

    def _refresh_status(self, st) -> None:
        services = self._services(st)
        for name, ok, text, _ in services:
            dot, value = self._tile(name)
            dot.configure(image=status_icons.photo(dot, self._symbol(ok, text), 26))
            value.configure(text=text)

        # Banner: alles, was rot ist, mit ganzem Text – so sieht man sofort, wo es hakt
        problems = [] if st.config == "OK" else [("Config", st.config)]
        problems += [(name, full) for name, ok, _, full in services if ok is False]
        if problems:
            self.banner_text.configure(text="\n".join(f"⚠  {name}: {text}" for name, text in problems))
            fixable = any(name in ("Config", *GROUP_INFO) for name, _ in problems)
            target = "einstellungen" if fixable else "protokoll"
            if self.config.missing():
                self.banner_btn.configure(text="Start setup", command=self.open_setup)
            else:
                self.banner_btn.configure(text="Settings" if fixable else "Log", command=lambda: self.select(target))
            if not self.banner.winfo_ismapped():
                self.banner.pack(fill="x", padx=16, pady=(0, 10), before=self.tiles_frame)
        elif self.banner.winfo_ismapped():
            self.banner.pack_forget()

        problems, hints = self.problems.counts()
        if problems or hints:
            parts = [f"{problems} {'titles' if problems != 1 else 'title'} with missing details" if problems else "",
                     f"{hints} {'tips' if hints != 1 else 'tip'}" if hints else ""]
            self.problem_text.configure(text="⚠  " + " · ".join(p for p in parts if p),
                                        fg=C["amber"] if problems else C["muted"])
            if not self.problem_bar.winfo_ismapped():
                self.problem_bar.pack(fill="x", padx=16, pady=(0, 10), after=self.tiles_frame)
        elif self.problem_bar.winfo_ismapped():
            self.problem_bar.pack_forget()
        if self.update_version:
            self.update_text.configure(text=f"JellyNeko {self.update_version} is available")
            if not self.update_bar.winfo_manager():
                self.update_bar.pack(fill="x", padx=16, pady=(0, 10), after=self.tiles_frame)
        elif self.update_bar.winfo_manager():
            self.update_bar.pack_forget()

        activity = self.worker._sent or {}
        self.preview_app.configure(text=activity.get("name") or "JellyNeko")
        self.line_1.configure(text=activity.get("details") or "Nothing shared yet", fg=C["bright"] if activity else C["dim"])
        self.line_2.configure(text=activity.get("state", ""))
        stamps = activity.get("timestamps", {})
        begin, end = stamps.get("start"), stamps.get("end")
        if begin and end and end > begin:
            elapsed = max(0, min((time.time() * 1000 - begin) / (end - begin), 1))
            self.preview_progress.configure(value=elapsed * 100)
            if not self.preview_progress.winfo_manager():
                self.preview_progress.pack(fill="x", pady=(5, 0), before=self.preview_time)
            duration = (end - begin) / 1000
            speed = st.speed if st.speed is not None else 1.0
            self.preview_time.configure(text=f"{clock_time(elapsed * duration)} / {clock_time(duration)} | {speed:.1f}×")
        else:
            self.preview_progress.pack_forget()
            self.preview_time.configure(text=f"Paused for {clock_time(time.time() - begin / 1000)}" if begin else "")
        self._show_preview_buttons(activity.get("buttons", []))
        self.info.configure(text="Choose libraries and start playback to see the preview." if not activity else "")
        assets = activity.get("assets", {})
        self._cover_hover_text = assets.get("large_text") or ""
        self._small_hover_text = assets.get("small_text") or ""
        self._show_cover(assets.get("large_image"), assets.get("large_url"))
        if self._cover_result is not None:
            url, picture, full_picture = self._cover_result
            self._cover_result = None
            if picture is None:
                self._cover_failed(url)
            else:
                self._set_cover(url, picture, full_picture)
        small_url = assets.get("small_image")
        if activity and (small_url or self._small_hover_text):
            self.preview_small_icon.place(relx=1, rely=1, x=-2, y=-2, anchor="se", width=27, height=27)
            paused = not end and (begin or "paused" in str(activity.get("state", "")).casefold())
            self._show_small_icon(small_url, "⏸" if paused else "▶")
        else:
            self.preview_small_icon.place_forget()
        if self._small_result is not None:
            icon_url, icon_picture = self._small_result
            self._small_result = None
            self._set_small_icon(icon_url, icon_picture)
        self.share_btn.configure(text="Pause sharing" if st.sharing else "Resume sharing")

        if st.sessions:
            self.sessions.configure(text="\n".join(
                f"{'●' if s.reason is None else '○'}  {s.user} @ {s.device} ({s.client}): {s.title}"
                + (f"  —  ignored: {s.reason}" if s.reason else "")
                for s in st.sessions
            ))
        else:
            self.sessions.configure(text="Nothing is playing on the server.")
        self._draw_log(self.recent_log, compact=True)

    def _show_preview_buttons(self, buttons: list[dict]) -> None:
        data = tuple((str(button.get("label") or ""), str(button.get("url") or ""))
                     for button in buttons if button.get("label"))
        if data == self._preview_buttons_data:
            return
        self._preview_buttons_data = data
        for child in self.preview_buttons.winfo_children():
            child.destroy()
        if not data:
            self.preview_buttons.pack_forget()
            if not self.info.winfo_manager():
                self.info.pack(side="left", fill="x", expand=True)
            return
        self.info.pack_forget()
        if not self.preview_buttons.winfo_manager():
            self.preview_buttons.pack(side="left")
        for title, url in data:
            valid = url.startswith(("http://", "https://"))
            button = ttk.Button(self.preview_buttons, text=title, style="Panel.TButton", takefocus=False,
                                command=lambda link=url: _open_url(link), state="normal" if valid else "disabled")
            button.pack(side="left", padx=(0, 6))
            if valid:
                hover_text(button, lambda link=url: link)

    def _show_cover(self, url: str | None, fallback: str | None = None) -> None:
        if url == self._cover_url and (self._cover_photo or self._cover_loading or time.monotonic() < self._cover_retry_at):
            return
        self._cover_url = url
        self._cover_photo = None
        self._cover_full = None
        self._cover_loading = bool(url)
        self.preview_cover.configure(image="", text="No\ncover" if not url else "Loading…")
        if not url or not url.startswith(("http://", "https://")):
            self._cover_loading = False
            return
        max_full = (max(100, min(680, self.root.winfo_screenwidth() - 80)),
                    max(100, min(900, self.root.winfo_screenheight() - 100)))
        def fetch() -> None:
            for candidate in dict.fromkeys((original_cover_url(url), url, fallback)):
                if not candidate or not candidate.startswith(("http://", "https://")):
                    continue
                try:
                    response = requests.get(candidate, timeout=6)
                    response.raise_for_status()
                    if len(response.content) > 5_000_000:
                        continue
                    with Image.open(BytesIO(response.content)) as source:
                        full = ImageOps.contain(source.convert("RGB"), max_full)
                        preview = ImageOps.contain(full, (104, 144))
                    self._cover_result = (url, preview, full)
                    return
                except (requests.RequestException, OSError, ValueError, Image.DecompressionBombError):
                    continue
            self._cover_result = (url, None, None)
        threading.Thread(target=fetch, daemon=True).start()

    def _set_cover(self, url: str, picture: Image.Image, full_picture: Image.Image) -> None:
        if self._cover_url != url:
            return
        self._cover_loading = False
        self._cover_full = full_picture
        self._cover_photo = ImageTk.PhotoImage(picture)
        self.preview_cover.configure(image=self._cover_photo, text="")

    def _open_full_cover(self) -> None:
        if self._cover_full is None:
            return
        window = tk.Toplevel(self.root)
        window.title("Cover")
        screen.place(window, self.root.winfo_rootx() + 40, self.root.winfo_rooty() + 40, near=self.root,
                     size=(self._cover_full.width + 40, self._cover_full.height + 64))
        window.configure(bg=C["bg"])
        picture = ImageTk.PhotoImage(self._cover_full)
        view = label(window, "", bg="bg", anchor="center", image=picture)
        view.image = picture
        view.pack(padx=12, pady=12)
        theme.dark_titlebar(window)

    def _show_small_icon(self, url: str | None, fallback: str) -> None:
        if url == self._small_url and (self._small_photo or self._small_loading or time.monotonic() < self._small_retry_at):
            return
        self._small_url = url
        self._small_photo = None
        self._small_loading = bool(url)
        self.preview_small_icon.configure(image="", text=fallback)
        if not url or not url.startswith(("http://", "https://")):
            self._small_loading = False
            return
        def fetch() -> None:
            try:
                response = requests.get(url, timeout=6)
                response.raise_for_status()
                if len(response.content) > 1_000_000:
                    raise ValueError("Icon too large")
                with Image.open(BytesIO(response.content)) as source:
                    picture = ImageOps.contain(source.convert("RGBA"), (23, 23))
                self._small_result = (url, picture)
            except (requests.RequestException, OSError, ValueError, Image.DecompressionBombError):
                self._small_result = (url, None)
        threading.Thread(target=fetch, daemon=True).start()

    def _set_small_icon(self, url: str, picture: Image.Image | None) -> None:
        if url != self._small_url:
            return
        self._small_loading = False
        if picture is None:
            self._small_retry_at = time.monotonic() + 60
            return
        self._small_photo = ImageTk.PhotoImage(picture)
        self.preview_small_icon.configure(image=self._small_photo, text="")

    def _cover_failed(self, url: str) -> None:
        if self._cover_url == url:
            self._cover_loading = False
            self._cover_retry_at = time.monotonic() + 60
            self.preview_cover.configure(text="Image\nunavailable")

    # ---------- Seite: Zuordnung ----------

    def _build_zuordnung(self, page: tk.Frame) -> None:
        """Alles, was nicht sauber zu MAL/AniList passt – mit allen Infos zum Kopieren (problems.py)."""
        bar = tk.Frame(page, bg=C["bg"])
        bar.pack(side="bottom", fill="x", padx=16, pady=(0, 8))
        ttk.Button(bar, text="Copy all", style="Accent.TButton", takefocus=False,
                   command=self._copy_all_problems).pack(side="left")
        ttk.Button(bar, text="Clear list", takefocus=False, command=self._clear_problems).pack(side="left", padx=6)
        ttk.Button(bar, text="Not found log", takefocus=False, command=lambda: _open(MISSING_LOG_PATH)).pack(side="left")
        ttk.Button(bar, text="Test notification", takefocus=False, command=self.on_test_alert).pack(side="right")
        self.problem_msg = label(bar, "", fg="green", font=FONT_SMALL)
        self.problem_msg.pack(side="left", padx=10)

        self.problem_head = label(page, "", fg="muted", font=FONT_SMALL, wraplength=740)
        self.problem_head.pack(fill="x", padx=16, pady=(0, 6))

        box = tk.Frame(page, bg=C["field"])
        box.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        self.problem_list = text = log_view(box, 10, wrap="word")
        tab = max(tkfont.Font(font=FONT_SMALL).measure(f"{n}:") for n in
                  ("Missing in Discord", "Possible cause", "What to do")) + 14
        text.configure(font=FONT_SMALL, padx=12, pady=10, spacing1=1, tabs=(tab,))
        text.tag_configure("head", font=FONT_BOLD, foreground=C["amber"], spacing1=4)
        text.tag_configure("hint", font=FONT_BOLD, foreground=C["muted"], spacing1=4)
        text.tag_configure("name", foreground=C["dim"])
        text.tag_configure("value", foreground=C["text"], lmargin2=tab)   # umgebrochene Zeilen bündig
        text.tag_configure("time", foreground=C["dim"])
        text.tag_configure("empty", foreground=C["muted"], justify="center", spacing1=40)
        scroll = ttk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)

    def _draw_problems(self) -> None:
        """Nur neu zeichnen, wenn sich etwas geändert hat (problems.version)."""
        if self._problems_drawn == self.problems.version:
            return
        self._problems_drawn = self.problems.version
        items = self.problems.items()
        self.problem_head.configure(text=(
            "When details about something you watch are missing, you see here what the reason may be. "
            "Your activity still appears in Discord. Technical information is under Details."))

        text = self.problem_list
        top = text.yview()[0]
        text.configure(state="normal")
        for child in text.winfo_children():   # Buttons der letzten Runde
            child.destroy()
        text.delete("1.0", "end")
        if not items:
            text.insert("end", "No problems. Everything you watched was found (=◕ᆽ◕=)", "empty")
        for i, problem in enumerate(items):
            if i:
                text.insert("end", "\n\n")
            icon = "⚠" if problem.info.level == PROBLEM else "ℹ"
            text.insert("end", f"{icon}  {problem.title}", "head" if problem.info.level == PROBLEM else "hint")
            seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(problem.last))
            text.insert("end", f"   {seen}{f' · {problem.count}×' if problem.count > 1 else ''}\n", "time")
            for name, value in problem.simple_rows():
                text.insert("end", f"{name}:\t", "name")
                text.insert("end", value + "\n", "value")
            for title, command in self._problem_buttons(problem):
                button = ttk.Button(text, text=title, style="Panel.TButton", takefocus=False, cursor="hand2",
                                    command=command)
                text.window_create("end", window=button, padx=2, pady=4)
        text.configure(state="disabled")
        text.yview_moveto(top)

    def _problem_buttons(self, problem) -> list[tuple[str, object]]:
        buttons = [("Details", lambda: self._show_problem_details(problem)),
                   ("Copy details", lambda: self._copy(problem.text(), "Details copied ✓"))]
        site, address = problem.search
        buttons.append((f"Search {site}", lambda: _open_url(address)))
        server = self.config.value("jellyfin", "url").rstrip("/")
        if server and problem.item_id:
            buttons.append(("Open in Jellyfin", lambda: _open_url(f"{server}/web/#/details?id={problem.item_id}")))
        buttons.append(("Dismiss", lambda: (self.problems.remove(problem.key), self._draw_problems())))
        return buttons

    def _show_problem_details(self, problem) -> None:
        popup = tk.Toplevel(self.root)
        popup.title(f"Details — {problem.series}")
        popup.configure(bg=C["bg"])
        popup.geometry("700x500")
        screen.place(popup, self.root.winfo_rootx() + 40, self.root.winfo_rooty() + 40, near=self.root, size=(716, 540))
        theme.dark_titlebar(popup)
        details = log_view(popup, 20, wrap="word")
        details.pack(fill="both", expand=True, padx=12, pady=12)
        details.insert("1.0", problem.text())
        details.configure(state="disabled")
        ttk.Button(popup, text="Close", command=popup.destroy).pack(anchor="e", padx=12, pady=(0, 12))

    def _copy_all_problems(self) -> None:
        items = self.problems.items()
        if not items:
            self.problem_msg.configure(text="Nothing to copy.", fg=C["muted"])
            return
        head = f"JellyNeko — problems ({len(items)}), {time.strftime('%Y-%m-%d %H:%M')}"
        self._copy("\n\n".join([head, *(p.text() for p in items)]), f"Copied {len(items)} ✓")

    def _clear_problems(self) -> None:
        self.problems.clear()
        self._draw_problems()
        self.problem_msg.configure(text="List cleared. What is still not found may come back.",
                                   fg=C["muted"])

    def _copy(self, value: str, done: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(value)
        self.problem_msg.configure(text=done, fg=C["green"])
        self.root.after(4000, lambda: self.problem_msg.configure(text=""))

    # ---------- Seite: Protokoll ----------

    def _build_protokoll(self, page: tk.Frame) -> None:
        bar = tk.Frame(page, bg=C["bg"])
        bar.pack(side="bottom", fill="x", padx=16, pady=(0, 8))
        ttk.Button(bar, text="Open log file", takefocus=False, command=lambda: _open(LOG_PATH)).pack(side="left")
        ttk.Button(bar, text="Not found log", takefocus=False,
                   command=lambda: _open(MISSING_LOG_PATH)).pack(side="left", padx=6)
        ttk.Button(bar, text="Open folder", takefocus=False, command=lambda: _open(APP_DIR)).pack(side="left")

        box = tk.Frame(page, bg=C["field"])
        box.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        self.full_log = log_view(box, 10, wrap="word")
        scroll = ttk.Scrollbar(box, command=self.full_log.yview)
        self.full_log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.full_log.pack(fill="both", expand=True)

    def _draw_log(self, widget: tk.Text, compact: bool) -> None:
        """Nur neu zeichnen, wenn neue Zeilen da sind. Warnungen gelb, Fehler rot."""
        if self._drawn.get(widget) == self.log_lines.count:
            return
        self._drawn[widget] = self.log_lines.count
        lines = list(self.log_lines.lines)[-RECENT_LINES:] if compact else self.log_lines.lines
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        for i, line in enumerate(lines):
            if i:
                widget.insert("end", "\n")
            m = LOG_LINE.match(line)
            if not m:
                widget.insert("end", line)
                continue
            day, clock, level, message = m.groups()
            if compact:
                message = message.splitlines()[0]
            widget.insert("end", f"{clock}  " if compact else f"{day} {clock}  ", "time")
            widget.insert("end", message, level if level in LEVEL_COLORS else ())
        widget.see("end")
        widget.xview_moveto(0)
        widget.configure(state="disabled")

    # ---------- Seite: Einstellungen ----------

    def _build_einstellungen(self, page: tk.Frame) -> None:
        nav = tk.Frame(page, bg=C["bg"])
        nav.pack(side="left", fill="y", padx=(16, 0), pady=(0, 8))
        content = tk.Frame(page, bg=C["bg"])
        content.pack(side="left", fill="both", expand=True, padx=16, pady=(0, 8))
        canvas = tk.Canvas(content, bg=C["bg"], highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(content, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=C["bg"])
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window_id, width=event.width))
        self.root.bind_all("<MouseWheel>", self._on_settings_wheel, add="+")
        for kind in ("TCombobox", "TSpinbox"):   # scrolling past a field must not change and save it
            self.root.unbind_class(kind, "<MouseWheel>")
        self.settings_canvas = canvas
        self.nav_buttons, self.sections = {}, {}
        for name, title in SETTINGS:
            button = ttk.Button(nav, text=title, style="Nav.TButton", width=18, takefocus=False,
                                command=lambda n=name: self.select_section(n))
            button.pack(fill="x", pady=1)
            self.nav_buttons[name] = button
            frame = tk.Frame(inner, bg=C["bg"])
            getattr(self, f"_build_{name}")(frame)
            self.sections[name] = frame
        self.select_section("allgemein")

    def _on_settings_wheel(self, event) -> str | None:
        """Scroll Settings even when the pointer is over an entry or a nested card."""
        if self.page != "einstellungen" or not event.delta:
            return None
        canvas = self.settings_canvas
        if not (canvas.winfo_rootx() <= event.x_root < canvas.winfo_rootx() + canvas.winfo_width()
                and canvas.winfo_rooty() <= event.y_root < canvas.winfo_rooty() + canvas.winfo_height()):
            return None
        direction = -1 if event.delta > 0 else 1
        canvas.yview_scroll(direction, "units")
        return "break"

    def select_section(self, name: str) -> None:
        if self.section:
            self.sections[self.section].pack_forget()
        self.sections[name].pack(fill="both", expand=True)
        for key, button in self.nav_buttons.items():
            button.configure(style="NavOn.TButton" if key == name else "Nav.TButton")
        self.section = name
        self.settings_canvas.yview_moveto(0)
        if name == "bibliotheken" and not self._lib_loading:
            self._load_libraries()   # always ask the current server when opening this page
        if name == "sources":
            self._refresh_source_status()

    def _build_credentials(self, frame: tk.Frame) -> None:
        """Eine aufklappbare Zeile pro Dienst (aus credentials.FIELDS / GROUP_INFO)."""
        label(frame, "Setup fills in Jellyfin for you. Everything else is optional.",
              fg="muted", font=FONT_SMALL, wraplength=520).pack(fill="x", pady=(0, 7))

        self.cred_vars: dict[str, tk.StringVar] = {}
        self.groups: dict[str, dict] = {}
        label(frame, "CONNECTIONS", fg="dim", font=FONT_SMALL).pack(fill="x", pady=(0, 3))
        for group in dict.fromkeys([*GROUP_INFO, *(f.group for f in FIELDS)]):   # Reihenfolge wie GROUP_INFO
            if group == "MyAnimeList":
                label(frame, "OPTIONAL ANIME DATA", fg="dim", font=FONT_SMALL).pack(fill="x", pady=(6, 3))
            self._build_group(frame, group)

        bar = tk.Frame(frame, bg=C["bg"])
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="Save", style="Accent.TButton", takefocus=False,
                   command=self._save_credentials).pack(side="left")
        self.test_btn = ttk.Button(bar, text="Test", takefocus=False, command=self._test_credentials)
        self.test_btn.pack(side="left", padx=6)
        self.cred_msg = label(bar, "", fg="muted", font=FONT_SMALL)
        self.cred_msg.pack(side="left", padx=4)

        first_missing = next((group for group in ("Jellyfin",) if any(
            f.required and not self.cred_vars[f.id].get().strip() for f in self.groups[group]["fields"])), None)
        if first_missing:
            self._toggle(first_missing, True)

    def _build_group(self, parent: tk.Frame, group: str) -> None:
        fields = [f for f in FIELDS if f.group == group]
        row = tk.Frame(parent, bg=C["panel"])
        row.pack(fill="x", pady=(0, 6))
        head = tk.Frame(row, bg=C["panel"], padx=12, pady=8, cursor="hand2")
        head.pack(fill="x")
        head.columnconfigure(1, weight=1)
        dot = tk.Label(head, bg=C["panel"], borderwidth=0)
        dot.grid(row=0, column=0, sticky="w", padx=(0, 8))
        label(head, group, fg="bright", bg="panel", font=FONT_BOLD).grid(row=0, column=1, sticky="w")
        result = label(head, "", fg="muted", bg="panel", font=FONT_SMALL)
        result.grid(row=0, column=2, sticky="e", padx=(8, 8))
        arrow = label(head, "▸", fg="muted", bg="panel")
        arrow.grid(row=0, column=3, sticky="e")
        body = tk.Frame(row, bg=C["panel"], padx=12)
        body.columnconfigure(1, weight=1)
        line = 0
        if GROUP_INFO.get(group):
            label(body, GROUP_INFO[group], fg="muted", bg="panel", font=FONT_SMALL, wraplength=440
                  ).grid(row=line, column=0, columnspan=3, sticky="w", padx=(18, 0), pady=(0, 5))
            line += 1
        detail = label(body, "", fg="dim", bg="panel", font=FONT_SMALL, wraplength=440)
        detail.grid(row=line, column=0, columnspan=3, sticky="w", padx=(18, 0), pady=(0, 5))
        line += 1
        for f in fields:
            label(body, f.label, bg="panel", font=FONT_SMALL).grid(row=line, column=0, sticky="w", padx=(18, 10), pady=(0, 2))
            var = tk.StringVar(value=self._own_value(f))
            entry = ttk.Entry(body, textvariable=var, show="•" if f.secret else "")
            entry.grid(row=line, column=1, sticky="ew", pady=(0, 2))
            if f.secret:
                ttk.Button(body, text="👁", style="Icon.TButton", takefocus=False,
                           command=lambda e=entry: e.configure(show="" if e.cget("show") else "•")
                           ).grid(row=line, column=2, padx=(4, 0), pady=(0, 2))
            if f.hint:
                line += 1
                label(body, f.hint, fg="dim", bg="panel", font=FONT_SMALL, wraplength=400).grid(row=line, column=1, columnspan=2, sticky="w")
            var.trace_add("write", lambda *_: self._mark_unsaved())
            self.cred_vars[f.id] = var
            line += 1
        if not fields:
            label(body, "No credentials required.", fg="dim", bg="panel", font=FONT_SMALL
                  ).grid(row=line, column=0, sticky="w", padx=(18, 0))
        tk.Frame(body, bg=C["panel"], height=8).grid(row=line + 1, column=0)   # Abstand unten

        self.groups[group] = {"fields": fields, "dot": dot, "result": result, "detail": detail,
                              "arrow": arrow, "body": body, "open": False}
        for widget in (head, *head.winfo_children()):
            widget.bind("<Button-1>", lambda _e, g=group: self._toggle(g))

    def _toggle(self, group: str, open_: bool | None = None) -> None:
        parts = self.groups[group]
        parts["open"] = not parts["open"] if open_ is None else open_
        parts["arrow"].configure(text="▾" if parts["open"] else "▸")
        if parts["open"]:
            parts["body"].pack(fill="x")
        else:
            parts["body"].pack_forget()

    def _group_state(self, group: str, st) -> tuple[bool | None, str]:
        """Punkt + Kurztext einer Dienst-Zeile: Testergebnis, sonst der Live-Zustand."""
        parts = self.groups[group]
        if any(f.required and not self.cred_vars[f.id].get().strip() for f in parts["fields"]):
            return False, "Missing"
        if group in self._tests:
            return self._tests[group]
        live = {name: (ok, f"{role} · {text}" if role else text) for name, ok, text, role in st.anime}
        live["Jellyfin"] = (st.jellyfin_ok if st.jellyfin != PENDING else None, short(st.jellyfin, 34))
        live["Discord"] = (st.discord_ok if st.discord != PENDING else None, short(st.discord, 34))
        return live.get(group, (None, ""))

    def _refresh_settings(self, st) -> None:
        for group, parts in self.groups.items():
            ok, text = self._group_state(group, st)
            parts["dot"].configure(image=status_icons.photo(parts["dot"], self._symbol(ok, text), 22))
            parts["result"].configure(text=short(text, 28), fg=C["red_text"] if ok is False else C["muted"])
            parts["detail"].configure(text=text if text != "Missing" else "Enter the required values below.")
        self.autostart_var.set(autostart.is_enabled())
        order = [name for name, _, _, role in sorted(st.anime, key=lambda s: s[3] != "Main source") if role]
        if self._media_key() == "anime":
            self.source_order.configure(text=f"Asked in this order: {' → '.join(order) or 'AniList'}")
        # falls die config.toml von Hand geändert wurde
        current_server = (self.config.value("jellyfin", "url"), self.config.value("jellyfin", "api_key"))
        if self.section == "bibliotheken" and current_server != self._server_libs_for and not self._lib_loading:
            self._load_libraries()
        self._draw_libraries()
        self._refresh_options()
        if self.section == "sources" and time.monotonic() - getattr(self, "_last_source_refresh", 0) > 15:
            self._refresh_source_status()

    def _save_credentials(self) -> None:
        values = {key: var.get() for key, var in self.cred_vars.items()}
        if values.get("jellyfin.url", "").strip():
            try:
                values["jellyfin.url"] = normalize_server_url(values["jellyfin.url"])
            except ValueError as exc:
                self.cred_msg.configure(text=str(exc), fg=C["red_text"])
                self._toggle("Jellyfin", True)
                return
            self.cred_vars["jellyfin.url"].set(values["jellyfin.url"])
        previous_server = tuple(self.config.value("jellyfin", key) for key in ("url", "api_key", "benutzer"))
        next_server = tuple(values.get(f"jellyfin.{key}", "").strip() for key in ("url", "api_key", "benutzer"))
        try:
            if previous_server != next_server and self._chosen_libraries():
                # A new connection must never inherit library permissions from the old one.
                self.config.write("jellyfin", "bibliotheken", [])
                self.config.data["jellyfin"]["bibliotheken"] = []
            self.config.credentials.save(values)
        except OSError as exc:
            self.cred_msg.configure(text=f"Save failed: {exc}", fg=C["red_text"])
            return
        self.worker.wake()
        self._server_libs = []
        self._server_libs_for = None
        self._lib_drawn = None
        if self.section == "bibliotheken":
            self._load_libraries()
        self.cred_msg.configure(text="Saved ✓", fg=C["green"])

    def _mark_unsaved(self) -> None:
        self.cred_msg.configure(text="● Unsaved changes", fg=C["amber"])
        self._tests.clear()   # alte Testergebnisse passen nicht mehr zu den neuen Werten

    def _test_credentials(self) -> None:
        """Tests im Hintergrund (Netzwerk!) – Ergebnis abholen, sobald es da ist."""
        values = {key: var.get().strip() for key, var in self.cred_vars.items()}
        if values.get("jellyfin.url"):
            try:
                values["jellyfin.url"] = normalize_server_url(values["jellyfin.url"])
                self.cred_vars["jellyfin.url"].set(values["jellyfin.url"])
            except ValueError:
                pass  # test_jellyfin displays the precise validation error
        self._tests = {group: (None, "Testing…") for group in self.groups}
        self.test_btn.configure(state="disabled")
        self._refresh_now()
        results: dict = {}
        thread = threading.Thread(target=lambda: results.update(run_all(values)), daemon=True)
        thread.start()

        def collect() -> None:
            if thread.is_alive():
                self.root.after(200, collect)
                return
            self.test_btn.configure(state="normal")
            self._tests = {group: results.get(group, (None, "")) for group in self.groups}
            for group, (ok, _) in self._tests.items():
                if ok is False:
                    self._toggle(group, True)   # Fehler gleich aufgeklappt zeigen
            self._refresh_now()

        collect()

    # --- Bibliotheken: Häkchen = wird in Discord geteilt ([jellyfin] bibliotheken),
    #     Auswahl rechts = Art der Bibliothek ([arten], siehe arten.py) – beides direkt in die config.toml

    def _build_bibliotheken(self, frame: tk.Frame) -> None:
        label(frame, "Only selected libraries are shared with Discord. A library's media type controls "
                     "how its information is found: anime uses MyAnimeList/AniList, while movies and TV shows "
                     "use Jellyfin metadata. Changes take effect immediately.",
              fg="muted", font=FONT_SMALL, wraplength=560).pack(fill="x", pady=(0, 8))
        box = card(frame, "Libraries on your Jellyfin server")
        box.pack(fill="x", pady=(0, 8))
        self.lib_list = tk.Frame(box, bg=C["panel"])
        self.lib_list.pack(fill="x")

        bar = tk.Frame(frame, bg=C["bg"])
        bar.pack(fill="x")
        self.lib_btn = ttk.Button(bar, text="⟳  Refresh", takefocus=False, command=self._load_libraries)
        self.lib_btn.pack(side="left")
        self.lib_msg = label(bar, "", fg="muted", font=FONT_SMALL)
        self.lib_msg.pack(side="left", padx=8)

        # Zuletzt geholte Liste merken, damit die Seite sofort gefüllt ist (Aktualisieren holt sie neu)
        self._server_libs: list[tuple[str, str]] = []
        self._server_libs_for: tuple[str, str] | None = None
        self._lib_loading = False
        self._lib_drawn = None
        self._lib_vars: dict[str, tk.BooleanVar] = {}
        self._art_names = {key: art.label for key, art in arten.ARTEN.items()}   # "film" -> "Film"

    def _chosen_libraries(self) -> list[str]:
        return [str(name) for name in self.config.data["jellyfin"]["bibliotheken"]]

    def _draw_libraries(self) -> None:
        """Häkchen-Liste neu bauen – nur wenn sich Server-Liste oder Config wirklich geändert haben."""
        chosen = self._chosen_libraries()
        set_arten = arten.chosen(self.config.data)   # was in [arten] steht (der Rest wird geraten)
        state = (tuple(self._server_libs), tuple(chosen), tuple(sorted(set_arten.items())))
        if self._lib_drawn == state:
            return
        self._lib_drawn = state
        for widget in self.lib_list.winfo_children():
            widget.destroy()
        self._lib_vars.clear()

        wanted = {name.casefold() for name in chosen}
        on_server = {name.casefold() for name, _ in self._server_libs}
        rows = [(name, kind) for name, kind in self._server_libs]
        # Steht in der Config, gibt's auf dem Server aber nicht (umbenannt/gelöscht)? Trotzdem zeigen.
        rows += [(name, "?") for name in chosen if name.casefold() not in on_server]
        if not rows:
            label(self.lib_list, "No libraries loaded. Refresh to ask the current server.", fg="dim", bg="panel",
                  font=FONT_SMALL).pack(anchor="w")
            return
        for name, kind in rows:
            row = tk.Frame(self.lib_list, bg=C["panel"])
            row.pack(fill="x", pady=1)
            var = tk.BooleanVar(value=name.casefold() in wanted)
            ttk.Checkbutton(row, text=name, style="Panel.TCheckbutton", variable=var, takefocus=False,
                            command=self._save_libraries).pack(side="left")
            missing = kind == "?"
            text = "Not found on this server" if missing else LIBRARY_KINDS.get(kind, kind)
            if text:
                label(row, text, fg="red_text" if missing else "dim", bg="panel", font=FONT_SMALL).pack(side="left", padx=(6, 0))
            self._lib_vars[name] = var
            self._build_art_choice(row, name, kind, set_arten.get(name.casefold()))

    def _build_art_choice(self, row: tk.Frame, name: str, kind: str, set_art: str | None) -> None:
        """Auswahl der Art rechts in der Zeile. Steht nichts in [arten], wird geraten – dann „automatisch“ daneben."""
        art = set_art or arten.guess(name, "Movie" if kind == "movies" else "Episode")
        choice = tk.StringVar(value=self._art_names[art])
        box = ttk.Combobox(row, textvariable=choice, values=list(self._art_names.values()), state="readonly",
                           width=8, font=FONT)
        box.bind("<<ComboboxSelected>>", lambda _e: (self._save_art(name, choice.get()), box.selection_clear()))
        box.pack(side="right")
        if not set_art:
            label(row, "Automatic", fg="dim", bg="panel", font=FONT_SMALL).pack(side="right", padx=(0, 6))

    def _save_art(self, name: str, shown: str) -> None:
        art = next(key for key, label_ in self._art_names.items() if label_ == shown)
        try:
            self.config.write("arten", name, art)
        except OSError as exc:
            self.lib_msg.configure(text=f"Save failed: {exc}", fg=C["red_text"])
            return
        self.config.data.setdefault("arten", {})[name] = art   # gleich anzeigen, Reload folgt
        self._lib_drawn = None
        self._draw_libraries()
        self.worker.wake()
        self.lib_msg.configure(text=f"'{name}' is now {shown} ✓", fg=C["green"])

    def _save_libraries(self) -> None:
        chosen = [name for name, var in self._lib_vars.items() if var.get()]
        try:
            self.config.write("jellyfin", "bibliotheken", chosen)
        except OSError as exc:
            self.lib_msg.configure(text=f"Save failed: {exc}", fg=C["red_text"])
            return
        self.worker.wake()   # Worker lädt die Config neu -> gilt sofort
        self.lib_msg.configure(text="Saved ✓", fg=C["green"])

    def _load_libraries(self) -> None:
        """Bibliotheken vom Server holen – im Hintergrund (Netzwerk!), Ergebnis abholen, sobald es da ist."""
        url, key = self.config.value("jellyfin", "url"), self.config.value("jellyfin", "api_key")
        if (url, key) != self._server_libs_for:
            self._server_libs = []
            self._server_libs_for = (url, key)
            self._lib_drawn = None
            self._draw_libraries()
        if not (url and key):
            self._server_libs = []
            self._lib_drawn = None
            self._draw_libraries()
            self.lib_msg.configure(text="Not connected yet. Run setup under General first.", fg=C["amber"])
            return
        self._lib_loading = True
        self.lib_btn.configure(state="disabled")
        self.lib_msg.configure(text="Loading…", fg=C["muted"])
        result: dict = {}

        def fetch() -> None:
            try:
                result["libs"] = JellyfinClient(url, key).libraries()
            except requests.ConnectionError:
                result["error"] = "Server unavailable"
            except (requests.RequestException, PermissionError, ValueError, KeyError) as exc:
                result["error"] = f"Error: {exc}"

        thread = threading.Thread(target=fetch, daemon=True)
        thread.start()

        def collect() -> None:
            if thread.is_alive():
                self.root.after(200, collect)
                return
            self._lib_loading = False
            self.lib_btn.configure(state="normal")
            if (self.config.value("jellyfin", "url"), self.config.value("jellyfin", "api_key")) != (url, key):
                self._load_libraries()
                return
            if "error" in result:
                self.lib_msg.configure(text=result["error"], fg=C["red_text"])
                return
            self._server_libs = result["libs"]
            self._draw_libraries()
            self.lib_msg.configure(text=f"Found {len(self._server_libs)} libraries ✓", fg=C["green"])

        collect()

    def _build_allgemein(self, frame: tk.Frame) -> None:
        start = card(frame, "Start")
        start.pack(fill="x", pady=(0, 8))
        self.autostart_var = tk.BooleanVar(value=autostart.is_enabled())
        ttk.Checkbutton(start, text="Start with Windows", style="Panel.TCheckbutton", variable=self.autostart_var,
                        takefocus=False, command=self._toggle_autostart).pack(anchor="w")
        label(start, "Off unless you turn it on. It only adds a shortcut to your Windows Startup folder; turning it off "
                     "removes the shortcut.",
              fg="dim", bg="panel", font=FONT_SMALL, wraplength=480
              ).pack(fill="x", pady=(2, 0))

        self.tray_var = tk.BooleanVar(value=prefs.get("close_to_tray") is not False)
        ttk.Checkbutton(start, text="Keep running in the tray when I close the window", style="Panel.TCheckbutton",
                        variable=self.tray_var, takefocus=False,
                        command=lambda: self._set_close_to_tray(self.tray_var.get())).pack(anchor="w", pady=(8, 0))

        self.last_page_var = tk.BooleanVar(value=bool(prefs.get("reopen_last_page")))
        ttk.Checkbutton(start, text="Reopen on the page I used last", style="Panel.TCheckbutton",
                        variable=self.last_page_var, takefocus=False,
                        command=lambda: prefs.set("reopen_last_page", self.last_page_var.get())
                        ).pack(anchor="w", pady=(8, 0))
        label(start, "If this is off, JellyNeko always opens on Status.", fg="dim", bg="panel", font=FONT_SMALL
              ).pack(fill="x", pady=(2, 0))

        updates = card(frame, "Updates")
        updates.pack(fill="x", pady=(0, 8))
        self.updates_var = tk.BooleanVar(value=prefs.get("check_updates", True) is not False)
        ttk.Checkbutton(updates, text="Tell me about new versions", style="Panel.TCheckbutton",
                        variable=self.updates_var, takefocus=False, command=self._set_updates).pack(anchor="w")
        row = tk.Frame(updates, bg=C["panel"])
        row.pack(fill="x", padx=(20, 0), pady=(6, 0))
        self.daily_var = tk.BooleanVar()
        self.daily_check = ttk.Checkbutton(row, text="Search every day at", style="Panel.TCheckbutton",
                                           variable=self.daily_var, takefocus=False, command=self._set_update_time)
        self.daily_check.pack(side="left")
        self.time_var = tk.StringVar()
        self.time_box = ttk.Combobox(row, textvariable=self.time_var, values=[f"{hour:02}:00" for hour in range(24)],
                                     state="readonly", width=6, font=FONT)
        self.time_box.bind("<<ComboboxSelected>>", lambda _e: (self._set_update_time(), self.time_box.selection_clear()))
        self.time_box.pack(side="left", padx=(6, 0))
        self._show_update_time()
        row = tk.Frame(updates, bg=C["panel"])
        row.pack(fill="x", pady=(8, 0))
        self.update_button = ttk.Button(row, text="Check for updates", style="Panel.TButton", takefocus=False,
                                        command=self._check_updates)
        self.update_button.pack(side="left")
        self.update_result = label(row, "", fg="muted", bg="panel", font=FONT_SMALL)
        self.update_result.pack(side="left", padx=(10, 0))
        label(updates, f"You have JellyNeko {VERSION}. JellyNeko also searches once when it starts. It never downloads "
                       "an update by itself.", fg="dim", bg="panel", font=FONT_SMALL, wraplength=480
              ).pack(fill="x", pady=(6, 0))

        guide = card(frame, "Setup")
        guide.pack(fill="x", pady=(0, 8))
        label(guide, "Connect to another Jellyfin server, use another account or choose your libraries again. "
                     "Your current settings stay until you finish.",
              fg="dim", bg="panel", font=FONT_SMALL, wraplength=480).pack(fill="x", pady=(0, 6))
        ttk.Button(guide, text="Run setup again", style="Panel.TButton", takefocus=False,
                   command=self.open_setup).pack(anchor="w")

        files = card(frame, "Files")
        files.pack(fill="x")
        row = tk.Frame(files, bg=C["panel"])
        row.pack(fill="x")
        ttk.Button(row, text="Open config", style="Panel.TButton", takefocus=False,
                   command=lambda: _open(CONFIG_PATH)).pack(side="left")
        ttk.Button(row, text="Open folder", style="Panel.TButton", takefocus=False,
                   command=lambda: _open(APP_DIR)).pack(side="left", padx=6)
        label(files, "Advanced display templates, hover text, links and buttons are in config.toml. "
                     "Saved changes take effect without restarting.",
              fg="dim", bg="panel", font=FONT_SMALL, wraplength=480).pack(fill="x", pady=(6, 0))

    def _check_updates(self) -> None:
        """Search now, in the background. Works even if the automatic search is turned off."""
        self.update_button.configure(state="disabled")
        self.update_result.configure(text="Searching…", fg=C["muted"])
        result: dict = {}

        def search() -> None:
            try:
                result["version"] = newer_version()
            except (requests.RequestException, ValueError):
                pass   # no version: shown as not reachable below

        thread = threading.Thread(target=search, daemon=True)
        thread.start()

        def collect() -> None:
            if thread.is_alive():
                self.root.after(100, collect)
                return
            self.update_button.configure(state="normal")
            version = result.get("version")
            if version is None:
                self.update_result.configure(text="GitHub could not be reached. Try again later.", fg=C["amber"])
                return
            self.update_version = version
            self.update_result.configure(text=f"JellyNeko {version} is available." if version else
                                         "You have the newest version.", fg=C["amber"] if version else C["green"])
            self._show_version()

        collect()

    def _set_updates(self) -> None:
        prefs.set("check_updates", self.updates_var.get())
        if self.updates_var.get():
            self.on_check_updates()
        else:
            self.update_version = None
        self._show_update_time()
        self._show_version()

    def _set_update_time(self) -> None:
        prefs.set("update_daily", self.daily_var.get())
        prefs.set("update_time", self.time_var.get())
        self._show_update_time()
        self.on_update_time()

    def _show_update_time(self) -> None:
        """The daily search depends on the check mark above it."""
        self.daily_var.set(prefs.get("update_daily", True) is not False)
        self.time_var.set(daily_time())
        on = self.updates_var.get()
        self.daily_check.configure(state="normal" if on else "disabled")
        self.time_box.configure(state="readonly" if on and self.daily_var.get() else "disabled")

    def _build_sources(self, frame: tk.Frame) -> None:
        label(frame, "See where JellyNeko gets its data and open the related sites and local files.",
              fg="muted", font=FONT_SMALL, wraplength=550).pack(fill="x", pady=(0, 8))
        mapping = card(frame, "Anime list by Fribb")
        mapping.pack(fill="x", pady=(0, 8))
        label(mapping, "This list from the GitHub project Fribb/anime-lists tells JellyNeko which entry on MyAnimeList and AniList "
              "belongs to an anime season in Jellyfin. Without it, JellyNeko searches by title.",
              fg="muted", bg="panel", font=FONT_SMALL, wraplength=540).pack(fill="x")
        self.mapping_status = label(mapping, "", fg="muted", bg="panel", font=FONT_SMALL, wraplength=540)
        self.mapping_status.pack(fill="x", pady=(8, 6))
        row = tk.Frame(mapping, bg=C["panel"])
        row.pack(fill="x")
        ttk.Button(row, text="Open Fribb project", style="Panel.TButton", command=lambda: _open_url(
            "https://github.com/Fribb/anime-lists")).pack(side="left")
        ttk.Button(row, text="Open cache folder", style="Panel.TButton",
                   command=lambda: _open(CACHE_DIR)).pack(side="left", padx=6)
        self._build_options(frame, "sources")

        services = card(frame, "Services and websites")
        services.pack(fill="x", pady=(2, 8))
        for title, description, button_text, url in (
                ("Jellyfin", "Your own server. It tells JellyNeko what you are watching and knows the details.",
                 "Open your server", None),
                ("Discord", "Shows your activity. You only need the Developer Portal if you want to use your own Discord application.", "Open Developer Portal",
                 "https://discord.com/developers/applications"),
                ("MyAnimeList", "Anime covers, ratings and episode counts.", "Visit MAL", "https://myanimelist.net"),
                ("AniList", "Anime covers, ratings and episode counts.", "Visit AniList", "https://anilist.co"),
                ("TheMovieDB", "Movie and TV show covers and details, fetched through Jellyfin.", "Visit TMDB",
                 "https://www.themoviedb.org"),
                ("TheTVDB", "TV show covers and details, fetched through Jellyfin.", "Visit TVDB", "https://thetvdb.com"),
                ("wsrv.nl", "Crops covers to a square so they stay sharp in Discord. Not needed for covers from TMDB.", "Visit wsrv.nl",
                 "https://wsrv.nl")):
            item = tk.Frame(services, bg=C["panel"])
            item.pack(fill="x", pady=3)
            label(item, title, bg="panel", font=FONT_BOLD).pack(side="left")
            ttk.Button(item, text=button_text, style="Panel.TButton", command=lambda link=url: _open_url(
                link or self.config.value("jellyfin", "url"))).pack(side="right")
            label(services, description, fg="muted", bg="panel", font=FONT_SMALL,
                  wraplength=520).pack(fill="x", pady=(0, 3))

        files = card(frame, "Files on this PC")
        files.pack(fill="x")
        for title, path in (("App folder", APP_DIR), ("Config", CONFIG_PATH),
                            ("Logs", LOG_PATH), ("Backups", APP_DIR / "backups")):
            ttk.Button(files, text=f"Open {title.lower()}", style="Panel.TButton",
                       command=lambda target=path: _open(
                target if target.exists() else APP_DIR)).pack(side="left", padx=(0, 6))

        cleanup = card(frame, "Temporary data (cache)")
        cleanup.pack(fill="x", pady=(8, 0))
        label(cleanup, "Details, cover links and the Fribb anime list that JellyNeko saved to work faster. You can delete them safely and "
              "don't have to set anything up again: JellyNeko downloads what it needs by itself (the Fribb anime list "
              "only if its automatic updates are on). "
              "Settings, logs and backups stay.", fg="muted", bg="panel", font=FONT_SMALL,
              wraplength=540).pack(fill="x", pady=(0, 8))
        ttk.Button(cleanup, text="Delete temporary data…", style="Panel.TButton",
                   command=self._delete_cache).pack(anchor="w")

    def _delete_cache(self) -> None:
        if not dialogs.confirm(
                self.root, "Delete temporary data and restart?",
                "JellyNeko deletes its saved details, cover links, anime list and the entries under Problems. "
                "It downloads what it needs again.\n\n"
                "Your settings, logs and backups stay.\n\nJellyNeko restarts right away.",
                yes="Delete and restart"):
            return
        try:
            backup.schedule_cache_reset(APP_DIR)
        except (OSError, ValueError) as exc:
            dialogs.error(self.root, "Could not delete the temporary data", str(exc))
            return
        self.root.after(100, self.on_restart)

    def _refresh_source_status(self) -> None:
        self._last_source_refresh = time.monotonic()
        path = CACHE_DIR / "anime-list-mini.json"
        if not path.exists():
            self.mapping_status.configure(text="No list saved yet. It is downloaded when you play an anime.")
            return
        try:
            saved = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            age = time.time() - path.stat().st_mtime
        except OSError:
            self.mapping_status.configure(text="Saved list status is unavailable.")
            return
        update = "Will be updated when you play an anime" if age > 7 * 86400 else "Up to date"
        if not self.config.data.get("anime", {}).get("mapping_auto_update", True):
            update = "Automatic updates are off"
        self.mapping_status.configure(text=f"Saved {saved} · {update}")

    def _build_reset(self, frame: tk.Frame) -> None:
        label(frame, "Save a copy of your settings, restore an earlier copy, or start fresh.",
              fg="muted", font=FONT_SMALL, wraplength=550).pack(fill="x", pady=(0, 8))

        saved = card(frame, "Backups")
        saved.pack(fill="x", pady=(0, 8))
        label(saved, "Backups include settings and connections. Encrypted connections can only be restored "
                     "by the same Windows account on this PC.",
              fg="muted", bg="panel", font=FONT_SMALL, wraplength=520).pack(fill="x", pady=(0, 8))
        self.backup_choice = tk.StringVar()
        self.backup_list = ttk.Combobox(saved, textvariable=self.backup_choice, state="readonly", width=47)
        self.backup_list.pack(fill="x", pady=(0, 8))
        row = tk.Frame(saved, bg=C["panel"])
        row.pack(fill="x")
        ttk.Button(row, text="Create backup", style="Panel.TButton", command=self._create_backup).pack(side="left")
        self.restore_btn = ttk.Button(row, text="Restore selected backup", style="Panel.TButton",
                                      command=self._restore_backup)
        self.restore_btn.pack(side="left", padx=6)
        ttk.Button(row, text="Open backup folder", style="Panel.TButton",
                   command=lambda: self._open_backup_folder()).pack(side="left")

        retention = card(frame, "Backups to keep")
        retention.pack(fill="x", pady=(0, 8))
        line = tk.Frame(retention, bg=C["panel"])
        line.pack(fill="x")
        label(line, "Keep newest", bg="panel").pack(side="left", padx=(0, 8))
        self.backup_keep_var = tk.StringVar(value=str(backup.backup_limit(APP_DIR)))
        ttk.Spinbox(line, from_=1, to=100, width=5, textvariable=self.backup_keep_var).pack(side="left")
        label(line, "backups", bg="panel").pack(side="left", padx=8)
        ttk.Button(line, text="Apply", style="Panel.TButton", command=self._apply_backup_limit).pack(side="left")
        label(retention, "Older backup folders are deleted when you apply this limit or create a new backup. "
              "This cannot be undone.", fg="muted", bg="panel", font=FONT_SMALL,
              wraplength=520).pack(fill="x", pady=(6, 0))

        reset = card(frame, "Reset JellyNeko")
        reset.pack(fill="x")
        label(reset, "Start over as if JellyNeko had just been downloaded. This deletes all settings, connections, "
                     "saved data and logs. You can make a backup first.",
              fg="muted", bg="panel", font=FONT_SMALL, wraplength=520).pack(fill="x", pady=(0, 8))
        ttk.Button(reset, text="Reset everything…", style="Danger.TButton", command=self._reset_everything
                   ).pack(anchor="w")
        self.backup_msg = label(frame, "", fg="muted", font=FONT_SMALL, wraplength=550)
        self.backup_msg.pack(fill="x", pady=(8, 0))
        self._refresh_backups()

    @staticmethod
    def _backup_label(path) -> str:
        try:
            manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
            created = datetime.fromisoformat(manifest["created_at"]).astimezone()
            stamp = f"{created.day:02} {calendar.month_abbr[created.month]} {created.year}, {created:%H:%M:%S}"
            contents = "Settings + cache and logs" if manifest.get("includes_cache_logs") else "Settings only"
            return f"{stamp} · {contents}"
        except (OSError, ValueError, KeyError, TypeError):
            return path.name

    def _refresh_backups(self) -> None:
        current_name = getattr(self, "_backup_lookup", {}).get(self.backup_choice.get())
        self._backup_lookup = {}
        for path in backup.list_backups(APP_DIR):
            label_text = self._backup_label(path)
            if label_text in self._backup_lookup:
                label_text += f" · {path.name}"
            self._backup_lookup[label_text] = path.name
        names = list(self._backup_lookup)
        self.backup_list.configure(values=names)
        selected = next((title for title, folder in self._backup_lookup.items() if folder == current_name), None)
        self.backup_choice.set(selected or (names[0] if names else ""))
        self.restore_btn.configure(state="normal" if names else "disabled")

    def _open_backup_folder(self) -> None:
        folder = backup.backup_root(APP_DIR)
        folder.mkdir(parents=True, exist_ok=True)
        _open(folder)

    def _create_backup(self) -> None:
        try:
            path = backup.create_backup(APP_DIR)
        except (OSError, ValueError) as exc:
            dialogs.error(self.root, "Backup failed", str(exc))
            return
        self._refresh_backups()
        self.backup_choice.set(next(title for title, folder in self._backup_lookup.items() if folder == path.name))
        self.backup_msg.configure(text=f"Backup created: {self.backup_choice.get()}", fg=C["green"])

    def _apply_backup_limit(self) -> None:
        try:
            keep = int(self.backup_keep_var.get().strip())
            if not 1 <= keep <= 100:
                raise ValueError
        except ValueError:
            dialogs.error(self.root, "Invalid number", "Choose a number from 1 to 100.")
            return
        total = len(backup.list_backups(APP_DIR))
        if total > keep and not dialogs.confirm(
                self.root, "Delete older backups?", f"Keep the newest {keep} backups and delete up to {total - keep} "
                "older ones?\n\nThis cannot be undone.", yes="Delete older backups", danger=True):
            return
        if prefs.set("keep_backups", keep) is False or backup.backup_limit(APP_DIR) != keep:
            dialogs.error(self.root, "Save failed", "Could not save the backup limit.")
            return
        try:
            removed = backup.prune_backups(APP_DIR, keep)
        except (OSError, ValueError) as exc:
            dialogs.error(self.root, "Cleanup failed", str(exc))
            return
        self._refresh_backups()
        self.backup_msg.configure(text=f"Keeping the newest {keep} backups. Deleted {removed} older backups.",
                                  fg=C["green"])

    def _settings_files_changed(self) -> None:
        self.config._stamp = None
        self.config.credentials._mtime = None
        self.config.credentials._values.clear()
        self.config.reload_if_changed()
        for field in FIELDS:
            self.cred_vars[field.id].set(self._own_value(field))
        self._tests.clear()
        self.cred_msg.configure(text="Settings loaded", fg=C["green"])
        self._server_libs = []
        self._server_libs_for = None
        self._lib_drawn = None
        self._draw_libraries()
        self._refresh_options()
        self.backup_keep_var.set(str(backup.backup_limit(APP_DIR)))
        if self.section == "sources" and time.monotonic() - getattr(self, "_last_source_refresh", 0) > 15:
            self._refresh_source_status()
        self.autostart_var.set(autostart.is_enabled())
        self.tray_var.set(prefs.get("close_to_tray") is not False)
        self.last_page_var.set(bool(prefs.get("reopen_last_page")))
        self.updates_var.set(prefs.get("check_updates", True) is not False)
        if not self.updates_var.get():
            self.update_version = None
        self._show_update_time()
        self.on_update_time()
        self._show_version()
        self._show_close_note()
        self.worker.wake()

    def _restore_backup(self) -> None:
        name = self._backup_lookup.get(self.backup_choice.get())
        if not name or not dialogs.confirm(self.root, "Restore this backup?", f"{self.backup_choice.get()}\n\n"
                                           "Your current settings will be backed up first.", yes="Restore"):
            return
        try:
            safety, data_pending = backup.restore_backup(APP_DIR, backup.backup_root(APP_DIR) / name)
            self._settings_files_changed()
            autostart.set_enabled(bool(prefs.get("autostart", False)))
        except (OSError, ValueError, KeyError) as exc:
            dialogs.error(self.root, "Restore failed", str(exc))
            return
        self._refresh_backups()
        note = " Cache and logs will be restored on the next start." if data_pending else ""
        self.backup_msg.configure(text=f"Backup restored. Previous settings saved as {self._backup_label(safety)}.{note}",
                                  fg=C["green"])
        if data_pending:
            self._offer_restart("restore the backed-up cache and logs")

    def _offer_restart(self, reason: str) -> None:
        if dialogs.confirm(self.root, "Restart JellyNeko?", f"JellyNeko needs to restart to {reason}.",
                           yes="Restart now", no="Later"):
            self.root.after(100, self.on_restart)

    def _reset_everything(self) -> None:
        """Back to a fresh download. The files are removed by the next process, before it opens any of them."""
        choice, old_backups = dialogs.ask(
            self.root, "Reset everything?",
            "JellyNeko deletes all settings, connections, libraries, saved data and logs, turns off "
            "\"Start with Windows\", and restarts as if freshly downloaded.\n\n"
            "Back up and reset: saves everything first, so you can restore it later under Reset & backups.\n\n"
            "Delete without backup: this cannot be undone.",
            [("Cancel", None, ""), ("Delete without backup", "delete", "Danger"),
             ("Back up and reset", "backup", "Accent")],
            checkbox="Also delete my older backups")
        if choice is None:
            return
        try:
            saved = backup.create_backup(APP_DIR, include_cache_logs=True) if choice == "backup" else None
            autostart.set_enabled(False)   # removes the shortcut; if that fails, nothing has been deleted yet
            backup.schedule_full_reset(APP_DIR, delete_backups=old_backups, keep=saved.name if saved else None)
        except (OSError, ValueError, KeyError) as exc:
            dialogs.error(self.root, "Reset failed", str(exc))
            return
        self.root.after(100, self.on_restart)

    # --- Verhalten: Schalter aus options.py, schreiben direkt in die config.toml

    def _build_media_types(self, frame: tk.Frame) -> None:
        box = self._build_options(frame, "discord_name")["What friends see"].master
        mock = tk.Frame(box, bg=C["panel"])   # drawn like Discord, so it is clear where the text appears
        mock.pack(fill="x", padx=6, pady=(6, 0))
        self._friend_icon = ImageTk.PhotoImage(draw_icon(30))
        self.media_list_example = self._friend_example(mock, "Friend list", 0)
        self.media_friends_example = self._friend_example(mock, "Active Now", 1)
        label(frame, "Choose how each media type appears in Discord.",
              fg="muted", font=FONT_SMALL, wraplength=570).pack(fill="x", pady=(0, 5))
        row = tk.Frame(frame, bg=C["bg"])
        row.pack(fill="x", pady=(0, 6))
        self.media_kind = tk.StringVar(value="Anime")
        kind_box = ttk.Combobox(row, textvariable=self.media_kind, values=["Anime", "Movies", "TV shows"],
                                 state="readonly", width=16)
        kind_box.pack(side="left")
        kind_box.bind("<<ComboboxSelected>>", lambda _e: self._show_media_type())
        rows = self._build_options(frame, "media_types")
        self.media_option_boxes = {"anime": rows["Anime data"].master, "film": rows["Movie cover"].master,
                                   "serie": rows["TV show cover"].master}
        self.source_card = card(frame, "Data sources")
        self.source_card.pack(fill="x", pady=(0, 6))
        self.source_text = label(self.source_card, "", bg="panel", font=FONT_SMALL, wraplength=480)
        self.source_text.pack(fill="x")
        self.source_order = label(self.source_card, "", fg="dim", bg="panel", font=FONT_SMALL)
        self.source_cover = label(self.source_card, "", bg="panel", font=FONT_SMALL, wraplength=480)
        self.source_cover.pack(fill="x", pady=(5, 0))
        example = card(frame, "Example in Discord")
        example.pack(fill="x", pady=(0, 5))
        label(example, "PLAYING", fg="dim", bg="panel", font=("Segoe UI Semibold", 8)).pack(fill="x")
        self.media_example = label(example, "", bg="panel", font=FONT_EMOJI, wraplength=490)
        self.media_example.pack(fill="x")
        label(example, "PAUSED", fg="dim", bg="panel", font=("Segoe UI Semibold", 8)).pack(fill="x", pady=(5, 0))
        self.media_pause_example = label(example, "", bg="panel", font=FONT_EMOJI, wraplength=490)
        self.media_pause_example.pack(fill="x")
        self._build_options(frame, "emojis")
        self.media_advanced_btn = ttk.Button(frame, text="Advanced display settings ▸", style="Panel.TButton",
                                              command=self._toggle_media_advanced)
        self.media_advanced_btn.pack(anchor="w")
        self.media_advanced_box = card(frame)
        self.media_advanced_open = False
        advanced_rows: list[tk.Widget] = []   # highlighted by the help mark; filled below
        advanced_header = tk.Frame(self.media_advanced_box, bg=C["panel"])
        advanced_header.pack(fill="x", pady=(0, 5))
        label(advanced_header, "DISPLAY TEXT AND HOVER", fg="dim", bg="panel",
              font=("Segoe UI Semibold", 8)).pack(side="left")
        help_button(advanced_header, "Display text and hover",
                    "Use | to separate text parts. You can use fields such as {title}, {season}, {episode}, "
                    "{episode_title}, {year}, and {rating}. Empty parts disappear automatically. "
                    "Hover text appears when someone points to the cover or playback icon in Discord.",
                    advanced_rows).pack(side="right")
        self.media_vars = {}
        for key, title in (("zeile_1", "Title"), ("zeile_2", "Details"), ("zeile_2_pause", "Paused details")):
            line = tk.Frame(self.media_advanced_box, bg=C["panel"], highlightthickness=1,
                            highlightbackground=C["panel"])
            line._help_row = True
            line.pack(fill="x", pady=1)
            advanced_rows.append(line)
            label(line, title, bg="panel", width=17).pack(side="left")
            variable = tk.StringVar()
            ttk.Entry(line, textvariable=variable).pack(side="left", fill="x", expand=True)
            variable.trace_add("write", lambda *_: self._update_media_example())
            self.media_vars[key] = variable
        label(self.media_advanced_box, "HOVER TEXT IN DISCORD", fg="dim", bg="panel",
              font=("Segoe UI Semibold", 8)).pack(fill="x", pady=(9, 3))
        self.media_hover_vars = {}
        for key, title in (("cover", "Cover hover"), ("play", "Play icon hover"), ("pause", "Pause icon hover")):
            line = tk.Frame(self.media_advanced_box, bg=C["panel"], highlightthickness=1,
                            highlightbackground=C["panel"])
            line._help_row = True
            line.pack(fill="x", pady=1)
            advanced_rows.append(line)
            label(line, title, bg="panel", width=17).pack(side="left")
            variable = tk.StringVar()
            ttk.Entry(line, textvariable=variable).pack(side="left", fill="x", expand=True)
            variable.trace_add("write", lambda *_: self._update_media_example())
            self.media_hover_vars[key] = variable
        self.media_hover_preview = label(self.media_advanced_box, "", fg="muted", bg="panel",
                                         font=FONT_SMALL, wraplength=500)
        self.media_hover_preview.pack(fill="x", pady=(6, 0))
        self.media_links = label(self.media_advanced_box, "", fg="muted", bg="panel", font=FONT_SMALL, wraplength=500)
        self.media_links.pack(fill="x", pady=(8, 0))
        actions = tk.Frame(self.media_advanced_box, bg=C["panel"])
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(actions, text="Edit full configuration", style="Panel.TButton",
                   command=lambda: _open(CONFIG_PATH)).pack(side="left")
        ttk.Button(actions, text="Save display text", style="Panel.TButton",
                   command=self._save_media_type).pack(side="right")
        self.emoji_editor = EmojiEditor(self.media_advanced_box, self.config, self._emoji_sets_changed, help_button)
        self.emoji_editor.box.pack(fill="x")
        self.media_msg = label(frame, "", fg="muted", font=FONT_SMALL)
        self.media_msg.pack(fill="x", pady=(3, 0))
        self._show_media_type()

    def _emoji_sets_changed(self) -> None:
        self._show_option(next(o for o in OPTIONS if o.id == "anzeige.emoji_set"))
        self._update_media_example()
        self.worker.wake()

    def _toggle_media_advanced(self) -> None:
        self.media_advanced_open = not self.media_advanced_open
        self.media_advanced_btn.configure(text="Advanced display settings ▾" if self.media_advanced_open
                                           else "Advanced display settings ▸")
        if self.media_advanced_open:
            self.media_advanced_box.pack(fill="x", pady=(5, 0), before=self.media_msg)
        else:
            self.media_advanced_box.pack_forget()

    def _friend_example(self, parent: tk.Frame, title: str, column: int) -> tk.Label:
        """A small copy of the place in Discord; returns the text that depends on the setting."""
        parent.columnconfigure(column, weight=1, uniform="friends")
        place = tk.Frame(parent, bg=C["panel"])
        place.grid(row=0, column=column, sticky="ew", padx=(0, 5) if column == 0 else (5, 0))
        label(place, f"{title} in Discord", fg="dim", bg="panel", font=FONT_SMALL).pack(fill="x", pady=(0, 2))
        entry = tk.Frame(place, bg=C["field"], padx=8, pady=6)
        entry.pack(fill="x")
        label(entry, bg="field", image=self._friend_icon).pack(side="left", padx=(0, 8))
        label(entry, "You", fg="bright", bg="field", font=FONT_BOLD).pack(fill="x")
        text = label(entry, "", fg="muted", bg="field", font=FONT_SMALL)
        text.pack(fill="x")
        return text

    def _media_key(self) -> str:
        return {"Anime": "anime", "Movies": "film", "TV shows": "serie"}[self.media_kind.get()]

    def _show_media_type(self) -> None:
        kind = self._media_key()
        data = self.config.data[kind]
        self._media_loading = True
        for key, variable in self.media_vars.items():
            parts = data.get(key, [])
            variable.set(" | ".join(english_template_text(str(part)) for part in ([parts] if isinstance(parts, str) else parts)))
        hover = arten.view(self.config.data, kind)["hover"]
        self._media_hover_loaded = {}
        for key, variable in self.media_hover_vars.items():
            raw = hover.get(key, "")
            shown = " | ".join(english_template_text(str(part)) for part in raw) if isinstance(raw, list) else english_template_text(str(raw))
            variable.set(shown)
            self._media_hover_loaded[key] = shown
        self._media_loading = False
        links = data.get("links", {})
        buttons = data.get("buttons", [])
        self.media_links.configure(text="Buttons: " + (", ".join(button.get("label", "") for button in buttons) or "None")
                                   + ". Link targets are in the configuration file.")
        self._update_media_example()
        for box_kind, box in self.media_option_boxes.items():
            if box_kind == kind:
                box.pack(fill="x", pady=(0, 8), before=self.source_card)
            else:
                box.pack_forget()
        descriptions = {
            "anime": "Anime details and ratings come from MyAnimeList or AniList. The cover source can be chosen above.",
            "film": "Movie details (year, ratings, age rating, genres) come from Jellyfin. Posters use Jellyfin's "
                    "available remote images: TheMovieDb, then TheTVDB, then Fanart.",
            "serie": "TV show details (season, episode, title, ratings) come from Jellyfin. JellyNeko checks for a "
                     "season poster first, then a series poster. Remote image order: TheMovieDb, TheTVDB, Fanart.",
        }
        self.source_text.configure(text=descriptions[kind])
        if kind == "anime":
            self.source_order.pack(fill="x", pady=(3, 0), before=self.source_cover)
        else:
            self.source_order.pack_forget()
        self._show_cover_note()

    def _show_cover_note(self) -> None:
        """Say openly which covers go through another service."""
        square = self.config.data[self._media_key()].get("cover_vorschau") != "original"
        self.source_cover.configure(text=(
            "Covers that do not come from TMDB are cropped to a square by the free service wsrv.nl, so they stay sharp in "
            "Discord." if square else
            "Covers are sent as they are, without wsrv.nl. Tall posters look a little blurry in Discord."))

    def _update_media_example(self) -> None:
        if getattr(self, "_media_loading", False) or not hasattr(self, "media_example"):
            return
        kind = self._media_key()
        cfg = arten.view(self.config.data, kind)
        emoji_name = cfg["anzeige"]["emoji_set"]
        emoji = EmojiSet(cfg["emoji_sets"].get(emoji_name, {}))
        values = {"emoji": emoji, "titel": {"anime": "Example anime", "film": "Example movie",
                                               "serie": "Example TV show"}[kind],
                  "staffel": 1, "folge": 2, "folgentitel": "Episode title", "zaehler": " (2 of 12)",
                  "folgentitel_ganz": "Episode title", "folgen": 12, "kennung": None if kind == "film" else "S01E02",
                  "jahr": 2025, "rating": "8.5", "kritiker": "76%", "fsk": "PG-13", "genres": "Drama",
                  "position": "03:15", "laenge": "24:00", "tempo": "1.5x", "bibliothek": "My library",
                  "geraet": "My PC", "cover": "https://example.com/poster.jpg"}
        values["serie"] = values["titel"]
        values.update({english: values.get(german) for german, english in ENGLISH_PLACEHOLDERS.items()
                       if not german.startswith("emoji.")})
        separator = cfg["anzeige"]["trenner"]
        templates = {key: [part.strip() for part in variable.get().split("|") if part.strip()]
                     for key, variable in self.media_vars.items()}
        title = render_line(templates["zeile_1"], values, separator)
        details = render_line(templates["zeile_2"], values, separator)
        paused = render_line(templates["zeile_2_pause"], values, separator)
        verb = {"spielt": "Playing", "hoert": "Listening to"}.get(cfg["discord"]["typ"], "Watching")
        friends = render_line(cfg["discord"]["name"], values, separator) or "(=◕ᆽ◕=)"
        self.media_friends_example.configure(text=f"{verb} {friends}")
        self.media_list_example.configure(text={"zeile_1": title, "zeile_2": details}.get(
            cfg["discord"]["status_anzeige"], friends))
        self.media_example.configure(text=f"{title}\n{details}")
        self.media_pause_example.configure(text=f"{title}\n{paused}")
        hover_text = {key: render_line([part.strip() for part in variable.get().split("|") if part.strip()],
                                       values, separator)
                      for key, variable in self.media_hover_vars.items()}
        self.media_hover_preview.configure(text="Cover: {cover}\nPlay icon: {play}\nPause icon: {pause}".format(**hover_text))

    def _save_media_type(self) -> None:
        kind = self._media_key()
        try:
            for key, variable in self.media_vars.items():
                value = [english_template_text(part.strip()) for part in variable.get().split("|") if part.strip()]
                if not value:
                    raise ValueError("Title, Details and Paused details cannot be empty.")
                self.config.write(kind, key, value)
                self.config.data[kind][key] = value
            for key, variable in self.media_hover_vars.items():
                if variable.get() == self._media_hover_loaded[key]:
                    continue
                parts = [english_template_text(part.strip()) for part in variable.get().split("|") if part.strip()]
                value = parts if len(parts) > 1 else parts[0] if parts else ""
                self.config.write(f"{kind}.hover", key, value)
                self.config.data[kind].setdefault("hover", {})[key] = value
        except (OSError, ValueError) as exc:
            self.media_msg.configure(text=str(exc), fg=C["red_text"])
            return
        self.worker.wake()
        self._show_media_type()
        self.media_msg.configure(text="Display text saved.", fg=C["green"])

    def _build_verhalten(self, frame: tk.Frame) -> None:
        label(frame, "Choose when your Discord activity appears and how it follows your playback. Changes apply immediately.",
              fg="muted", font=FONT_SMALL, wraplength=560).pack(fill="x", pady=(0, 6))
        self._build_options(frame, "verhalten")

    def _build_meldungen(self, frame: tk.Frame) -> None:
        label(frame, "Get a message when an anime, movie, show or episode is not found. The Problems page shows why.",
              fg="muted", font=FONT_SMALL, wraplength=560).pack(fill="x", pady=(0, 6))
        rows = self._build_options(frame, "meldungen")
        ttk.Button(rows["When something is not found"].master, text="Test notification", style="Panel.TButton",
                   takefocus=False, command=self.on_test_alert).pack(anchor="e", pady=(9, 0))

    def _build_options(self, frame: tk.Frame, page: str) -> dict[str, tk.Frame]:
        """Alle Schalter dieser Einstellungs-Seite (options.py, Option.page), je Karte ein Kasten."""
        if not hasattr(self, "option_vars"):
            self.option_vars: dict[str, tk.Variable] = {}
            self.option_widgets: dict[str, tk.Widget] = {}
            self.option_msgs: dict[str, tk.Label] = {}
        rows: dict[str, tk.Frame] = {}
        for opt in (o for o in OPTIONS if o.page == page):
            if opt.card not in rows:
                box = card(frame, opt.card)
                box.pack(fill="x", pady=(0, 6))
                rows[opt.card] = tk.Frame(box, bg=C["panel"])
                rows[opt.card].pack(fill="x")
            self._build_option(rows[opt.card], opt)
        self.option_msgs[page] = label(frame, "", fg="muted", font=FONT_SMALL)
        self.option_msgs[page].pack(fill="x")
        return rows

    def _build_option(self, parent: tk.Frame, opt: Option) -> None:
        """One row per setting: name, input, and the help mark aligned on the right."""
        row = tk.Frame(parent, bg=C["panel"], padx=6, pady=3, highlightthickness=1, highlightbackground=C["panel"])
        row._help_row = True
        row.pack(fill="x")
        if opt.hint:
            help_button(row, opt.label, opt.hint, [row]).pack(side="right", padx=(10, 0))
        if opt.kind == "bool":
            var = tk.BooleanVar()
            widget = ttk.Checkbutton(row, text=opt.label, style="Panel.TCheckbutton", variable=var, takefocus=False,
                                     command=lambda: self._save_option(opt))
            widget.pack(side="left")
        else:
            font = tkfont.Font(font=FONT)
            name = tk.Frame(row, bg=C["panel"], height=font.metrics("linespace") + 8, width=8 + max(
                font.measure(o.label) for o in OPTIONS if o.kind != "bool"))
            name.pack_propagate(False)   # same width everywhere, so the inputs line up
            name.pack(side="left", padx=(0, 10))
            label(name, opt.label, bg="panel").pack(side="left")
            var = tk.StringVar()
            if opt.kind == "int":
                widget = ttk.Spinbox(row, from_=opt.lo, to=opt.hi, increment=1, width=5, textvariable=var,
                                     command=lambda: self._save_option(opt))
                for event in ("<Return>", "<FocusOut>"):
                    widget.bind(event, lambda _e: self._save_option(opt))
            else:
                widget = ttk.Combobox(row, textvariable=var, state="readonly", width=22, font=FONT_EMOJI)
                widget.bind("<<ComboboxSelected>>", lambda _e: (self._save_option(opt), widget.selection_clear()))
            widget.pack(side="left")
            if opt.unit:
                label(row, opt.unit, fg="muted", bg="panel").pack(side="left", padx=(6, 0))
        self.option_vars[opt.id] = var
        self.option_widgets[opt.id] = widget
        self._show_option(opt)

    def _option_now(self, opt: Option):
        """Aktueller Wert in der (geladenen) Config."""
        return self.config.data.get(opt.section, {}).get(opt.key)

    def _show_option(self, opt: Option) -> None:
        """Wert aus der Config ins Fenster – z. B. wenn die config.toml von Hand geändert wurde."""
        value, var = self._option_now(opt), self.option_vars[opt.id]
        if opt.kind == "bool":
            shown = bool(value)
        elif opt.kind == "int":
            shown = f"{value:g}" if isinstance(value, (int, float)) else str(value)
        else:
            names = opt.choice_names(self.config.data)
            self.option_widgets[opt.id].configure(values=list(names.values()))
            if isinstance(value, list):
                value = tuple(value) if len(value) != 1 else value[0]
            own = "Own text (config.toml)" if opt.id == "discord.name" else str(value)
            shown = names.get(str(value).casefold().replace(" ", ""), names.get(value, own))
        if var.get() != shown:
            var.set(shown)

    def _save_option(self, opt: Option) -> None:
        raw = self.option_vars[opt.id].get()
        try:
            if opt.kind == "bool":
                value = bool(raw)
            elif opt.kind == "int":
                number = float(str(raw).strip().replace(",", "."))
                if not opt.lo <= number <= opt.hi:
                    raise ValueError
                value = int(number) if number.is_integer() else number
            else:
                value = next(key for key, name in opt.choice_names(self.config.data).items() if name == raw)
                value = list(value) if isinstance(value, tuple) else value
        except (ValueError, StopIteration):
            self.option_msgs[opt.page].configure(text=f"{opt.label}: enter a value from {opt.lo:g} to {opt.hi:g}.", fg=C["amber"])
            self._show_option(opt)   # zurück auf den gespeicherten Wert
            return
        if value == self._option_now(opt):
            return
        try:
            self.config.write(opt.section, opt.key, value)
        except OSError as exc:
            self.option_msgs[opt.page].configure(text=f"Save failed: {exc}", fg=C["red_text"])
            return
        self.config.data.setdefault(opt.section, {})[opt.key] = value   # gleich anzeigen, Reload folgt
        self.worker.wake()
        if opt.id == "anime.mapping_auto_update":
            self._refresh_source_status()
        elif opt.id in ("anzeige.emoji_set", "discord.name"):
            self._update_media_example()
        elif opt.key == "cover_vorschau":
            self._show_cover_note()
        self.option_msgs[opt.page].configure(text=f"{opt.label} saved ✓", fg=C["green"])

    def _refresh_options(self) -> None:
        try:
            focus = self.root.focus_get()
        except KeyError:   # Tk-Eigenheit, solange die Auswahlliste aufgeklappt ist
            return
        for opt in OPTIONS:
            if self.option_widgets[opt.id] is not focus:   # nicht reinfunken, während jemand tippt
                self._show_option(opt)

    def _toggle_autostart(self) -> None:
        if self.autostart_var.get() != autostart.is_enabled():
            self.on_toggle_autostart()
        self.autostart_var.set(autostart.is_enabled())

    # ---------- Anzeigen / Verstecken ----------

    def show(self, page: str | None = None) -> None:
        self.root.deiconify()
        theme.dark_titlebar(self.root)
        if page:
            self.select(page)
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()
        self._refresh_now()

    def hide(self) -> None:
        self.root.withdraw()
        if not prefs.get("reopen_last_page"):
            self.select("status")

    def close(self) -> None:
        """The X button. The first time, the user decides what it does."""
        if prefs.get("close_to_tray") is None:
            autostart_on = autostart.is_enabled()
            done, (to_tray, with_windows) = dialogs.ask(
                self.root, "Before you close this window",
                "What should JellyNeko do? You can change this later under Settings → General.",
                [("Cancel", False, ""), ("Save and close", True, "Accent")], cancel=False,
                options=[("Keep running in the tray when I close the window", True, ""),
                         ("Start with Windows", autostart_on,
                          "JellyNeko puts a normal shortcut in your Windows Startup folder. It does not add a registry "
                          "entry. Untick this at any time to remove the shortcut.")])
            if not done:
                return
            self._set_close_to_tray(to_tray)
            if with_windows != autostart_on:
                self.on_toggle_autostart()
        if prefs.get("close_to_tray"):
            self.hide()
        else:
            self.on_quit()

    def _set_close_to_tray(self, on: bool) -> None:
        prefs.set("close_to_tray", on)
        self.tray_var.set(on)
        self._show_close_note()

    def _show_version(self) -> None:
        """Bottom right: the version, and whether it is the newest one. Without an answer, only the number."""
        new = self.update_version
        text, color, icon = ((VERSION, "dim", None) if new is None else
                             (f"{new} available", "amber", status_icons.UPDATE) if new else
                             (f"{VERSION} · Up to date", "dim", status_icons.OK))
        self.version_note.configure(text=f" {text}", fg=C[color], cursor="hand2" if new else "",
                                    image=status_icons.photo(self.version_note, icon, 14) if icon else "")

    def _show_close_note(self) -> None:
        self.close_note.configure(text="Closing this window quits JellyNeko" if prefs.get("close_to_tray") is False else
                                  "JellyNeko keeps running in the tray when you close it · Right-click the cat icon to quit")

    # ---------- Aktualisieren (jede Sekunde, nur solange sichtbar) ----------

    def _refresh_now(self) -> None:
        if self._job:
            self.root.after_cancel(self._job)
        self._refresh()

    def _refresh(self) -> None:
        self._job = None
        if self.root.state() == "withdrawn":
            return   # im Tray: gar nichts tun – show() startet das wieder
        self._job = self.root.after(1000, self._refresh)   # first, so an error below does not stop the updates
        self._show_version()
        st = self.worker.status
        count = sum(self.problems.counts())
        self.tab_buttons["zuordnung"].configure(text=f"Problems ({count})" if count else "Problems")
        if self.page == "status":
            self._refresh_status(st)
        elif self.page == "zuordnung":
            self._draw_problems()
        elif self.page == "einstellungen":
            self._refresh_settings(st)
        elif self.page == "protokoll":
            self._draw_log(self.full_log, compact=False)


def _open(path) -> None:
    try:
        os.startfile(path)
    except OSError:
        pass   # z. B. nicht_gefunden.log gibt es noch nicht


def _open_url(url: str) -> None:
    """Use the default Windows URL handler instead of a Python browser chooser."""
    if not url or not url.startswith(("https://", "http://")):
        return
    try:
        os.startfile(url)
    except OSError:
        pass
