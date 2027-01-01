"""Klebt alles zusammen: Tray-Symbol, Statusfenster, Worker, Logging, nur-eine-Instanz."""

import ctypes
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pystray

from . import autostart, leftovers, prefs, sound, theme
from .config import CONFIG_PATH, LOG_PATH, MISSING_LOG_PATH, ConfigStore
from .icon import draw_icon
from .problems import HINT
from .updates import UpdateCheck
from .window import StatusWindow
from .worker import Worker

log = logging.getLogger("jellyneko")

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
for _fn in (_k32.CreateMutexW, _k32.CreateEventW, _k32.OpenEventW):
    _fn.restype = ctypes.c_void_p  # Handles sind 64-bit
_k32.SetEvent.argtypes = _k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
_k32.WaitForSingleObject.restype = ctypes.c_uint32
MUTEX_NAME = "Local\\JellyNeko.Instance"
_mutex = None
SHOW_EVENT = "Local\\JellyNeko.Show"
NIIF_WARNING, NIIF_NOSOUND = 0x2, 0x10   # Windows-Meldung: Warn-Symbol, ohne Windows-Ton (wir spielen unseren)
QUIT_LIMIT = 12                           # seconds – after that JellyNeko ends even if something is stuck
ALERT_DELAY = 1500                        # ms – mehrere neue Meldungen kurz hintereinander = EINE Windows-Meldung


class MemoryLog(logging.Handler):
    """Hält die letzten Log-Zeilen fürs Statusfenster."""

    def __init__(self, size: int = 300) -> None:
        super().__init__()
        self.lines: deque[str] = deque(maxlen=size)
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))
        self.count += 1


def setup_logging() -> MemoryLog:
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    memory = MemoryLog()
    file = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    for handler in (memory, file):
        handler.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(memory)
    root.addHandler(file)

    # Ausführliche Meldungen zu nicht gefundenen Animes landen NUR in nicht_gefunden.log,
    # im normalen Log steht dazu eine kurze Warnung (siehe anime.py, _report).
    missing = RotatingFileHandler(MISSING_LOG_PATH, maxBytes=300_000, backupCount=1, encoding="utf-8")
    missing.setFormatter(logging.Formatter("%(asctime)s  %(message)s\n", "%Y-%m-%d %H:%M"))
    missing_log = logging.getLogger("jellyneko.nicht_gefunden")
    missing_log.addHandler(missing)
    missing_log.propagate = False

    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)
    return memory


def already_running() -> bool:
    """True, wenn JellyNeko schon läuft. Dann wird dort das Statusfenster geöffnet."""
    global _mutex
    _mutex = _k32.CreateMutexW(None, False, MUTEX_NAME)  # bleibt offen, solange das Tool läuft
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return False
    event = _k32.OpenEventW(0x0002, False, SHOW_EVENT)  # EVENT_MODIFY_STATE
    if event:
        _k32.SetEvent(event)
        _k32.CloseHandle(event)
    return True


def end_process(wait: float = 4) -> None:
    """Give open work (mainly removing the tray icon) a moment, then end for certain.

    Ending Python normally can, very rarely, get stuck while Tkinter and the tray shut down. JellyNeko would then
    keep running without a window or an icon.
    """
    limit = time.monotonic() + wait
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and not thread.daemon:
            thread.join(max(0.0, limit - time.monotonic()))
    logging.shutdown()
    os._exit(0)


def _force_quit() -> None:
    time.sleep(QUIT_LIMIT)
    log.warning("Shutting down took too long; JellyNeko was ended.")
    os._exit(0)


class App:
    def __init__(self, autostarted: bool) -> None:
        self.memory_log = setup_logging()
        self.autostarted = autostarted
        self.tasks: queue.Queue = queue.Queue()   # Aufträge aus anderen Threads an das Fenster

        self.config = ConfigStore()
        self.new_config = self.config.ensure_exists()
        self.config.reload_if_changed()

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # scharfe Schrift bei Skalierung > 100 %
        except (AttributeError, OSError):
            pass
        theme.dark_menus()                        # dunkles Rechtsklick-Menü – muss VOR dem Tray-Symbol passieren
        self.root = tk.Tk()
        self.root.report_callback_exception = self._window_error
        self.root.withdraw()                      # sofort unsichtbar -> ab ins Tray
        self.worker = Worker(self.config, on_change=self._on_status)
        self.window = StatusWindow(self.root, self.worker, self.memory_log, self.toggle_sharing, self.toggle_autostart,
                                   on_test_alert=self.test_alert, on_restart=self.restart,
                                   on_quit=self.quit)
        self.updates = UpdateCheck(lambda version: self.tasks.put(lambda: self._on_update(version)))
        self.window.on_check_updates = self.updates.search_now
        self.window.on_update_time = self.updates.reschedule
        self.window.hide()
        self._alerts: list = []                   # neue Zuordnungs-Meldungen, die gleich gemeldet werden
        self._menu_version = 0                    # Stand der Meldungen, mit dem das Tray-Menü gebaut wurde
        self.worker.problems.on_new = lambda problem: self.tasks.put(lambda: self._on_problem(problem))
        self._tray_state = None
        self.tray = pystray.Icon("JellyNeko", draw_icon(64, "idle"), "JellyNeko", self._menu())

    # ---------- Start / Ende ----------

    def run(self) -> None:
        log.info("JellyNeko started%s. Config: %s", " (autostart)" if self.autostarted else "", CONFIG_PATH)
        try:
            autostart.sync()                      # renew the shortcut if JellyNeko was moved
        except OSError as exc:
            log.warning("Could not check autostart: %s", exc)
        self.tray.run_detached()
        self.worker.start()
        self.updates.start()
        threading.Thread(target=leftovers.clean, daemon=True).start()
        threading.Thread(target=self._wait_for_show_signal, daemon=True).start()

        if self.config.missing() or not self.config.data["jellyfin"]["bibliotheken"]:
            log.info("Setup is not finished.")
            skipped = prefs.get("setup_skipped", False)
            if not (skipped and self.autostarted):
                self.window.show()
            if not skipped:
                self.root.after(300, lambda: self.window.open_setup(welcome=True))
        elif not self.autostarted:
            self.root.after(1500, lambda: self._notify("Running in the tray (=◕ᆽ◕=). Click the cat icon for status."))

        self.root.after(200, self._process_tasks)
        self.root.mainloop()

    def quit(self) -> None:
        log.info("Shutting down…")
        threading.Thread(target=_force_quit, daemon=True).start()
        self.worker.stop()
        self.worker.join(timeout=5)
        self.tray.stop()
        self.root.destroy()

    def restart(self) -> None:
        """Start a second process that waits until this one releases its single-instance mutex."""
        command = [sys.executable]
        frozen = getattr(sys, "frozen", False)
        if not frozen:
            command.append(str(Path(__file__).resolve().parent.parent / "main.py"))
        command += ["--restart-wait", str(os.getpid())]
        env = os.environ.copy()
        if frozen:
            # A onefile child otherwise inherits our _MEI extraction directory. The old
            # bootloader deletes it on exit, leaving the restarted process without stdlib.
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        subprocess.Popen(command, close_fds=True, env=env)
        self.quit()

    # ---------- Tray ----------

    def _menu(self) -> pystray.Menu:
        item = pystray.MenuItem
        return pystray.Menu(
            item("Open status", lambda: self.tasks.put(self.window.show), default=True),
            item(self._problems_label, lambda: self.tasks.put(lambda: self.window.show("zuordnung"))),
            item("Pause sharing", lambda: self.tasks.put(self.toggle_sharing), checked=lambda _: not self.worker.sharing),
            item("Open config", lambda: os.startfile(CONFIG_PATH)),
            item("Start with Windows", self.toggle_autostart, checked=lambda _: autostart.is_enabled()),
            pystray.Menu.SEPARATOR,
            item("Quit", lambda: self.tasks.put(self.quit)),
        )

    def toggle_sharing(self) -> None:
        self.worker.set_sharing(not self.worker.sharing)
        self.tray.update_menu()

    def toggle_autostart(self) -> None:
        on = not autostart.is_enabled()
        try:
            autostart.set_enabled(on)
        except OSError as exc:
            log.warning("Could not change autostart: %s", exc)
            return
        log.info("Start with Windows is %s.", "on" if on else "off")
        self.tray.update_menu()
        self._notify("JellyNeko will start with Windows." if on else "Start with Windows is off.")

    def _notify(self, text: str, title: str = "JellyNeko", warning: bool = False) -> None:
        """Windows-Meldung. warning=True: Warn-Symbol und OHNE Windows-Ton – der kommt aus [meldungen] ton."""
        try:
            if warning and hasattr(self.tray, "_message"):   # pystray kann von sich aus keine Flags setzen
                from pystray._util import win32
                self.tray._message(win32.NIM_MODIFY, win32.NIF_INFO, szInfo=text[:255], szInfoTitle=title[:63],
                                   dwInfoFlags=NIIF_WARNING | NIIF_NOSOUND)
            else:
                self.tray.notify(text, title)
        except Exception:  # Benachrichtigungen sind nur Deko
            pass

    def _on_update(self, version: str) -> None:
        """Only shown in the window: no notification, no change to the tray icon. "" means up to date."""
        if prefs.get("check_updates", True) is not False:
            if version and version != self.window.update_version:
                log.info("JellyNeko %s is available.", version)
            self.window.update_version = version

    # ---------- Zuordnungs-Meldungen (problems.py) ----------

    def _problems_label(self, _item=None) -> str:
        problems, hints = self.worker.problems.counts()
        return f"Problems ({problems + hints})" if problems + hints else "Problems"

    def _on_problem(self, problem) -> None:
        """Neue Meldung (aus dem Worker, hier schon im Fenster-Thread). Kurz sammeln, dann EINMAL melden."""
        if problem.info.level == HINT and not self._alert_cfg().get("auch_hinweise"):
            return
        self._alerts.append(problem)
        if len(self._alerts) == 1:
            self.root.after(ALERT_DELAY, self._alert)

    def _alert(self) -> None:
        alerts, self._alerts = self._alerts, []
        if not alerts:
            return
        cfg = self._alert_cfg()
        if cfg.get("windows", True):
            if len(alerts) == 1:
                title, text = alerts[0].title, alerts[0].headline
            else:
                title = f"{len(alerts)} titles with missing details"
                text = "\n".join(dict.fromkeys(p.headline for p in alerts))
            self._notify(f"{text}\nRight-click the cat icon and choose Problems to see why.", f"⚠ {title}", warning=True)
        sound.play(cfg.get("ton"))

    def test_alert(self) -> None:
        """„Testmeldung“ im Fenster: so sieht/hört es sich an."""
        cfg = self._alert_cfg()
        if cfg.get("windows", True):
            self._notify("Example show S01E02\nThis is how JellyNeko tells you that something was not found.",
                         "⚠ Test notification", warning=True)
        sound.play(cfg.get("ton"))

    def _alert_cfg(self) -> dict:
        return self.config.data.get("meldungen") or {}

    def _on_status(self, status) -> None:
        """Vom Worker-Thread: Tray-Symbol und Tooltip passend zum Zustand setzen."""
        if status.config != "OK" or not status.jellyfin_ok or not status.discord_ok:
            state, tip = "error", "Issue — click for details"
        elif status.line_1:
            state, tip = ("ok", status.line_1) if status.sharing else ("idle", "Sharing paused")
        else:
            state, tip = "idle", "Ready; nothing is playing"
        title = f"JellyNeko – {tip}"[:120]
        if (state, title) != self._tray_state:
            self._tray_state = (state, title)
            self.tray.icon = draw_icon(64, state)
            self.tray.title = title

    # ---------- Threads -> Fenster ----------

    @staticmethod
    def _window_error(kind, error, trace) -> None:
        """Errors in the window belong in the log; the .exe has no console."""
        if "application has been destroyed" not in str(error):   # a dialog was open while quitting
            log.error("Window error", exc_info=(kind, error, trace))

    def _process_tasks(self) -> None:
        while not self.tasks.empty():
            task = self.tasks.get_nowait()
            try:
                task()
            except Exception:   # one failed action must not disable the tray menu
                log.exception("Window action failed")
            if task == self.quit:   # Fenster ist weg -> nicht mehr neu planen
                return
        if self._menu_version != self.worker.problems.version:   # „Zuordnung (N)“ im Tray-Menü aktuell halten
            self._menu_version = self.worker.problems.version
            self.tray.update_menu()
        self.root.after(200, self._process_tasks)

    def _wait_for_show_signal(self) -> None:
        """Wartet darauf, dass jemand die .exe nochmal startet -> Fenster zeigen."""
        event = _k32.CreateEventW(None, False, False, SHOW_EVENT)
        while True:
            if _k32.WaitForSingleObject(event, 0xFFFFFFFF) == 0:
                self.tasks.put(self.window.show)
