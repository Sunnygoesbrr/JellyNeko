"""Fragt den Jellyfin-Server, was gerade läuft, und sammelt alle Infos dazu."""

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime

import requests

from .server_url import normalize_server_url
from .updates import VERSION

log = logging.getLogger(__name__)

TICKS_PER_SECOND = 10_000_000
ITEM_FIELDS = "Genres,ProviderIds,Studios,PremiereDate,ProductionYear,ChildCount,OriginalTitle,Path"
CACHE_MAX_AGE = 30 * 60   # Folgen/Serien/Staffeln nach 30 Min. neu holen (neue Folgen in der Bibliothek)


@dataclass
class Playback:
    """Alles, was wir über die aktuelle Wiedergabe wissen."""

    item_id: str
    kind: str                       # "Episode", "Movie", ...
    title: str                      # Serien- bzw. Filmname, wie in Jellyfin
    episode_title: str | None = None
    original_title: str | None = None   # der Folge bzw. des Films (NFO <originaltitle>) – für Zuordnungs-Meldungen
    path: str | None = None             # Datei auf dem Server – für Zuordnungs-Meldungen
    season: int | None = None
    episode: int | None = None
    season_episodes: int | None = None  # Folgen dieser Staffel in Jellyfin
    season_titles: list[str] = field(default_factory=list)  # nur Specials: alle Folgentitel der Staffel 0
    year: int | None = None         # Jahr der Staffel (bzw. des Films)
    rating: float | None = None     # Jellyfin-Wertung 0-10 (der Serie bzw. des Films, meist von TMDB)
    critic_rating: float | None = None  # Kritiker-Wertung 0-100 (Rotten Tomatoes), meist nur bei Filmen
    official_rating: str | None = None  # Altersfreigabe, z. B. "FSK-16" oder "TV-MA" (der Serie bzw. des Films)
    series_id: str | None = None    # nur Folgen: Jellyfin-ID der Serie …
    season_id: str | None = None    # … und der Staffel (für die Poster, siehe media.py)
    genres: list[str] = field(default_factory=list)
    studios: list[str] = field(default_factory=list)
    provider_ids: dict[str, str] = field(default_factory=dict)  # der Serie bzw. des Films
    # Nur Folgen: IDs DER FOLGE selbst, z. B. aus der NFO: <uniqueid type="myanimelist">31772</uniqueid>
    episode_ids: dict[str, str] = field(default_factory=dict)
    library: str | None = None
    position: float = 0.0           # Sekunden
    runtime: float = 0.0            # Sekunden
    paused: bool = False
    device: str = ""
    client: str = ""
    # Für die Tempo-Erkennung (siehe speed.py):
    checkin: float | None = None    # letzter Check-in des Players (Server-Uhr, Unix-Sekunden)
    since_checkin: float = 0.0      # Sekunden seit diesem Check-in
    fetched_at: float = field(default_factory=time.time)  # wann wir gefragt haben (PC-Uhr)


@dataclass
class SeenSession:
    """Eine Wiedergabe auf dem Server, für das Statusfenster (auch die ignorierten)."""

    user: str
    device: str
    client: str
    title: str
    reason: str | None  # None = wird angezeigt, sonst Grund fürs Ignorieren


class JellyfinClient:
    def __init__(self, url: str, api_key: str) -> None:
        self.url = normalize_server_url(url)
        self.http = requests.Session()
        self.http.headers["Authorization"] = (
            f'MediaBrowser Client="JellyNeko", Device="JellyNeko", DeviceId="jellyneko", '
            f'Version="{VERSION}", Token="{api_key}"'
        )
        self._cache: dict[str, tuple[float, dict]] = {}   # Serien/Staffeln ändern sich selten
        self._library_cache: dict[str, str | None] = {}

    def _request(self, path: str, **params) -> requests.Response:
        resp = self.http.get(f"{self.url}{path}", params=params, timeout=10)
        if resp.status_code == 401:
            raise PermissionError("Jellyfin rejected the sign-in (401). Run setup again under Settings → General.")
        resp.raise_for_status()
        return resp

    def _get(self, path: str, **params):
        return self._request(path, **params).json()

    def _item(self, item_id: str, user_id: str, cached: bool = False) -> dict:
        if cached and item_id in self._cache:
            fetched, item = self._cache[item_id]
            if time.time() - fetched < CACHE_MAX_AGE:
                return item
        items = self._get("/Items", ids=item_id, userId=user_id, Fields=ITEM_FIELDS).get("Items", [])
        item = items[0] if items else {}
        if cached and item:   # leere Antwort nicht merken -> nächstes Mal neu fragen
            self._cache[item_id] = (time.time(), item)
        return item

    def _season_titles(self, season_id: str, user_id: str) -> list[str]:
        """Alle Folgentitel einer Staffel (gemerkt wie Serien/Staffeln, 30 Min.)."""
        key = f"titles:{season_id}"
        if key in self._cache and time.time() - self._cache[key][0] < CACHE_MAX_AGE:
            return self._cache[key][1]["titles"]
        items = self._get("/Items", parentId=season_id, userId=user_id, Fields="").get("Items", [])
        titles = [i["Name"] for i in items if i.get("Name")]
        self._cache[key] = (time.time(), {"titles": titles})
        return titles

    def _library(self, item_id: str, user_id: str) -> str | None:
        """Name der Bibliothek, in der ein Eintrag liegt."""
        if item_id not in self._library_cache:
            ancestors = self._get(f"/Items/{item_id}/Ancestors", userId=user_id)
            names = [a.get("Name") for a in ancestors if a.get("Type") == "CollectionFolder"]
            self._library_cache[item_id] = names[0] if names else None
        return self._library_cache[item_id]

    def poster_urls(self, item_id: str, provider: str) -> list[str]:
        """Öffentliche Adressen der Poster, die Jellyfin bei dieser Quelle (z. B. "TheMovieDb") kennt –
        beste zuerst, so wie Jellyfin sie selbst sortiert. Eintrag gibt's nicht (mehr) -> []."""
        try:
            data = self._get(f"/Items/{item_id}/RemoteImages", type="Primary", providerName=provider, limit=1)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                return []
            raise
        return [image["Url"] for image in data.get("Images") or [] if image.get("Url")]

    def libraries(self) -> list[tuple[str, str]]:
        """Libraries: [(name, kind)], kind for example "tvshows" or "movies". Administrators and API keys see all
        libraries on the server, every other account the ones it has access to."""
        try:
            folders = self._get("/Library/VirtualFolders")
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 403:
                raise
            views = self._get("/UserViews", includeHidden="true").get("Items") or []
            folders = [view for view in views if view.get("CollectionType") not in ("livetv", "playlists")]
        return sorted(((f["Name"], f.get("CollectionType") or "") for f in folders if f.get("Name")),
                      key=lambda lib: lib[0].casefold())

    def find_playback(self, user: str, device: str, libraries: list[str]) -> tuple[Playback | None, list[SeenSession]]:
        """Sucht deine Wiedergabe. Gibt sie zurück plus eine Liste aller gesehenen Wiedergaben."""
        resp = self._request("/Sessions", activeWithinSeconds=600)
        fetched_at = time.time()
        server_now = _server_time(resp) or fetched_at
        sessions = resp.json()
        seen: list[SeenSession] = []
        found: Playback | None = None
        wanted_libs = {lib.casefold() for lib in libraries}

        for s in sessions:
            item = s.get("NowPlayingItem")
            if not item:
                continue
            entry = SeenSession(
                user=s.get("UserName", "?"),
                device=s.get("DeviceName", "?"),
                client=s.get("Client", "?"),
                title=item.get("SeriesName") or item.get("Name", "?"),
                reason=None,
            )
            seen.append(entry)

            if entry.user.casefold() != user.casefold():
                entry.reason = "another user"
                continue
            if device and entry.device.casefold() != device.casefold():
                entry.reason = "another device"
                continue

            if not wanted_libs:
                entry.reason = "No libraries selected"
                continue

            playback = self._build(s, item)
            playback.fetched_at = fetched_at
            playback.checkin = _iso_time(s.get("LastPlaybackCheckIn"))
            if playback.checkin:
                playback.since_checkin = min(max(server_now - playback.checkin, 0.0), 15.0)
            if (playback.library or "").casefold() not in wanted_libs:
                entry.reason = f"Library '{playback.library or 'Unknown'}' is not shared"
                continue
            if found:
                entry.reason = "another one of your sessions is already playing"
                continue
            found = playback

        return found, seen

    def _build(self, session: dict, now: dict) -> Playback:
        user_id = session.get("UserId", "")
        state = session.get("PlayState", {})
        # Gemerkt wie Serie/Staffel – Position & Pause kommen sowieso frisch aus der Session.
        # Spart eine Server-Anfrage pro Abfrage (sonst alle 3 s dieselben Daten).
        item = self._item(now["Id"], user_id, cached=True) or now
        kind = item.get("Type", "")

        pb = Playback(
            item_id=now["Id"],
            kind=kind,
            title=item.get("Name", "?"),
            position=(state.get("PositionTicks") or 0) / TICKS_PER_SECOND,
            runtime=(item.get("RunTimeTicks") or now.get("RunTimeTicks") or 0) / TICKS_PER_SECOND,
            paused=bool(state.get("IsPaused")),
            device=session.get("DeviceName", ""),
            client=session.get("Client", ""),
            rating=item.get("CommunityRating"),
            critic_rating=item.get("CriticRating"),
            official_rating=item.get("OfficialRating"),
            genres=item.get("Genres") or [],
            studios=[s["Name"] for s in item.get("Studios", []) if s.get("Name")],
            provider_ids=item.get("ProviderIds") or {},
            year=item.get("ProductionYear"),
            original_title=item.get("OriginalTitle"),
            path=item.get("Path"),
        )

        if kind == "Episode":
            series = self._item(item["SeriesId"], user_id, cached=True) if item.get("SeriesId") else {}
            season = self._item(item["SeasonId"], user_id, cached=True) if item.get("SeasonId") else {}
            pb.title = item.get("SeriesName") or series.get("Name") or pb.title
            pb.series_id, pb.season_id = item.get("SeriesId"), item.get("SeasonId")
            pb.official_rating = series.get("OfficialRating") or pb.official_rating
            pb.critic_rating = series.get("CriticRating") or pb.critic_rating
            pb.episode_title = item.get("Name")
            pb.season = item.get("ParentIndexNumber")
            pb.episode = item.get("IndexNumber")
            pb.season_episodes = season.get("ChildCount")
            pb.rating = series.get("CommunityRating") or pb.rating
            pb.genres = series.get("Genres") or pb.genres
            pb.studios = [s["Name"] for s in series.get("Studios", []) if s.get("Name")] or pb.studios
            pb.episode_ids = pb.provider_ids                     # eigene IDs der Folge behalten …
            pb.provider_ids = series.get("ProviderIds") or {}    # … für die Zuordnungsliste zählen die der Serie
            pb.year = season.get("ProductionYear") or _year(item.get("PremiereDate")) or series.get("ProductionYear")
            pb.library = self._library(item["SeriesId"], user_id) if item.get("SeriesId") else None
            if pb.season == 0 and item.get("SeasonId"):
                # Für den Zähler bei Specials: wie viele "Petit NN" liegen in der Bibliothek?
                pb.season_titles = self._season_titles(item["SeasonId"], user_id)
        else:
            pb.library = self._library(now["Id"], user_id)

        return pb


def _year(date: str | None) -> int | None:
    return int(date[:4]) if date and date[:4].isdigit() else None


def _iso_time(text: str | None) -> float | None:
    """Jellyfin-Zeit wie "2026-11-25T00:47:43.6510746Z" -> Unix-Sekunden."""
    if not text or text.startswith("0001"):
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", text).replace("Z", "+00:00")  # max. 6 Nachkommastellen
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _server_time(resp: requests.Response) -> float | None:
    """Uhrzeit des Servers laut Antwort-Header (sekundengenau, daher +0,5 s)."""
    try:
        return parsedate_to_datetime(resp.headers["Date"]).timestamp() + 0.5
    except (KeyError, TypeError, ValueError):
        return None
