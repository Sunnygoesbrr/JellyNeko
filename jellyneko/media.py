"""Quelle für Filme & Serien: alles kommt aus Jellyfin – nur das Poster wird extra geholt.

Titel, Jahr, Wertung, Genres, FSK und die IDs für die Links (IMDb, TMDB …) hat Jellyfin schon.
Fehlt nur das Cover: Discord braucht eine ÖFFENTLICHE Bild-URL, dein Server hängt aber im Heimnetz.
Jellyfin kennt die Poster seiner Quellen und liefert deren Adresse (/Items/{id}/RemoteImages) –
dasselbe Poster, das Jellyfin selbst nehmen würde. Kein extra API-Key nötig.

  Film:   Poster des Films
  Folge:  Poster der Staffel, sonst das der Serie

MyAnimeList/AniList werden hier NIE gefragt – auch nicht, wenn ein Jellyfin-Plugin eine AniList-ID
angehängt hat. Was fehlt und warum, prüft media_check.py. Gemerkt wird in cache/poster.json.
"""

import json
import logging
import re
import time
from pathlib import Path

import requests

from .info import MediaInfo
from .jellyfin import Playback

log = logging.getLogger(__name__)

# Wer Poster liefern darf, in dieser Reihenfolge (Namen wie in Jellyfin). Bewusst ohne AniList/AniDB –
# deren Plugins hängen auch normalen Filmen/Serien IDs an, die nicht passen (siehe info.ID_LINKS).
POSTER_PROVIDERS = ("TheMovieDb", "TheTVDB", "Fanart")
# TMDB liefert "original" (oft mehrere MB) – für Discord und den Klick aufs Cover reicht w780.
TMDB_SIZE = "w780"
# Discord shrinks a cover to fit 128x128 and stretches it to a square again: tall posters get blurry, squares stay
# sharp. TMDB offers every poster as a ready-made square; the other sources do not.
TMDB_SQUARE = "w300_and_h300_face"
_TMDB_IMAGE = re.compile(r"^(https://image\.tmdb\.org/t/p/)([^/]+)(/[^/]+)$")
POSTER_MAX_AGE = 7 * 86400   # gefundene Poster eine Woche merken
NONE_MAX_AGE = 86400         # "hat kein Poster" nur einen Tag merken


class MediaLookup:
    def __init__(self, cache_dir: Path) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_file = cache_dir / "poster.json"
        self._cache: dict = _load_json(self._cache_file)
        self._logged: set[str] = set()   # pro Programmstart jede Wiedergabe nur einmal ins Log

    def find(self, pb: Playback, jellyfin) -> MediaInfo:
        """jellyfin = der JellyfinClient (für die Poster-Adresse)."""
        checked = True
        try:
            cover, provider = self._poster(pb, jellyfin)
        except requests.RequestException as exc:
            log.warning("Jellyfin: could not retrieve poster for '%s': %s", pb.title, exc)
            checked = False
            cover, provider = None, None   # nicht gemerkt -> nächstes Mal neu versuchen
        source = f"Jellyfin · poster from {provider}" if provider else "Jellyfin · no poster"
        if pb.item_id not in self._logged:
            self._logged.add(pb.item_id)
            log.info("Jellyfin for '%s'%s: %s", pb.title, f" (poster from {provider})" if provider else "",
                     cover or "no poster found")
        return MediaInfo(source=source, cover=cover, cover_checked=checked)

    def _poster(self, pb: Playback, jellyfin) -> tuple[str | None, str | None]:
        """(Bild-URL, Quelle) – bei Folgen erst die Staffel, dann die Serie."""
        targets = [pb.season_id, pb.series_id] if pb.kind == "Episode" else [pb.item_id]
        for item_id in dict.fromkeys(t for t in targets if t):
            url, provider = self._remote(item_id, jellyfin)
            if url:
                return url, provider
        return None, None

    def _remote(self, item_id: str, jellyfin) -> tuple[str | None, str | None]:
        hit = self._cache.get(item_id)
        if hit and time.time() - hit["ts"] < (POSTER_MAX_AGE if hit.get("url") else NONE_MAX_AGE):
            return hit.get("url"), hit.get("provider")
        url = provider = None
        for name in POSTER_PROVIDERS:
            urls = jellyfin.poster_urls(item_id, name)
            if urls:
                url, provider = _sized(urls[0]), name
                break
        self._remember(item_id, {"url": url, "provider": provider})
        return url, provider

    def _remember(self, key: str, value: dict) -> None:
        value["ts"] = time.time()
        self._cache[key] = value
        try:
            self._cache_file.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            log.warning("Could not save poster cache: %s", exc)


def _sized(url: str) -> str:
    """TMDB-Bild in passender Größe: …/t/p/original/x.jpg -> …/t/p/w780/x.jpg (andere bleiben, wie sie sind)."""
    return url.replace("image.tmdb.org/t/p/original/", f"image.tmdb.org/t/p/{TMDB_SIZE}/")


def tmdb_square(url: str) -> str | None:
    """Square version of a TMDB poster, None for other sources."""
    match = _TMDB_IMAGE.match(url)
    return f"{match[1]}{TMDB_SQUARE}{match[3]}" if match else None


def tmdb_poster(url: str) -> str | None:
    """The whole poster behind a square from tmdb_square()."""
    match = _TMDB_IMAGE.match(url)
    return f"{match[1]}{TMDB_SIZE}{match[3]}" if match and match[2] == TMDB_SQUARE else None


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
