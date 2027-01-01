"""Findet zur Wiedergabe den passenden Anime-Eintrag (pro Staffel) und holt Cover, Rating & Links.

Nur für die Art „Anime“ (siehe arten.py) – Filme & Serien kommen nie hierher (die haben media.py).

Zwei Quellen: MyAnimeList und AniList. Welche zuerst gefragt wird, steht in der config.toml
([anime] quelle). Die andere ist automatisch das Backup. Ohne MAL-Client-ID gibt es nur AniList.

Ablauf:
 0. Feste IDs:   Stehen MAL-/AniList-ID in der NFO der Folge bzw. des Films (siehe NFO_MAL_KEYS),
                 gelten die – ohne jede Suche. Nur wenn es den Eintrag nicht gibt, geht es mit 1. weiter.
 1. IDs finden:  Zuordnungsliste (Fribb/anime-lists: TVDB-/TMDB-ID + Staffel -> MAL- UND AniList-ID),
                 sonst IDs direkt aus Jellyfin (Plugins), sonst Titelsuche (in Quellen-Reihenfolge).
 2. Laden:       Daten aus der bevorzugten Quelle; klappt das nicht, aus der anderen.
                 Fehlt die ID für eine Quelle, wird sie über die andere nachgeschlagen (idMal).
Specials (Staffel 0) laufen extra, siehe _special(): dort entscheidet der Folgentitel.
Ergebnisse werden in cache/ gespeichert, damit nicht jedes Mal neu gesucht wird.
"""

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

from .info import MediaInfo
from .jellyfin import Playback
from .problems import Problem, ProblemStore

log = logging.getLogger(__name__)
# Eigene Datei nicht_gefunden.log (siehe app.py): alles, was nicht sauber zugeordnet werden konnte.
missing_log = logging.getLogger("jellyneko.nicht_gefunden")

MAPPING_URL = "https://raw.githubusercontent.com/Fribb/anime-lists/master/anime-list-mini.json"
ANILIST_API = "https://graphql.anilist.co"
MAL_API = "https://api.myanimelist.net/v2"
MAL_FIELDS = "alternative_titles,num_episodes,mean,start_season,genres,studios,main_picture,media_type"
MAPPING_MAX_AGE = 7 * 86400   # Zuordnungsliste wöchentlich aktualisieren
MAPPING_MAX_BYTES = 25_000_000
MEDIA_MAX_AGE = 3 * 86400     # Rating & Co. alle 3 Tage auffrischen
SEARCH_MAX_AGE = 86400        # Titelsuche (auch "nichts gefunden") 1 Tag merken

MAL, ANILIST = "myanimelist", "anilist"
SOURCE_NAMES = {MAL: "MyAnimeList", ANILIST: "AniList"}

# Feste IDs aus der NFO (Jellyfin übernimmt jedes <uniqueid type="…"> als Provider-ID). Groß/klein egal.
#   <uniqueid type="myanimelist">31772</uniqueid>        welcher Eintrag
#   <uniqueid type="anilist">21416</uniqueid>            optional, sonst über MAL nachgeschlagen
#   <uniqueid type="myanimelist_episode">3</uniqueid>    Folge IN diesem Eintrag -> Zähler "3/6"
# Weitere Schreibweisen einfach in die Listen schreiben.
NFO_MAL_KEYS = ("myanimelist", "mal")
NFO_ANILIST_KEYS = ("anilist",)
NFO_EPISODE_KEYS = ("myanimelist_episode", "mal_episode", "anilist_episode")

# Nummer am Ende eines Special-Titels: "Date Movie 01", "OVA #2", "Picture Drama - Ep. 3"
SPECIAL_NUMBER = re.compile(r"[\s#:–-]*(?:ep(?:isode)?\.?|folge|part|teil|vol\.?)?\s*(\d+)\s*$", re.IGNORECASE)
# Staffel + Folge am Ende: "Kanokari Call S02E16" -> wie "Kanokari Call 2 16" (S01 = ohne Staffelzahl)
SPECIAL_SXXEYY = re.compile(r"[\s#:–-]*S(\d{1,2})\s*E(\d+)\s*$", re.IGNORECASE)
# Füllwörter, die Jellyfin/TVDB gern anhängt, die Datenbanken aber nicht im Namen haben ("Petit Special").
# Weitere einfach dazuschreiben.
SPECIAL_FILLER = re.compile(r"\b(?:specials?|sp|extras?|bonus|omake|ova|oad|ona|collab(?:oration)?|crossover)\b",
                            re.IGNORECASE)
# Staffelnummer am Ende eines Special-Namens: "Date Movie 2", "Petit S3", "Kanokari Call Season 2", "Petit 2nd Season"
SEASON_SUFFIX = re.compile(r"^(.*?)[\s:–-]*(?:(?:season|staffel|part|teil|s)\s*)?(\d{1,2})(?:st|nd|rd|th)?(?:\s*season)?$",
                           re.IGNORECASE)

MEDIA_FIELDS = """
  id idMal siteUrl averageScore meanScore seasonYear genres episodes
  title { romaji english }
  startDate { year }
  coverImage { extraLarge large }
  studios(isMain: true) { nodes { name } }
"""


@dataclass
class Match:
    """Ergebnis der Suche (nur IDs), bevor Cover & Co. geholt werden."""

    anilist_id: int | None = None
    mal_id: int | None = None
    offset: int = 0
    special: tuple[str, int | None] | None = None   # (Special-Name, Folge darin)
    nfo: bool = False                                # IDs stammen aus der NFO (nicht gesucht)

    def __bool__(self) -> bool:
        return bool(self.anilist_id or self.mal_id)

    def label(self) -> str:
        """Fürs Protokoll: "MyAnimeList 31772, AniList 21416"."""
        ids = [(MAL, self.mal_id), (ANILIST, self.anilist_id)]
        return ", ".join(f"{SOURCE_NAMES[s]} {i}" for s, i in ids if i)


@dataclass
class AnimeInfo(MediaInfo):
    """Ein MAL-/AniList-Eintrag. source benennt die Datenquelle für Rating, Folgenzahl & Co.
    Gemeinsame Felder (Cover, Wertung, Folgen, Special-Name …) siehe info.MediaInfo."""

    anilist_id: int | None = None
    mal_id: int | None = None
    names: list[str] = field(default_factory=list)   # Namen des Eintrags, englischer zuerst

    def links(self) -> dict[str, str]:
        """-> Platzhalter {anilist_url} und {mal_url}."""
        return {name: url for name, url in (("anilist", self.anilist_url), ("mal", self.mal_url)) if url}

    @property
    def label(self) -> str:
        return f"{self.source} #{self.source_id}"

    @property
    def anilist_url(self) -> str | None:
        return f"https://anilist.co/anime/{self.anilist_id}" if self.anilist_id else None

    @property
    def mal_url(self) -> str | None:
        return _mal_url(self.mal_id) if self.mal_id else None

    @property
    def source_id(self) -> int | None:
        return self.mal_id if self.source == SOURCE_NAMES[MAL] else self.anilist_id

    @property
    def url(self) -> str | None:
        """Link der Quelle, aus der die Daten kommen."""
        first = self.mal_url if self.source == SOURCE_NAMES[MAL] else self.anilist_url
        return first or self.mal_url or self.anilist_url


class AnimeLookup:
    def __init__(self, cache_dir: Path, problems: ProblemStore | None = None) -> None:
        self.problems = problems or ProblemStore()          # Zuordnungs-Meldungen (Fenster „Zuordnung“)
        self._codes: set[str] = set()                       # Meldungen der gerade laufenden Zuordnung
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_file = cache_dir / "anilist.json"     # Name historisch – enthält auch MAL-Daten
        self._cache: dict = self._load_json(self._cache_file) or {}
        self._index: dict | None = None
        self._lookups: dict[str, AnimeInfo | None] = {}   # pro Folge/Film nur einmal suchen
        self._blocked_until = 0.0                          # AniList Rate-Limit
        self._mal_blocked_until = 0.0
        self._reported: set[str] = set()                   # jedes Problem nur einmal pro Programmstart melden
        self._mal_client_id = ""
        self._prefer = MAL
        self._cover_prefer = "hauptquelle"
        self._auto_update_mapping = True
        # Zustand der Dienste fürs Statusfenster: Name -> (ok, Kurztext). ok: True/False/None (= aus/unbekannt)
        self.health: dict[str, tuple[bool | None, str]] = {
            "AniList": (None, "Ready"),
            "MyAnimeList": (None, "Off — no client ID"),
        }

    # ---------- Einstellungen (vom Worker bei jeder Runde gesetzt) ----------

    def configure(self, mal_client_id: str, prefer: str, cover_prefer: str = "hauptquelle",
                  mapping_auto_update: bool = True) -> None:
        """Ändert sich eine Quelle, werden gemerkte Ergebnisse vergessen -> sofort neu laden."""
        prefer = MAL if str(prefer).casefold().replace(" ", "") in (MAL, "mal") else ANILIST
        cover_prefer = str(cover_prefer).casefold().replace(" ", "")
        if cover_prefer not in ("hauptquelle", MAL, ANILIST, "jellyfin"):
            cover_prefer = "hauptquelle"
        mapping_auto_update = bool(mapping_auto_update)
        if (mal_client_id, prefer, cover_prefer, mapping_auto_update) == (
                self._mal_client_id, self._prefer, self._cover_prefer, self._auto_update_mapping):
            return
        self._mal_client_id, self._prefer, self._cover_prefer = mal_client_id, prefer, cover_prefer
        if mapping_auto_update != self._auto_update_mapping:
            self._index = None
        self._auto_update_mapping = mapping_auto_update
        self._mal_blocked_until = 0.0
        self._lookups.clear()
        self._reported.clear()
        self.health["MyAnimeList"] = (None, "Ready") if mal_client_id else (None, "Off — no client ID")

    @property
    def order(self) -> list[str]:
        """Quellen in Reihenfolge. MAL geht nur mit Client-ID."""
        if not self._mal_client_id:
            return [ANILIST]
        return [MAL, ANILIST] if self._prefer == MAL else [ANILIST, MAL]

    def services(self) -> list[tuple[str, bool | None, str, str]]:
        """Für das Statusfenster: [(Name, ok, Kurztext, Rolle)] – Rolle "Hauptquelle", "Backup" oder ""."""
        roles = {SOURCE_NAMES[s]: ("Main source" if i == 0 else "Second source") for i, s in enumerate(self.order)}
        return [(name, *self.health[SOURCE_NAMES[s]], roles.get(name, ""))
                for s in (MAL, ANILIST) for name in [SOURCE_NAMES[s]]]

    # ---------- öffentlich ----------

    def find(self, pb: Playback) -> AnimeInfo | None:
        key = (f"{pb.kind}:{pb.title}:{pb.season}:{pb.episode}:{pb.episode_title}:"
               f"{sorted(pb.provider_ids.items())}:{sorted(pb.episode_ids.items())}")
        if key not in self._lookups:
            self._codes = set()
            try:
                match, info = self._match(pb)
                if info:
                    info.episode_offset = match.offset
                    if match.special:
                        info.special_name, info.special_episode = match.special
                        if info.special_episode is None and info.episodes == 1:
                            info.special_episode = 1   # "Petit Special" ohne Nummer, Eintrag hat nur 1 Folge -> Folge 1
                self._lookups[key] = info
            except requests.RequestException as exc:
                log.warning("MyAnimeList/AniList unavailable: %s", exc)
                return None  # nicht merken, nächstes Mal neu versuchen
            info = self._lookups[key]
            via = " (ID from NFO)" if info and match.nfo else ""
            log.info("%s for '%s'%s: %s", info.source if info else "Anime data", pb.title, via,
                     info.url if info else "not found")
            if not info:
                self._report("nichts", pb, detail=f"searched: {self._sources_text()}",
                             shown="Jellyfin title only – no poster or links")
            # Was diesmal nicht mehr gemeldet wurde, ist erledigt (z. B. nach neuer NFO)
            self.problems.settle(pb, self._codes)
        return self._lookups[key]

    # ---------- IDs finden ----------

    def _match(self, pb: Playback) -> tuple[Match, AnimeInfo | None]:
        """Erst die festen IDs aus der NFO, sonst Zuordnungsliste & Suche."""
        nfo, episode = _nfo_ids(pb)
        if nfo:
            info = self._load(nfo)
            if info:
                if pb.kind == "Episode" and pb.season == 0:
                    nfo.special = _nfo_special(pb, info, episode)
                self._check_nfo_episode(pb, info, nfo, episode)
                return nfo, info
            self._report("nfo_id", pb, detail=f"{nfo.label()} – neither MyAnimeList nor AniList recognize it",
                         shown="Regular search result")
        match = self._resolve(pb)
        return match, (self._load(match) if match else None)

    def _check_nfo_episode(self, pb: Playback, info: AnimeInfo, nfo: Match, episode: int | None) -> None:
        """Passt die Folgennummer aus der NFO zum Eintrag? Sonst stimmt der Zähler (x/y) nicht."""
        total, entry = info.episodes or 0, f"{info.source} entry {info.source_id}"
        if episode and total and episode > total:
            self._report("nfo_folge", pb, detail=f"NFO says episode {episode}, but the {entry} has only {total}",
                         shown=f"{info.url} – episode count is wrong or missing")
        elif nfo.special and nfo.special[1] is None and total > 1:
            self._report("nfo_ohne_folge", pb, detail=f"the {entry} has {total} episodes – which one is it?",
                         shown=f"{info.url} – no episode count")

    def _resolve(self, pb: Playback) -> Match:
        if pb.kind == "Episode" and pb.season == 0:
            return self._special(pb)
        match = self._map(pb)
        if match:
            return match
        for source in self.order:
            if source == MAL and (pb.season or 1) <= 1:   # bei "Titel Season 2" ist die MAL-Suche zu unsicher
                series = _norm(pb.title)
                mal_id = self._mal_search([pb.title], lambda t: series in t)
                if mal_id:
                    return Match(mal_id=mal_id)
            if source == ANILIST:
                anilist_id = self._search_id(pb)
                if anilist_id:
                    return Match(anilist_id=anilist_id)
        return Match()

    # ---------- Laden ----------

    def _load(self, match: Match) -> AnimeInfo | None:
        """Daten aus der ersten Quelle, die klappt. Die IDs der anderen werden mit eingetragen (für Links)."""
        mal_id, anilist_id = match.mal_id, match.anilist_id
        info, error = None, None
        for source in self.order:
            try:
                if source == MAL:
                    if not mal_id and anilist_id:
                        mal_id = (self._anilist_raw(anilist_id) or {}).get("idMal")
                    info = self._mal_media(mal_id) if mal_id else None
                else:
                    if not anilist_id and mal_id:
                        anilist_id = self._anilist_id_for_mal(mal_id)
                    info = self._media(anilist_id) if anilist_id else None
            except requests.RequestException as exc:
                error = exc
                log.warning("%s unavailable; trying the other source: %s", SOURCE_NAMES[source], exc)
            if info:
                break
        if not info:
            if error:
                raise error
            return None
        info.mal_id = info.mal_id or mal_id
        info.anilist_id = info.anilist_id or anilist_id
        if info.mal_id and not info.anilist_id:
            try:   # für AniList-Link/-Button und optional die Cover-Auswahl
                info.anilist_id = self._anilist_id_for_mal(info.mal_id)
            except requests.RequestException:
                pass
        self._apply_cover_preference(info)
        return info

    def _apply_cover_preference(self, info: AnimeInfo) -> None:
        """Coverquelle unabhängig von Wertung, Folgenzahl und übrigen Anime-Daten wählen."""
        preferred = self._cover_prefer
        if preferred in ("hauptquelle", "jellyfin"):
            return
        if preferred == MAL and info.source == SOURCE_NAMES[MAL]:
            return
        if preferred == ANILIST and info.source == SOURCE_NAMES[ANILIST]:
            return
        try:
            if preferred == MAL:
                mal_id = info.mal_id
                if not mal_id and info.anilist_id:
                    mal_id = (self._anilist_raw(info.anilist_id) or {}).get("idMal")
                media = self._mal_raw(mal_id) if mal_id else None
                picture = (media or {}).get("main_picture") or {}
                cover = picture.get("large") or picture.get("medium")
            else:
                anilist_id = info.anilist_id
                if not anilist_id and info.mal_id:
                    anilist_id = self._anilist_id_for_mal(info.mal_id)
                media = self._anilist_raw(anilist_id) if anilist_id else None
                picture = (media or {}).get("coverImage") or {}
                cover = picture.get("extraLarge") or picture.get("large")
            if cover:
                info.cover = cover
            else:
                log.info("%s poster not found for %s; using the main source poster.",
                         SOURCE_NAMES[preferred], info.label)
        except requests.RequestException as exc:
            log.warning("%s poster unavailable; using the main source poster: %s",
                        SOURCE_NAMES[preferred], exc)

    # ---------- Specials (Staffel 0) ----------

    def _special(self, pb: Playback) -> Match:
        """Specials bekommen ihren eigenen Eintrag, wenn der Folgentitel dazu passt.

        "Date Movie 01" -> Name "Date Movie", Folge 1 -> "Kanojo, Okarishimasu: Date Movie" (32 Folgen).
        Je Name werden die Quellen in Reihenfolge gefragt. Erst der volle Name ("Petit Special" -> MAL hat
        genau diesen Eintrag), dann ohne Füllwörter ("Petit"). Passt nichts, bleibt es bei der Serie.
        """
        main = self._map(pb, season=1) or Match()
        name, number = split_special_title(pb.episode_title)
        if not name:
            self._report("kein_titel", pb, shown=self._shown(main))
            return self._with_search(pb, main)
        names = [name]
        if (short := strip_filler(name)) and short.casefold() != name.casefold():
            names.append(short)

        series = self._series_titles(pb, main)
        anilist_hit: dict = {}
        for candidate in names:
            for source in self.order:
                if source == MAL:
                    found = Match(mal_id=self._mal_special(series, candidate))
                else:
                    main = self._with_search(pb, main)
                    anilist_hit = self._match_special(pb, main.anilist_id, candidate, series)
                    found = Match(anilist_id=anilist_hit["id"])
                if found:
                    found.special = (name, number)   # angezeigt wird der Jellyfin-Name ("Temple Collab")
                    if source != self.order[0]:
                        first = SOURCE_NAMES[self.order[0]]
                        link = _mal_url(found.mal_id) if found.mal_id else f"https://anilist.co/anime/{found.anilist_id}"
                        self._report("backup", pb, detail=f"using {SOURCE_NAMES[source]} ({found.label()}) – "
                                                          f"{first} has no matching entry",
                                     searched=[candidate], shown=link)
                    return found
        self._report(
            "special", pb, detail=f"searched: {self._sources_text()}", searched=names,
            candidates=anilist_hit.get("checked") or [], near=anilist_hit.get("near") or [], shown=self._shown(main),
        )
        return self._with_search(pb, main)

    def _with_search(self, pb: Playback, main: Match) -> Match:
        """Serie ohne Treffer in der Zuordnungsliste: AniList-Titelsuche als letzte Möglichkeit."""
        if not main:
            main = Match(anilist_id=self._search_id(pb, season=1))
        return main

    def _series_titles(self, pb: Playback, main: Match) -> list[str]:
        """Namen der Serie (MAL-/AniList-Titel + Jellyfin-Name) – damit nur Specials DIESER Serie passen."""
        titles = []
        if main.mal_id and self._mal_client_id:
            try:
                m = self._mal_raw(main.mal_id) or {}
                titles += [m.get("title"), (m.get("alternative_titles") or {}).get("en")]
            except requests.RequestException:
                pass
        if main.anilist_id and not any(titles):
            m = self._anilist_raw(main.anilist_id) or {}
            titles += list((m.get("title") or {}).values())
        return list(dict.fromkeys(t for t in [*titles, pb.title] if t))   # doppelte raus, Reihenfolge bleibt

    def _match_special(self, pb: Playback, main_id: int | None, name: str, series_titles: list[str]) -> dict:
        """AniList: {"id": Treffer oder None, "checked": geprüfte Einträge, "near": Beinahe-Treffer}.

        "checked"/"near" mit MAL- & AniList-ID, Art und Folgenzahl – landen in der Zuordnungs-Meldung,
        damit man den richtigen Eintrag direkt aussuchen kann.
        """
        key = f"special6:{main_id or pb.title.casefold()}:{name.casefold()}"
        hit = self._cache.get(key)
        if hit and time.time() - hit["ts"] < SEARCH_MAX_AGE:
            return hit

        # Alles in EINER Anfrage: Staffel-0-Einträge aus der Zuordnungsliste, verwandte
        # Einträge der Serie (Sequel, Side Story, ONA ...) und eine Titelsuche.
        fields = "id idMal format episodes title { romaji english } synonyms"
        args, parts, variables = ["$s:String"], [], {"s": f"{pb.title} {name}"}
        mapped = [anilist_id for _, anilist_id, _ in self._mapping_hits(pb, 0) if anilist_id]
        if mapped:
            args.append("$ids:[Int]")
            variables["ids"] = mapped
            parts.append(f"mapped: Page(perPage: 50) {{ media(id_in: $ids, type: ANIME) {{ {fields} }} }}")
        if main_id:
            args.append("$id:Int")
            variables["id"] = main_id
            parts.append(f"main: Media(id: $id) {{ relations {{ nodes {{ type {fields} }} }} }}")
        parts.append(f"search: Page(perPage: 5) {{ media(search: $s, type: ANIME) {{ {fields} }} }}")
        data = self._query(f"query({', '.join(args)}) {{ {' '.join(parts)} }}", variables)

        related = (data.get("mapped") or {}).get("media") or []
        related += [n for n in ((data.get("main") or {}).get("relations") or {}).get("nodes") or [] if n.get("type") == "ANIME"]
        searched = (data.get("search") or {}).get("media") or []

        named, norms = name_matcher(name), [_norm(s) for s in series_titles]
        found = _best(related, _titles, named)
        if found is None:
            # Suchtreffer nur, wenn Serie UND Special-Name im selben Titel stehen – sonst
            # könnte "Rent-a-Girlfriend Special" das Special einer ganz anderen Serie finden.
            found = _best(searched, _titles, lambda t: named(t) and any(n in t for n in norms))

        # Fürs Protokoll: was wurde angeschaut, und was hatte zwar den Namen, aber nicht die Serie?
        checked = list(dict.fromkeys(_label(m) for m in related + searched))   # doppelte raus
        near = list(dict.fromkeys(_label(m) for m in searched if m["id"] != found and any(named(t) for t in _titles(m))))
        return self._remember(key, {"id": found, "checked": checked[:15], "near": near})

    def _report(self, code: str, pb: Playback, **details) -> None:
        """Zuordnungs-Meldung (code siehe problems.KINDS): Fenster „Zuordnung“, Windows-Meldung & Ton
        (app.py) und nicht_gefunden.log. details: detail, searched, candidates, near, shown."""
        self._codes.add(code)
        problem = Problem.from_playback(code, pb, **details)
        self.problems.report(problem)
        if problem.key in self._reported:   # Log-Dateien: pro Programmstart jedes Problem nur einmal
            return
        self._reported.add(problem.key)
        missing_log.warning(problem.text())
        log.warning("%s: %s – see Problems in the window", problem.title, problem.headline)

    def _sources_text(self) -> str:
        names = " & ".join(SOURCE_NAMES[s] for s in self.order)
        return names if self._mal_client_id else f"{names}, MyAnimeList disabled: no client ID"

    def _shown(self, main: Match) -> str:
        if main.mal_id and MAL in self.order:
            link = _mal_url(main.mal_id)
        elif main.anilist_id:
            link = f"https://anilist.co/anime/{main.anilist_id}"
        else:
            return "no poster or links"
        return f"Series poster and links ({link})"

    # ---------- MyAnimeList ----------

    def _mal_special(self, series_titles: list[str], name: str) -> int | None:
        """Special auf MAL suchen: Serie + Name müssen im selben Titel stehen, der kürzeste passende gewinnt."""
        named, norms = name_matcher(name), [_norm(s) for s in series_titles]
        # Erst "Serie + Name" suchen, dann nur die Serie – MALs Suche findet "Date Movie 2" sonst
        # nicht unter "Kanojo, Okarishimasu 2nd Season: Date Movie".
        return self._mal_search(
            [*(f"{s} {name}" for s in series_titles), *series_titles],
            lambda t: named(t) and any(n in t for n in norms),
        )

    def _mal_search(self, terms: list[str], accept) -> int | None:
        """Bester MAL-Treffer (kürzester Titel, der accept() erfüllt). Fehler bei MAL -> kein Treffer."""
        if not self._mal_client_id:
            return None
        key = "malsearch3:" + "|".join(terms).casefold()
        hit = self._cache.get(key)
        if hit and time.time() - hit["ts"] < SEARCH_MAX_AGE:
            return hit["id"]
        try:
            for term in terms:
                data = self._mal_get("/anime", q=term[:64], limit=25, fields=MAL_FIELDS)
                nodes = [entry["node"] for entry in data.get("data") or []]
                found = _best(nodes, _mal_titles, accept)
                if found:
                    node = next(n for n in nodes if n["id"] == found)
                    self._remember(f"mal:{found}", {"media": node})   # spart die Detail-Abfrage
                    self._remember(key, {"id": found})
                    return found
        except requests.RequestException as exc:
            log.warning("MyAnimeList unavailable: %s", exc)
            return None   # nicht merken, nächstes Mal neu versuchen
        self._remember(key, {"id": None})
        return None

    def _mal_get(self, path: str, **params) -> dict:
        if time.time() < self._mal_blocked_until:
            raise requests.RequestException("MyAnimeList is temporarily unavailable")
        try:
            resp = requests.get(f"{MAL_API}{path}", params=params, timeout=10,
                                headers={"X-MAL-CLIENT-ID": self._mal_client_id})
        except requests.RequestException:
            self.health["MyAnimeList"] = (False, "Unavailable")
            raise
        if resp.status_code in (401, 403):
            self._mal_blocked_until = time.time() + 600
            self.health["MyAnimeList"] = (False, "Client ID rejected")
            raise requests.RequestException(f"Client ID rejected ({resp.status_code}) – check Settings → Connections")
        if resp.status_code == 429:
            self._mal_blocked_until = time.time() + 60
            self.health["MyAnimeList"] = (False, "Rate limited")
            raise requests.RequestException("Rate limit reached")
        if resp.status_code in (400, 404):   # z. B. Suchbegriff zu kurz / Eintrag gibt es nicht
            return {}
        resp.raise_for_status()
        self.health["MyAnimeList"] = (True, "Available")
        return resp.json()

    def _mal_raw(self, mal_id: int) -> dict | None:
        key = f"mal:{mal_id}"
        hit = self._cache.get(key)
        if not hit or time.time() - hit["ts"] > MEDIA_MAX_AGE:
            if not self._mal_client_id:
                return hit["media"] if hit else None
            media = self._mal_get(f"/anime/{mal_id}", fields=MAL_FIELDS)
            if not media:
                return None
            hit = self._remember(key, {"media": media})
        return hit["media"]

    def _mal_media(self, mal_id: int) -> AnimeInfo | None:
        m = self._mal_raw(mal_id)
        if not m:
            return None
        picture = m.get("main_picture") or {}
        studios = m.get("studios") or []
        alt = m.get("alternative_titles") or {}
        return AnimeInfo(
            source=SOURCE_NAMES[MAL],
            anilist_id=None,
            mal_id=mal_id,
            cover=picture.get("large") or picture.get("medium"),
            score=round(m["mean"] * 10) if m.get("mean") else None,   # MAL: 0-10
            year=(m.get("start_season") or {}).get("year"),
            genres=[g["name"] for g in m.get("genres") or []],
            studio=studios[0]["name"] if studios else None,
            episodes=m.get("num_episodes") or None,
            names=[n for n in (alt.get("en"), m.get("title"), *(alt.get("synonyms") or [])) if n],
        )

    # ---------- Zuordnungsliste ----------

    def _mapping_index(self) -> dict:
        if self._index is None:
            path = self.cache_dir / "anime-list-mini.json"
            if self._auto_update_mapping and (
                    not path.exists() or time.time() - path.stat().st_mtime > MAPPING_MAX_AGE):
                try:
                    resp = requests.get(MAPPING_URL, timeout=30)
                    resp.raise_for_status()
                    content = resp.content
                    if len(content) > MAPPING_MAX_BYTES:
                        raise ValueError("anime ID list exceeds the size limit")
                    entries = json.loads(content)
                    if not isinstance(entries, list) or not entries or not all(isinstance(item, dict) for item in entries):
                        raise ValueError("anime ID list has an unexpected format")
                    index = self._build_index(entries)
                    if not index:
                        raise ValueError("anime ID list contains no usable mappings")
                    temporary = path.with_suffix(".tmp")
                    temporary.write_bytes(content)
                    os.replace(temporary, path)
                    log.info("Fribb anime list updated.")
                except (requests.RequestException, OSError, ValueError, TypeError, AttributeError) as exc:
                    log.warning("Could not load the Fribb anime list: %s", exc)
            self._index = self._build_index(self._load_json(path) or [])
        return self._index

    @staticmethod
    def _build_index(entries: list) -> dict:
        """Baut Nachschlage-Tabellen: (Quelle, ID, Staffel) -> [(Folgen-Versatz, AniList-ID, MAL-ID)] (0 = keine)."""
        index: dict = {}
        for e in entries:
            anilist, mal = e.get("anilist_id") or 0, e.get("mal_id") or 0
            if not (anilist or mal):
                continue
            season = e.get("season") or {}
            offset = e.get("episode_offset") or {}
            tmdb = e.get("themoviedb_id") or {}
            if e.get("tvdb_id"):
                index.setdefault(("tvdb", str(e["tvdb_id"]), season.get("tvdb")), []).append((offset.get("tvdb", 0), anilist, mal))
            if tmdb.get("tv"):
                index.setdefault(("tmdb", str(tmdb["tv"]), season.get("tmdb")), []).append((offset.get("tmdb", 0), anilist, mal))
            if tmdb.get("movie"):
                index.setdefault(("tmdb_movie", str(tmdb["movie"]), None), []).append((0, anilist, mal))
        return index

    def _mapping_hits(self, pb: Playback, season: int | None) -> list[tuple[int, int, int]]:
        """Treffer der Zuordnungsliste: [(Folgen-Versatz, AniList-ID, MAL-ID)]."""
        ids = {k.casefold(): v for k, v in pb.provider_ids.items() if v}
        if pb.kind == "Movie":
            candidates = [("tmdb_movie", ids.get("tmdb"), None)]
        else:
            candidates = [("tvdb", ids.get("tvdb"), season), ("tmdb", ids.get("tmdb"), season)]

        index = self._mapping_index()
        for source, provider_id, s in candidates:
            hits = index.get((source, provider_id, s)) if provider_id else None
            if hits:
                return hits
        return []

    def _map(self, pb: Playback, season: int | None = None) -> Match | None:
        """IDs aus der Zuordnungsliste (der Versatz zählt bei geteilten Staffeln die Folgen davor)."""
        season = pb.season if season is None else season
        hits = self._mapping_hits(pb, season)
        if hits:
            # Bei geteilten Staffeln (Teil 2 ab Folge 13 usw.) den passenden Teil nehmen
            episode = (pb.episode or 1) if season == pb.season else 1
            fitting = [h for h in hits if h[0] < episode] or hits
            offset, anilist_id, mal_id = max(fitting)
            return Match(anilist_id=anilist_id or None, mal_id=mal_id or None, offset=offset)

        # IDs direkt aus Jellyfin (AniList-/MAL-Plugin), nur für Staffel 1 bzw. Filme
        ids = {k.casefold(): str(v) for k, v in pb.provider_ids.items() if v}
        if (season or 1) <= 1:
            anilist = ids.get("anilist", "")
            mal = ids.get("myanimelist") or ids.get("mal") or ""
            match = Match(anilist_id=int(anilist) if anilist.isdigit() else None, mal_id=int(mal) if mal.isdigit() else None)
            if match:
                return match
        return None

    # ---------- AniList ----------

    def _query(self, query: str, variables: dict) -> dict:
        if time.time() < self._blocked_until:
            raise requests.RequestException("Rate limited; wait a moment")
        try:
            resp = requests.post(ANILIST_API, json={"query": query, "variables": variables}, timeout=10)
        except requests.RequestException:
            self.health["AniList"] = (False, "Unavailable")
            raise
        if resp.status_code == 429:
            self._blocked_until = time.time() + int(resp.headers.get("Retry-After", 60))
            self.health["AniList"] = (False, "Rate limited")
            raise requests.RequestException("AniList rate limit reached")
        if resp.status_code == 404:   # z. B. Media(idMal: …) ohne Treffer
            return {}
        resp.raise_for_status()
        self.health["AniList"] = (True, "Available")
        return resp.json().get("data") or {}

    def _search_id(self, pb: Playback, season: int | None = None) -> int | None:
        season = pb.season if season is None else season
        term = pb.title if (season or 1) <= 1 else f"{pb.title} Season {season}"
        key = f"search:{pb.kind}:{term.casefold()}"
        hit = self._cache.get(key)
        if hit and time.time() - hit["ts"] < SEARCH_MAX_AGE:
            return hit["id"]

        movie = ",format:MOVIE" if pb.kind == "Movie" else ""   # null als Format würde alles wegfiltern
        query = f"query($s:String){{Page(perPage:1){{media(search:$s,type:ANIME{movie}){{id}}}}}}"
        media = self._query(query, {"s": term}).get("Page", {}).get("media", [])
        anilist_id = media[0]["id"] if media else None
        self._remember(key, {"id": anilist_id})
        return anilist_id

    def _anilist_raw(self, anilist_id: int) -> dict | None:
        key = f"media3:{anilist_id}"   # Version im Schlüssel: neue Felder -> alter Cache wird ignoriert
        hit = self._cache.get(key)
        if not hit or time.time() - hit["ts"] > MEDIA_MAX_AGE:
            data = self._query(f"query($id:Int){{Media(id:$id,type:ANIME){{{MEDIA_FIELDS}}}}}", {"id": anilist_id})
            if not data.get("Media"):
                return None
            hit = self._remember(key, {"media": data["Media"]})
        return hit["media"]

    def _anilist_id_for_mal(self, mal_id: int) -> int | None:
        """AniList-ID zu einer MAL-ID (für Links und als Backup)."""
        key = f"idmal:{mal_id}"
        hit = self._cache.get(key)
        if hit and time.time() - hit["ts"] < MEDIA_MAX_AGE:
            return hit["id"]
        data = self._query(f"query($id:Int){{Media(idMal:$id,type:ANIME){{{MEDIA_FIELDS}}}}}", {"id": mal_id})
        media = data.get("Media")
        if media:
            self._remember(f"media3:{media['id']}", {"media": media})
        return self._remember(key, {"id": media["id"] if media else None})["id"]

    def _media(self, anilist_id: int) -> AnimeInfo | None:
        m = self._anilist_raw(anilist_id)
        if not m:
            return None
        studios = (m.get("studios") or {}).get("nodes") or []
        cover = m.get("coverImage") or {}
        return AnimeInfo(
            source=SOURCE_NAMES[ANILIST],
            anilist_id=m["id"],
            mal_id=m.get("idMal"),
            cover=cover.get("extraLarge") or cover.get("large"),
            score=m.get("averageScore") or m.get("meanScore"),
            year=m.get("seasonYear") or (m.get("startDate") or {}).get("year"),
            genres=m.get("genres") or [],
            studio=studios[0]["name"] if studios else None,
            episodes=m.get("episodes"),
            names=[n for n in ((m.get("title") or {}).get("english"), (m.get("title") or {}).get("romaji")) if n],
        )

    # ---------- Cache ----------

    def _remember(self, key: str, value: dict) -> dict:
        value["ts"] = time.time()
        self._cache[key] = value
        try:
            self._cache_file.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            log.warning("Could not save cache: %s", exc)
        return value

    @staticmethod
    def _load_json(path: Path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def _nfo_ids(pb: Playback) -> tuple[Match, int | None]:
    """Feste IDs aus der NFO -> (Match, Folge im Eintrag). Keine ID -> leeres Match.

    Bei Folgen zählen nur die IDs DER FOLGE – die der Serie (Jellyfin-Plugins) gelten für Staffel 1,
    nicht für Specials oder spätere Staffeln. Bei Filmen die des Films.
    """
    own = pb.episode_ids if pb.kind == "Episode" else pb.provider_ids
    ids = {k.casefold(): str(v).strip() for k, v in own.items() if v}

    def number(keys: tuple[str, ...]) -> int | None:
        return next((int(ids[k]) for k in keys if ids.get(k, "").isdecimal()), None)

    match = Match(mal_id=number(NFO_MAL_KEYS), anilist_id=number(NFO_ANILIST_KEYS), nfo=True)
    episode = number(NFO_EPISODE_KEYS)
    if match and episode and pb.kind == "Episode" and pb.season and pb.episode:
        # Normale Staffel, die auf MAL geteilt ist: S03E13 = Folge 1 von "Part 2" -> 12 Folgen davor
        match.offset = max(pb.episode - episode, 0)
    return match, episode


def _nfo_special(pb: Playback, info: AnimeInfo, episode: int | None) -> tuple[str, int | None]:
    """(Name, Folge) für ein Special mit ID aus der NFO.

    Steckt der Folgentitel im Namen des Eintrags ("Road to Hero", "Date Movie 01", "Petit 05"),
    bleibt alles wie bei der Suche. Sonst ist es ein Sammel-Eintrag, dessen Folgen eigene Titel haben
    ("Der Ninja, der viel zu verkorkst ist" in "One Punch Man Specials") -> Name des Eintrags,
    Folge nur aus der NFO (eine Zahl im Folgentitel hat da nichts zu sagen).
    """
    name, number = split_special_title(pb.episode_title)
    forms = {f for f in (name, strip_filler(name)) if _norm(f)}
    if any(name_matcher(f)(_norm(t)) for f in forms for t in info.names):
        return name, episode or number
    return (info.names[0] if info.names else name), episode


def split_special_title(title: str | None) -> tuple[str, int | None]:
    """"Date Movie 01" -> ("Date Movie", 1). Ohne Nummer am Ende: ("Titel", None).

    Auch "Kanokari Call S02E16" -> ("Kanokari Call 2", 16) und "Kanokari Call S01E05" -> ("Kanokari Call", 5),
    damit Zuordnung, Zähler und Ausblenden genauso laufen wie bei "Kanokari Call 2 16".
    """
    title = (title or "").strip()
    match = SPECIAL_SXXEYY.search(title)
    if match and match.start() > 0:
        name, season = title[: match.start()].strip(), int(match.group(1))
        return (f"{name} {season}" if season > 1 else name), int(match.group(2))
    match = SPECIAL_NUMBER.search(title)
    if match and match.start() > 0:
        return title[: match.start()].strip(), int(match.group(1))
    return title, None


def strip_filler(name: str) -> str:
    """"Petit Special" -> "Petit", "Date Movie - OVA" -> "Date Movie". Nur Füllwörter -> ""."""
    return SPECIAL_FILLER.sub(" ", name).strip(" -–:#·•").strip()


def name_matcher(name: str):
    """Prüft, ob ein (normalisierter) Datenbank-Titel den Special-Namen enthält.

    Eine Zahl am Ende gilt als Staffel und darf in allen üblichen Schreibweisen stehen:
    "Date Movie 2" passt zu "… 2nd Season: Date Movie", "… Date Movie Season 2", "… Date Movie Part 2" usw.
    Zahlen werden nie angeschnitten: "Petit 1" passt NICHT zu "Petit 14".
    """
    forms = [_norm(name)]
    match = SEASON_SUFFIX.match(name.strip())
    if match and match.group(1).strip():
        base, n = _norm(match.group(1)), int(match.group(2))
        ordinal = f"{n}{_ordinal_suffix(n)}"
        forms += [f"{base}{n}", f"{base}{ordinal}season", f"{base}season{n}", f"{base}part{n}",
                  f"{ordinal}season{base}", f"season{n}{base}"]
    forms = list(dict.fromkeys(forms))

    def contains(title: str) -> bool:
        for form in forms:
            start = title.find(form)
            while start != -1:
                end = start + len(form)
                if not (form[-1].isdigit() and end < len(title) and title[end].isdigit()):
                    return True
                start = title.find(form, start + 1)
        return False

    return contains


def _ordinal_suffix(n: int) -> str:
    if n % 100 in (11, 12, 13):
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _norm(text: str) -> str:
    """Nur Buchstaben/Ziffern, klein: "Kanojo, Okarishimasu: Date Movie" -> "kanojookarishimasudatemovie"."""
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _titles(media: dict) -> list[str]:
    names = [*(media.get("title") or {}).values(), *(media.get("synonyms") or [])]
    return [_norm(n) for n in names if n]


def _label(media: dict) -> str:
    """Für die Zuordnungs-Meldung: "One Punch Man Specials · MAL 31772 · AniList 21416 · SPECIAL, 6 episodes"."""
    title = media.get("title") or {}
    parts = [title.get("english") or title.get("romaji") or "?"]
    if title.get("english") and title.get("romaji") and title["romaji"] != title["english"]:
        parts[0] += f" ({title['romaji']})"
    if media.get("idMal"):
        parts.append(f"MAL {media['idMal']}")
    parts.append(f"AniList {media.get('id')}")
    episodes = media.get("episodes")
    count = f"{episodes} episode{'s' if episodes != 1 else ''}" if episodes else ""
    kind = ", ".join(p for p in (media.get("format"), count) if p)
    return " · ".join(parts + ([kind] if kind else []))


def _best(candidates: list[dict], titles_of, accept) -> int | None:
    """ID des Kandidaten mit dem KÜRZESTEN Titel, der accept() erfüllt.

    "Petit" soll "Kanojo, Okarishimasu Petit" finden – nicht "… Petit Special" oder "… 2nd Season Petit".
    """
    best_id, best_len = None, None
    for media in candidates:
        lengths = [len(t) for t in titles_of(media) if accept(t)]
        if lengths and (best_len is None or min(lengths) < best_len):
            best_id, best_len = media["id"], min(lengths)
    return best_id


def _mal_titles(node: dict) -> list[str]:
    alt = node.get("alternative_titles") or {}
    names = [node.get("title"), alt.get("en"), alt.get("ja"), *(alt.get("synonyms") or [])]
    return [_norm(n) for n in names if n]


def _mal_url(mal_id: int) -> str:
    return f"https://myanimelist.net/anime/{mal_id}"
