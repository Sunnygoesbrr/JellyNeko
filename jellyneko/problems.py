"""Meldungen auf der Seite „Problems“: was bei Anime, Filmen und Serien nicht gefunden wurde.

Jede Meldung hat ALLES, was man zum Reparieren braucht: Anime, Folge, Folgentitel, Originaltitel,
Datei, Jellyfin-ID, IDs von Serie und Folge, Kandidaten mit MAL-/AniList-ID, was in Discord fehlt
und wie man es löst. „Kopieren“ im Fenster gibt genau diesen Text – fertig zum Weiterschicken.

Im Fenster steht nur das Einfache (simple_rows), alles andere unter Details (rows).

Landet an drei Stellen:
  - Fenster → Seite „Problems“ (Liste mit Details / Kopieren / Suche / Erledigt)
  - Windows-Meldung + Ton (einstellbar: [meldungen] in der config.toml bzw. „Einstellungen → Meldungen“)
  - nicht_gefunden.log (derselbe Text, als Verlauf)
Offene Meldungen stehen in cache/zuordnung.json und überstehen Neustarts. Wird dieselbe Folge später
sauber zugeordnet (z. B. nach neuer NFO), verschwindet ihre Meldung von selbst.

Neue Art Meldung? Unten in KINDS eintragen und in anime.py bzw. media_check.py melden.
"""

import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger(__name__)

PROBLEM, HINT = "problem", "hinweis"
# Betrifft die ganze Staffel, nicht eine Folge -> EINE Meldung pro Staffel (sonst pingt jede Folge neu)
SEASON_WIDE = {"nichts"}
SHOW_WIDE = {"not_recognized", "no_cover"}   # one entry for the whole show
NFO_LINES = ('<uniqueid type="myanimelist">MAL-ID</uniqueid>\n'
             '<uniqueid type="myanimelist_episode">EPISODE IN ENTRY</uniqueid>')
MEDIA = {"anime": "Anime", "film": "Movie", "serie": "TV show"}   # names as in arten.py


@dataclass(frozen=True)
class Kind:
    title: str          # Überschrift ({media} = Anime, Movie oder TV show)
    level: str          # PROBLEM = Windows-Meldung + Ton · HINT = nur im Fenster (außer [meldungen] auch_hinweise)
    missing: str        # was deshalb in Discord fehlt
    cause: str = ""     # mögliche Ursache in einfachen Worten
    advice: str = ""    # was man tun kann, ebenso einfach
    fix: str = ""       # genaue Anleitung für Fortgeschrittene, nur unter Details


_DETAILS = " Details shows how to link the right entry yourself."
KINDS = {
    # ---------- Anime (anime.py) ----------
    "nichts": Kind(
        "{media} not found", PROBLEM, "Cover, rating, year, links and episode count",
        "The title in Jellyfin may differ from the title on MyAnimeList and AniList, or they do not list it.",
        "Check the title in Jellyfin." + _DETAILS,
        "Add the MAL ID to the episode or movie NFO:\n" + NFO_LINES),
    "special": Kind(
        "Special not found", PROBLEM, "The special's own cover, rating and episode count; the show's are used",
        "MyAnimeList and AniList may list this special under another title, or not at all.",
        "Check the episode title in Jellyfin." + _DETAILS,
        "Add the special's MAL ID and its episode number to the episode NFO:\n" + NFO_LINES),
    "kein_titel": Kind(
        "Special has no title", PROBLEM, "The special's own cover, rating and episode count; the show's are used",
        "Jellyfin has no title for this special, so JellyNeko cannot search for it.",
        "Add the episode title in Jellyfin.",
        "Set an episode title or add the MAL ID to the NFO:\n" + NFO_LINES),
    "nfo_id": Kind(
        "Saved anime ID not found", PROBLEM, "Possibly nothing; JellyNeko searched by title instead",
        "The anime ID in the NFO file may have a typo, or the entry was removed.",
        "Correct the ID in the NFO file, then scan the library in Jellyfin.",
        "Check the NFO ID for typos or a removed or merged entry."),
    "nfo_folge": Kind(
        "Episode number does not fit", PROBLEM, "Episode count (x of y)",
        "The NFO file has a higher episode number than this anime has episodes.",
        "Correct the episode number or anime ID in the NFO file, then scan the library in Jellyfin.",
        'Check <uniqueid type="myanimelist_episode"> or the MAL ID.'),
    "nfo_ohne_folge": Kind(
        "Episode number missing", HINT, "Episode count (x of y)",
        "The NFO file has an anime ID but does not say which episode this is.",
        "Nothing is broken. Details shows how to add the number.",
        'Add this to the NFO:\n<uniqueid type="myanimelist_episode">EPISODE IN ENTRY</uniqueid>'),
    "backup": Kind(
        "Found on the second source", HINT, "Nothing",
        "Your main anime source does not list this title, so the other one was used.",
        "You don't need to do anything.",
        "No action required. Optionally add the MAL ID to the NFO."),
    # ---------- Movies and TV shows (media_check.py, which adds the exact cause and advice) ----------
    "not_recognized": Kind("{media} not found", PROBLEM, "Cover, rating, genres and links"),
    "no_number": Kind("Episode number missing", PROBLEM, "Episode number, title and count"),
    "episode_unknown": Kind("Episode not found", PROBLEM, "The real episode title"),
    "no_cover": Kind("No cover found", HINT, "Cover"),
}


@dataclass
class Problem:
    code: str                         # Schlüssel in KINDS
    series: str                       # Serie bzw. Film, wie in Jellyfin
    kind: str = "Episode"             # "Episode" oder "Movie"
    season: int | None = None
    episode: int | None = None
    episode_title: str | None = None
    original_title: str | None = None
    path: str | None = None           # Datei auf dem Server
    item_id: str | None = None        # Jellyfin-ID (z. B. für die API: entsperren / neu einlesen)
    series_ids: dict = field(default_factory=dict)   # IDs der Serie in Jellyfin (Tvdb, Tmdb, AniList …)
    own_ids: dict = field(default_factory=dict)      # IDs der Folge bzw. des Films (aus der NFO)
    detail: str = ""                  # was genau, z. B. "MyAnimeList 99999999"
    searched: list = field(default_factory=list)     # wonach gesucht wurde
    candidates: list = field(default_factory=list)   # was geprüft wurde – mit IDs zum Aussuchen
    near: list = field(default_factory=list)         # Name passt, gehört aber zu einer anderen Serie
    shown: str = ""                   # was stattdessen in Discord steht
    media: str = "anime"              # Art: anime, film oder serie (siehe arten.py)
    cause: str = ""                   # genauere Ursache als in KINDS
    advice: str = ""                  # genauerer Rat als in KINDS
    first: float = field(default_factory=time.time)  # zuerst gesehen
    last: float = field(default_factory=time.time)   # zuletzt gesehen
    count: int = 1                    # wie oft schon (über Neustarts hinweg)

    @classmethod
    def from_playback(cls, code: str, pb, **details) -> "Problem":
        episode = pb.kind == "Episode"
        return cls(
            code=code, series=pb.title, kind=pb.kind,
            season=pb.season if episode else None, episode=pb.episode if episode else None,
            episode_title=pb.episode_title if episode else None, original_title=pb.original_title,
            path=pb.path, item_id=pb.item_id,
            series_ids=dict(pb.provider_ids) if episode else {},
            own_ids=dict(pb.episode_ids if episode else pb.provider_ids),
            **details,
        )

    @property
    def info(self) -> Kind:
        return KINDS.get(self.code) or Kind(self.code, PROBLEM, "")

    @property
    def title(self) -> str:
        return self.info.title.format(media=MEDIA.get(self.media, "Title"))

    @property
    def where(self) -> str:
        """"S00E04" bei Folgen, "" bei Filmen."""
        if self.kind != "Episode" or self.season is None:
            return ""
        return f"S{self.season:02}" + (f"E{self.episode:02}" if self.episode is not None else "")

    @property
    def place(self) -> str:
        """Welche Folge (bzw. Staffel, siehe SEASON_WIDE) oder welcher Film – gleiche Stelle = gleiche Meldung."""
        where = self.where
        if self.code in SEASON_WIDE and self.season:
            where = where[:3]   # "S01E05" -> "S01"
        elif self.code in SHOW_WIDE:
            where = ""
        elif self.code == "no_number":
            where = self.item_id or ""   # without a number, only the file tells episodes apart
        return f"{self.kind}|{self.series}|{where}"

    @property
    def key(self) -> str:
        return f"{self.place}|{self.code}"

    @property
    def headline(self) -> str:
        """Eine Zeile für die Windows-Meldung: "One-Punch Man S00E04 – Der Ninja, der viel zu verkorkst ist"."""
        name = " ".join(p for p in (self.series, self.where) if p)
        return f"{name} – {self.episode_title}" if self.episode_title else name

    def simple_rows(self) -> list[tuple[str, str]]:
        """What everyone needs to know, in plain words. Everything technical is in rows()."""
        file = re.split(r"[\\/]", self.path or "")[-1] if self.media != "anime" and self.info.level == PROBLEM else ""
        rows = [
            (MEDIA.get(self.media, "Title"), self.series),
            ("Episode", " – ".join(p for p in (self.where, self.episode_title) if p)
             if self.code not in SHOW_WIDE else ""),
            ("File", file),
            ("Missing in Discord", self.info.missing),
            ("Possible cause", self.cause or self.info.cause),
            ("What to do", self.advice or self.info.advice),
        ]
        return [(name, value) for name, value in rows if value]

    @property
    def search(self) -> tuple[str, str]:
        """(site, address) to look the title up by hand."""
        name = quote(self.series)
        if self.media == "anime":
            return "MAL", f"https://myanimelist.net/anime.php?q={name}&cat=anime"
        if self.kind == "Movie":
            return "TMDB", f"https://www.themoviedb.org/search/movie?query={name}"
        return "TVDB", f"https://thetvdb.com/search?query={name}"

    def rows(self) -> list[tuple[str, str]]:
        """(Bezeichnung, Wert) – leere fallen weg. Genau so steht es im kopierten Text."""
        episode = self.kind == "Episode"
        anime = self.media == "anime"
        own = _ids(self.own_ids) or ("none (no <uniqueid> in the NFO)" if episode and anime else "none")
        site, address = self.search
        rows = [
            (MEDIA.get(self.media, "Title"), self.series if episode or not anime else f"{self.series} (movie)"),
            ("Episode", " – ".join(p for p in (self.where, self.episode_title) if p)),
            ("Original title", self.original_title or ""),
            ("File", self.path or ""),
            ("Jellyfin ID", self.item_id or ""),
            ("Series IDs", _ids(self.series_ids) or ("none" if episode and not anime else "")),
            ("Episode IDs" if episode else "Movie IDs", own),
            ("Details", self.detail),
            ("Searched for", " · ".join(f'"{s}"' for s in self.searched)),
            ("Candidates", "\n".join(self.candidates)),
            ("Other series", "\n".join(self.near)),
            ("Shown", self.shown),
            ("Missing", self.info.missing),
            ("Cause", self.cause or self.info.cause),
            ("Fix", self.info.fix or self.advice),
            (f"{site} search", address),
        ]
        return [(name, value) for name, value in rows if value]

    def text(self) -> str:
        """Der ganze Block – für „Kopieren“ und nicht_gefunden.log."""
        rows = self.rows()
        width = max(len(name) for name, _ in rows) + 1
        icon = "⚠" if self.info.level == PROBLEM else "ℹ"
        seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.last))
        lines = [f"{icon} {self.title}  ({seen}{f', {self.count}×' if self.count > 1 else ''})"]
        for name, value in rows:
            first, *more = value.splitlines()
            lines.append(f"  {name + ':':<{width}}  {first}")
            lines += [f"  {'':<{width}}  {line}" for line in more]
        return "\n".join(lines)


def _ids(ids: dict) -> str:
    """{"Tvdb": "293088", "myanimelist": "31772"} -> "Tvdb 293088 · myanimelist 31772"."""
    return " · ".join(f"{name} {value}" for name, value in ids.items() if value)


class ProblemStore:
    """Offene Meldungen – thread-sicher (Worker schreibt, Fenster liest). path=None -> nur im Speicher."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.on_new = lambda problem: None   # app.py: Windows-Meldung + Ton
        self.version = 0                     # zählt jede Änderung – das Fenster zeichnet nur dann neu
        self._lock = threading.Lock()
        self._items: dict[str, Problem] = self._load()

    def report(self, problem: Problem) -> bool:
        """Neue Meldung -> True (und on_new). Schon bekannt -> Zeit, Anzahl und Details auffrischen."""
        with self._lock:
            old = self._items.get(problem.key)
            if old:
                problem.first, problem.count = old.first, old.count + 1
            self._items[problem.key] = problem
            self._changed()
        if not old:
            self.on_new(problem)
        return not old

    def settle(self, pb, codes: set[str]) -> None:
        """Nach einer Zuordnung von pb (Playback): Meldungen dieser Stelle, die diesmal NICHT mehr kamen, sind erledigt."""
        with self._lock:
            done = [p for p in self._items.values()
                    if p.code not in codes and p.place == Problem.from_playback(p.code, pb).place]
            for problem in done:
                del self._items[problem.key]
            if done:
                self._changed()
        for problem in done:
            log.info("Problem solved: %s – %s", problem.title, problem.headline)

    def remove(self, key: str) -> None:
        with self._lock:
            if self._items.pop(key, None):
                self._changed()

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._changed()

    def items(self) -> list[Problem]:
        """Neueste zuerst."""
        with self._lock:
            return sorted(self._items.values(), key=lambda p: p.last, reverse=True)

    def counts(self) -> tuple[int, int]:
        """(Probleme, Hinweise)."""
        with self._lock:
            problems = sum(p.info.level == PROBLEM for p in self._items.values())
            return problems, len(self._items) - problems

    # ---------- Datei ----------

    def _changed(self) -> None:
        self.version += 1
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(p) for p in self._items.values()], ensure_ascii=False, indent=1),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("Could not save the problem list: %s", exc)

    def _load(self) -> dict[str, Problem]:
        if not self.path:
            return {}
        try:
            entries = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        known = {f.name for f in fields(Problem)}
        items = {}
        for entry in entries if isinstance(entries, list) else []:
            try:
                problem = Problem(**{k: v for k, v in entry.items() if k in known})
            except TypeError:
                continue   # kaputter Eintrag -> weglassen
            items[problem.key] = problem
        return items
