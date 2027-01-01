"""Die Hauptschleife: Server fragen -> Aktivität bauen -> an Discord schicken. Läuft im Hintergrund-Thread."""

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace

import requests

from . import arten
from .anime import AnimeLookup
from .problems import ProblemStore
from .config import CACHE_DIR, ConfigStore
from .discord_ipc import DiscordError, DiscordIPC
from .info import MediaInfo
from .jellyfin import JellyfinClient, Playback, SeenSession
from .media import MediaLookup
from .media_check import MediaCheck
from .presence import build_activity
from .speed import PauseCheck, SpeedMeter

log = logging.getLogger(__name__)

# Discord nimmt nur eine begrenzte Zahl Updates an (dokumentiert: 5 pro 20 s). Mehr werden
# nicht geschickt, sondern eine Runde später – dann gleich mit dem neuesten Stand.
RATE_LIMIT, RATE_WINDOW = 5, 20.0


@dataclass
class Status:
    """Momentaufnahme für Statusfenster und Tray. Wird immer komplett ersetzt (thread-sicher)."""

    config: str = "Loading…"
    jellyfin: str = "Not connected yet"
    jellyfin_ok: bool = False
    discord: str = "Not connected yet"
    discord_ok: bool = False
    sharing: bool = True
    line_1: str = ""
    line_2: str = ""
    speed: float | None = None
    info: str = "Nothing is playing."
    sessions: list[SeenSession] = field(default_factory=list)
    anime: list[tuple] = field(default_factory=list)   # [(Name, ok, Kurztext, Rolle)], siehe AnimeLookup.services


class Worker(threading.Thread):
    def __init__(self, config: ConfigStore, on_change=None) -> None:
        super().__init__(daemon=True, name="worker")
        self.config = config
        self.on_change = on_change or (lambda status: None)
        self.status = Status()
        self.sharing = True
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._jellyfin: JellyfinClient | None = None
        self._discord: DiscordIPC | None = None
        self.problems = ProblemStore(CACHE_DIR / "matching.json")   # Zuordnungs-Meldungen (Fenster „Zuordnung“)
        # Eine Quelle pro Art-Quelle (arten.ANIME / arten.JELLYFIN) – siehe _find()
        self._anime = AnimeLookup(CACHE_DIR, self.problems)   # Anime: MyAnimeList/AniList
        self._media = MediaLookup(CACHE_DIR)                  # Film & Serie: Jellyfin + Poster
        self._check = MediaCheck(self.problems)               # Film & Serie: was fehlt und warum
        self._sent: dict | None = None      # zuletzt an Discord geschickte Aktivität
        self._sends: deque[float] = deque(maxlen=RATE_LIMIT)   # wann die letzten Updates rausgingen
        self._throttled = False              # gerade gedrosselt (nur einmal ins Log)
        self._last_shown = 0.0               # wann zuletzt eine Wiedergabe angezeigt wurde (Folgenwechsel-Puffer)
        self._gap_since: float | None = None  # seit wann nichts läuft, während die Anzeige stehen bleibt
        # Seit wann pausiert (pro Folge). Bleibt auch über Aussetzer hinweg gemerkt (Server kurz weg,
        # PC aus dem Standby) – sonst käme eine längst ausgeblendete Pause für weitere 20 Min. zurück.
        self._paused_since: dict[str, float] = {}
        self._speed = SpeedMeter()
        self._pause_check = PauseCheck()
        self._next_discord_try = 0.0

    # ---------- Steuerung von außen ----------

    def set_sharing(self, on: bool) -> None:
        self.sharing = on
        log.info("Discord sharing %s.", "resumed" if on else "paused")
        self._wake.set()

    def wake(self) -> None:
        """Sofort eine Runde drehen (z. B. nachdem im Fenster Zugangsdaten gespeichert wurden)."""
        self._wake.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()

    # ---------- Schleife ----------

    def run(self) -> None:
        failed = None
        while not self._stop_event.is_set():
            try:
                self._tick()
                failed = None
            except Exception as exc:  # darf den Thread nie beenden
                if repr(exc) != failed:   # the same error every few seconds would flood the log
                    failed = repr(exc)
                    log.exception("Unexpected error")
                    self._show_failure()
            self._wake.wait(self._interval())
            self._wake.clear()
        self._clear_discord()
        log.info("Stopped.")

    def _interval(self) -> float:
        try:
            return max(1.0, float(self.config.data["jellyfin"]["abfrage_intervall"]))
        except (KeyError, TypeError, ValueError):   # typo in config.toml
            return 3.0

    def _show_failure(self) -> None:
        self.status = replace(self.status, config="Something went wrong. Details are in the log.")
        try:
            self.on_change(self.status)
        except Exception:
            log.exception("Could not show the error")

    def _tick(self) -> None:
        status = replace(self.status, sharing=self.sharing, speed=None)

        if self.config.reload_if_changed():
            self._jellyfin = None                      # mit neuen Daten neu verbinden
            app_id = str(self.config.data["discord"]["application_id"])
            if self._discord and self._discord.client_id != app_id:
                self._clear_discord()
            for problem in arten.problems(self.config.data):
                log.warning("config.toml: %s", problem)
        cfg = self.config.data

        missing = self.config.missing()
        if missing:
            status.config = self.config.error or "Setup is not finished. Still missing: " + ", ".join(missing)
            status.info = "Waiting for connection details."
            self._clear_discord()
            return self._publish(status, activity=None, discord=False)
        # Tippfehler in der Config: anzeigen, aber mit der letzten guten Config weiterlaufen
        status.config = f"{self.config.error} — continuing with the last valid settings" if self.config.error else "OK"

        self._anime.configure(self.config.value("mal", "client_id"), cfg["anime"]["quelle"],
                              cfg["anime"].get("cover_quelle", "hauptquelle"),
                              cfg["anime"].get("mapping_auto_update", True))
        playback, status.sessions = self._ask_jellyfin(cfg, status)
        if not cfg["jellyfin"]["bibliotheken"]:
            status.line_1 = status.line_2 = ""
            status.info = "No libraries selected."
            self._last_shown = 0.0
            self._gap_since = None
            return self._publish(status, activity=None)
        activity = None
        if playback:
            if self._gap_since is not None:            # Puffer hat gegriffen -> im Log nachvollziehbar
                log.info("Nothing played for %.0f s – keeping the display (episode change buffer).", time.time() - self._gap_since)
                self._gap_since = None
            self._pause_check.correct(playback)        # falsches Pause-Flag des Players ausbügeln
            art = arten.art_of(playback, cfg)          # Anime, Film oder Serie – entscheidet alles Weitere
            look = arten.view(cfg, art)                # Zeilen, Links & Buttons dieser Art
            info = self._find(playback, art)
            paused_since = None                         # seit wann pausiert (für die Uhr in Discord)
            if playback.paused:
                paused_since = self._paused_since.setdefault(playback.item_id, time.time())
            else:
                self._paused_since.clear()             # es läuft wieder -> alte Pausen sind erledigt
            speed = self._speed.update(playback) if cfg["discord"]["tempo_erkennen"] else 1.0
            status.speed = speed
            activity = build_activity(playback, info, look, paused_since, speed)
            status.line_1 = activity.get("details", "")
            status.line_2 = activity.get("state", "")
            status.info = self._describe(playback, art, info, speed)
            activity = self._apply_pause_rules(playback, activity, look, status)
            if not self.sharing:
                status.info = "Sharing paused from the tray. " + status.info
                activity = None
            if activity:
                self._last_shown = time.time()
        else:
            activity = self._hold(cfg, status)

        self._publish(status, activity)

    def _hold(self, cfg: dict, status: Status) -> dict | None:
        """Es läuft nichts – aber vielleicht nur ganz kurz.

        Zwischen zwei Folgen meldet Jellyfin für einen Moment „nichts“ (meist genau eine Abfrage lang).
        Würde die Anzeige dann sofort entfernt, verschwindet sie in Discord kurz und baut sich neu auf.
        Deshalb bleibt die letzte Anzeige noch ein paar Sekunden stehen ([discord] folgenwechsel_puffer).
        Hilft nebenbei auch, wenn der Server mal eine Abfrage lang nicht antwortet.
        """
        left = float(cfg["discord"]["folgenwechsel_puffer"] or 0) - (time.time() - self._last_shown)
        if self._sent is not None and self.sharing and left > 0:
            if self._gap_since is None:
                self._gap_since = time.time()
            if status.jellyfin_ok:
                status.info = f"Nothing is playing; keeping the activity for {left:.0f} more seconds between episodes."
            return self._sent   # unverändert -> es wird nichts an Discord geschickt
        self._gap_since = None
        status.line_1 = status.line_2 = ""
        if status.jellyfin_ok:
            status.info = "Nothing shareable is playing."
        return None

    def _ask_jellyfin(self, cfg: dict, status: Status):
        jf = cfg["jellyfin"]
        try:
            if self._jellyfin is None:
                self._jellyfin = JellyfinClient(jf["url"], jf["api_key"])
            playback, seen = self._jellyfin.find_playback(jf["benutzer"], jf["geraet"], jf["bibliotheken"])
        except (requests.RequestException, PermissionError, ValueError) as exc:
            if isinstance(exc, requests.ConnectionError):
                msg = f"Cannot reach server ({jf['url']}). Check the address and server."
            elif isinstance(exc, requests.Timeout):
                msg = "Server timed out"
            else:
                msg = f"Error: {exc}"
            if status.jellyfin != msg:
                log.warning("Jellyfin: %s", msg)
            status.jellyfin, status.jellyfin_ok = msg, False
            status.info = "Server unavailable."
            return None, []
        if not status.jellyfin_ok:
            log.info("Connected to Jellyfin (%s).", jf["url"])
        status.jellyfin, status.jellyfin_ok = f"Connected ({jf['url']})", True
        return playback, seen

    def _apply_pause_rules(self, pb, activity: dict, cfg: dict, status: Status) -> dict | None:
        """Pause: ggf. gar nicht zeigen bzw. nach X Minuten ausblenden."""
        if not pb.paused:
            return activity
        since = self._paused_since[pb.item_id]   # in _tick gesetzt
        dc = cfg["discord"]
        if not dc["bei_pause_anzeigen"]:
            status.info = "Paused playback is hidden by your settings."
            return None
        limit = float(dc["pause_ausblenden_nach"] or 0) * 60
        if limit and time.time() - since >= limit:
            status.info = f"Paused for over {dc['pause_ausblenden_nach']} minutes; hidden until playback resumes."
            return None
        if limit:
            left = int((limit - (time.time() - since)) / 60) + 1
            status.info += f"  (Paused; hidden in about {left} minutes)"
        return activity

    def _find(self, pb: Playback, art: str) -> MediaInfo | None:
        """Cover & Co. aus der Quelle DIESER Art – nie aus einer anderen.
        Anime -> MyAnimeList/AniList , Film & Serie -> Jellyfin + Poster. Beide melden, was nicht gefunden wurde."""
        if arten.ARTEN[art].source == arten.ANIME:
            info = self._anime.find(pb)
            if info and self.config.data.get("anime", {}).get("cover_quelle") == "jellyfin":
                poster = self._media.find(pb, self._jellyfin)
                if poster.cover:
                    info.cover = poster.cover
            return info
        info = self._media.find(pb, self._jellyfin)
        self._check.check(pb, art, info)
        return info

    @staticmethod
    def _describe(pb, art: str, info: MediaInfo | None, speed: float) -> str:
        where = f"{pb.device} / {pb.client}"
        lib = f"Library '{pb.library}'" if pb.library else "Unknown library"
        found = info.label if info else "No MyAnimeList/AniList match"
        return f"{where} • {lib} • {arten.ARTEN[art].label} • {found} • Speed {speed:g}x"

    # ---------- Discord ----------

    def _publish(self, status: Status, activity: dict | None, discord: bool = True) -> None:
        if discord:
            self._update_discord(activity, status)
        status.anime = self._anime.services()
        self.status = status
        self.on_change(status)

    def _update_discord(self, activity: dict | None, status: Status) -> None:
        """Schickt nur, wenn sich wirklich etwas geändert hat – und nie öfter, als Discord es annimmt."""
        if self._discord is None:
            self._discord = DiscordIPC(self.config.data["discord"]["application_id"])

        if not self._discord.connected:
            if time.time() < self._next_discord_try:
                return
            try:
                self._discord.connect()
                log.info("Connected to Discord (%s).", self._discord.user or "?")
                self._sent = None
            except DiscordError as exc:
                self._next_discord_try = time.time() + 10
                if status.discord != str(exc):
                    log.warning("Discord: %s", exc)
                status.discord, status.discord_ok = str(exc), False
                return

        status.discord, status.discord_ok = f"Connected as {self._discord.user or '?'}", True
        if not _changed(self._sent, activity):
            return
        now = time.time()
        if activity and len(self._sends) == RATE_LIMIT and now - self._sends[0] < RATE_WINDOW:
            # zu viele Updates gerade – nächste Runde nochmal (Entfernen geht immer sofort)
            if not self._throttled:
                log.info("Discord: many changes at once – next update in about %.0f s (max. %d per %g s).",
                         RATE_WINDOW - (now - self._sends[0]), RATE_LIMIT, RATE_WINDOW)
                self._throttled = True
            return
        try:
            self._discord.set_activity(activity)
            self._sends.append(now)
            self._throttled = False
            if _summary(activity) != _summary(self._sent):
                log.info("Discord: %s", _summary(activity))
            else:   # nur Fortschrittsbalken verschoben (gespult, Tempo) – nicht jedes Mal ins Log
                log.debug("Discord: adjusted progress")
            self._sent = activity
        except DiscordError as exc:
            log.warning("Discord: %s", exc)
            status.discord, status.discord_ok = str(exc), False

    def _clear_discord(self) -> None:
        """Aktivität entfernen und Verbindung schließen."""
        if self._discord and self._discord.connected and self._sent is not None:
            try:
                self._discord.set_activity(None)
            except DiscordError:
                pass
        if self._discord:
            self._discord.close()
        self._discord = None
        self._sent = None


def _summary(activity: dict | None) -> str:
    """Kurzfassung fürs Log: "Zeile 1 | Zeile 2"."""
    return f"{activity.get('details')} | {activity.get('state')}" if activity else "Activity cleared"


def _changed(old: dict | None, new: dict | None) -> bool:
    """Zeitstempel verschieben sich jede Abfrage minimal – erst ab 5 s Abweichung (Spulen) zählt das."""
    if old is None or new is None:
        return old is not new
    a, b = dict(old), dict(new)
    ta, tb = a.pop("timestamps", None), b.pop("timestamps", None)
    if a != b or (ta is None) != (tb is None):
        return True
    if not ta:
        return False
    return ta.keys() != tb.keys() or any(abs(ta[k] - tb[k]) > 5000 for k in ta)
