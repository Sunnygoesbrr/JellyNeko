"""Baut aus Wiedergabe + gefundenen Infos + Config die Discord-Aktivität – für jede Art gleich.

Was angezeigt wird, steht in der Config der Art (arten.view): Anime, Film und Serie haben je eigene
Zeilen, Links & Buttons. info kommt aus der Quelle der Art (anime.py bzw. media.py) und darf None sein.
"""

import logging
import re
import time
from urllib.parse import quote

import requests

from .anime import _norm, split_special_title, strip_filler
from .info import MediaInfo, id_links
from .jellyfin import Playback
from .media import tmdb_square
from .template import ENGLISH_PLACEHOLDERS, EmojiSet, render_line
from .updates import VERSION

ACTIVITY_TYPES = {"spielt": 0, "hoert": 2, "schaut": 3}
STATUS_DISPLAY = {"name": 0, "zeile_2": 1, "zeile_1": 2}
# Folgentitel ohne eigenen Inhalt: "Episode 5", "Folge 5", "Ep. 5", "#5", "5"
GENERIC_EPISODE_TITLE = re.compile(r"^(?:ep(?:isode)?\.?|folge)?\s*#?\s*\d+$", re.IGNORECASE)
log = logging.getLogger(__name__)
WSRV_CHECK_TTL = 600
_wsrv_checks: dict[str, tuple[float, bool]] = {}



def placeholders(pb: Playback, info: MediaInfo | None, cfg: dict, speed: float = 1.0) -> dict:
    """Alle Werte, die in den Vorlagen als {name} benutzt werden können.

    Neuer Platzhalter? Einfach hier eine Zeile ergänzen. Links ({imdb_url}, {mal_url} …) kommen
    automatisch dazu: aus den Jellyfin-IDs (info.ID_LINKS) und von der Quelle (AnimeInfo.links).
    """
    look = cfg["anzeige"]
    emojis = cfg["emoji_sets"].get(look["emoji_set"]) or cfg["emoji_sets"].get("standard", {})
    genres = pb.genres or (info.genres if info else [])

    folgentitel = _episode_title(pb, info, look["max_folgentitel"])
    zaehler = _counter(pb, info, look)

    values = {
        "titel": _title(pb, info),
        "serie": pb.title,
        "special": info.special_name if _is_special(pb) and info else None,
        "folgentitel": folgentitel,
        "folgentitel_ganz": pb.episode_title,
        "staffel": pb.season,
        "folge": _episode(pb, info),
        "folgen": _season_total(pb, info),
        "zaehler": zaehler,
        "kennung": _label(pb, info, folgentitel, zaehler),
        "cover": info.cover if info else None,
        "jahr": (info.year if info else None) or pb.year,
        "rating": _rating(pb, info, look["rating_stil"]),
        "genres": ", ".join(genres[: look["max_genres"]]) or None,
        "studio": (pb.studios[0] if pb.studios else None) or (info.studio if info else None),
        "bibliothek": pb.library,
        "geraet": pb.device,
        "position": _clock(pb.position),
        "laenge": _clock(pb.runtime),
        "tempo": f"{speed:g}x" if speed != 1 else None,   # bei 1x fällt der Baustein weg
        "fsk": pb.official_rating,                       # Altersfreigabe, z. B. FSK-16
        "kritiker": f"{pb.critic_rating:.0f} %" if pb.critic_rating else None,   # Rotten Tomatoes
        "emoji": EmojiSet(emojis),
        # {imdb_url}, {tmdb_url}, {letterboxd_url}, {mal_url}, {anilist_url} … – unbekannt = Baustein fällt weg
        **{f"{name}_url": url for name, url in {**id_links(pb), **(info.links() if info else {})}.items()},
    }
    values.update({english: values[german] for german, english in ENGLISH_PLACEHOLDERS.items()
                   if not german.startswith("emoji.")})
    return values


def build_activity(
    pb: Playback, info: MediaInfo | None, cfg: dict, paused_since: float | None = None, speed: float = 1.0
) -> dict:
    # cfg = Config der Art (arten.view): zeile_*, links & buttons gehören der Art, der Rest ist gemeinsam
    look, hover, images, dc, links = cfg["anzeige"], cfg["hover"], cfg["bilder"], cfg["discord"], cfg["links"]
    values = placeholders(pb, info, cfg, speed)
    sep = look["trenner"]
    cover_image = (info.cover if info else None) or images["cover_fallback"] or None
    # Nur large_image wird vorverarbeitet. Der Klick aufs Cover bleibt auf dem Originalbild.
    shape = cfg.get("cover_vorschau")
    if info and cover_image and shape != "original":
        if square := tmdb_square(cover_image):
            cover_image = square
        elif shape == "wsrv":
            cover_image = _wsrv_preview_or_original(cover_image)

    activity: dict = {
        # Eigener Name statt App-Name (z. B. im „Jetzt aktiv“-Feed). Leer -> fällt weg -> App-Name.
        "name": _text(render_line(dc["name"], values, sep)),
        "type": ACTIVITY_TYPES.get(dc["typ"], 3),
        "status_display_type": STATUS_DISPLAY.get(dc["status_anzeige"], 0),
        "details": _text(render_line(cfg["zeile_1"], values, sep)),
        "details_url": _url(links.get("titel"), values),
        "state": _text(render_line(_line_2(pb, cfg), values, sep)),
        "state_url": _url(links.get("zeile_2"), values),
        "assets": {
            "large_image": cover_image,
            "large_text": _text(render_line(hover["cover"], values, sep)),
            "large_url": _url(links.get("cover"), values),
            "small_image": images["pause_icon" if pb.paused else "play_icon"] or None,
            "small_text": _text(render_line(hover["pause" if pb.paused else "play"], values, sep)),
            "small_url": _url(links.get("play_pause_icon"), values),
        },
        "buttons": _buttons(cfg["buttons"], values, sep),
    }

    if pb.paused and paused_since:
        # Ohne Ende zeigt Discord eine laufende Uhr -> "seit so lange pausiert"
        activity["timestamps"] = {"start": int(paused_since * 1000)}
    elif not pb.paused and pb.runtime > 0:
        # Der Server zählt seit dem letzten Check-in mit 1x weiter -> auf echtes Tempo hochrechnen.
        # Der Balken läuft dann in echter Zeit: bei 1.5x dauert eine 24-Min.-Folge 16 Min.
        position = min(pb.position + (speed - 1) * pb.since_checkin, pb.runtime)
        start = pb.fetched_at - position / speed
        end = pb.fetched_at + (pb.runtime - position) / speed
        activity["timestamps"] = {"start": int(start * 1000), "end": int(end * 1000)}

    return _drop_empty(activity)


def _wsrv_preview_or_original(url: str) -> str:
    """Nimmt wsrv nur, wenn der Resize-Endpunkt ein Bild liefert; sonst bleibt das Original sichtbar."""
    preview = (f"https://wsrv.nl/?url={quote(url, safe='')}&w=256&h=256&fit=cover"
               "&output=webp&default=1")
    now = time.monotonic()
    hit = _wsrv_checks.get(preview)
    if hit and now < hit[0]:
        return preview if hit[1] else url

    ok = False
    try:
        headers = {
            "User-Agent": f"JellyNeko/{VERSION} (Rich Presence image preview)",
            "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
        }
        with requests.get(preview, headers=headers, timeout=3, stream=True) as response:
            ok = response.ok and (response.headers.get("content-type") or "").startswith("image/")
            if not ok:
                log.warning("wsrv.nl cover preview unavailable (HTTP %s); using the original image.",
                            response.status_code)
    except requests.RequestException as exc:
        log.warning("Cannot reach wsrv.nl for the square cover; using the original image: %s", exc)
    if len(_wsrv_checks) >= 128:
        _wsrv_checks.clear()
    _wsrv_checks[preview] = (now + WSRV_CHECK_TTL, ok)
    return preview if ok else url


def _is_special(pb: Playback) -> bool:
    return pb.kind == "Episode" and pb.season == 0


def _line_2(pb: Playback, cfg: dict) -> list[str] | str:
    """Vorlage für Zeile 2: die genaueste, die die Art hat.

    zeile_2 + "_special" (Staffel 0) bzw. "_film" (Film) + "_pause" (pausiert). Fehlt die Variante,
    gilt die nächstallgemeinere: zeile_2_special_pause -> zeile_2_pause -> zeile_2.
    """
    kind = "_special" if _is_special(pb) else "_film" if pb.kind == "Movie" else ""
    pause = "_pause" if pb.paused else ""
    for key in (f"zeile_2{kind}{pause}", f"zeile_2{pause}", "zeile_2"):
        if key in cfg:
            return cfg[key]
    return ""


def _title(pb: Playback, info: MediaInfo | None) -> str:
    """Titel für {titel}: normal der Serienname, bei Specials mit eigenem AniList-Eintrag
    "Serie: Special" (Rent-a-Girlfriend: Date Movie). Steht die Serie schon im Special-Namen,
    nur der Special-Name – sonst käme "Serie: Serie Movie" raus. Satzzeichen zählen dabei nicht:
    "One-Punch Man" steckt in "One Punch Man Specials"."""
    name = info.special_name if _is_special(pb) and info else None
    if not name:
        return pb.title
    return name if _norm(pb.title) in _norm(name) else f"{pb.title}: {name}"


def _episode(pb: Playback, info: MediaInfo | None) -> int | None:
    """Folgennummer. Bei Specials mit eigenem AniList-Eintrag die Nummer darin (Date Movie 01 -> 1 statt 101)."""
    if _is_special(pb) and info and info.special_episode:
        return info.special_episode
    return pb.episode


def _label(pb: Playback, info: MediaInfo | None, folgentitel: str | None, zaehler: str) -> str | None:
    """{kennung}: "S02E03" bei normalen Folgen, "Special" bei Specials – S00E28 sagt nichts,
    und Zähler (28/32) bzw. Folgentitel zeigen die Nummer schon. Nur wenn beides fehlt: "Special 28"."""
    if pb.kind != "Episode" or pb.season is None or pb.episode is None:
        return None
    if not _is_special(pb):
        return f"S{pb.season:02}E{pb.episode:02}"
    return "Special" if zaehler or folgentitel else f"Special {_episode(pb, info)}"


def _episode_title(pb: Playback, info: MediaInfo | None, limit: int) -> str | None:
    """Folgentitel für {folgentitel}. Wiederholt er nur, was schon dasteht, bleibt er leer:
    "Kanokari Call 2 22" (Special-Name steht im Titel, 22 in S00E22) oder "Episode 5".
    Leer ("") statt None, damit der Baustein mit {zaehler} nicht mit wegfällt."""
    title = (pb.episode_title or "").strip()
    if not title:
        return None
    if GENERIC_EPISODE_TITLE.match(title):
        return ""
    name, number = split_special_title(title)
    if number is not None and number in (pb.episode, _episode(pb, info)):
        known = [pb.title, info.special_name if info else None]
        if _norm(strip_filler(name)) in {_norm(strip_filler(k)) for k in known if k}:
            return ""
    return _shorten(title, limit)


def _rating(pb: Playback, info: MediaInfo | None, style: str) -> str | None:
    if info and info.score:
        score = info.score / 10           # Quelle: 0-100 (MAL/AniList)
    elif pb.rating:
        score = float(pb.rating)           # Jellyfin: 0-10
    else:
        return None
    if style == "prozent":
        return f"{round(score * 10)} %"
    if style == "von_zehn":
        return f"{score:.1f}/10"
    return f"{score:.1f}"


def _buttons(buttons: list[dict], values: dict, sep: str) -> list[dict]:
    """Die ersten 2 Buttons, deren Link es gibt (Discord erlaubt max. 2). Stehen mehr in der Liste,
    rücken die nächsten nach, wenn einer fehlt – z. B. IMDb, wenn ein Anime keinen MAL-Eintrag hat."""
    result = []
    for b in buttons:
        label = render_line(b.get("label", ""), values, sep)[:32]
        url = _url(b.get("url", ""), values)
        if label and url:
            result.append({"label": label, "url": url})
        if len(result) == 2:
            break
    return result


def _season_total(pb: Playback, info: MediaInfo | None) -> int | None:
    """Folgen der Jellyfin-Staffel – auch wenn AniList sie in Teile splittet.

    Zwei Quellen, die größere gewinnt:
      - Jellyfin: so viele Folgen hat die Staffel in deiner Bibliothek
      - AniList: Folgen der Teile davor + Folgen dieses Teils (Sakamoto Days Part II: 11 + 11 = 22)
        -> stimmt auch, wenn in der Bibliothek noch Folgen fehlen
    """
    if _is_special(pb):
        # Staffel 0 ist ein Sammelbecken (z. B. 138 Specials) -> nur zählen, wenn das Special
        # seinen eigenen AniList-Eintrag hat (Date Movie: 32 Folgen).
        if not (info and info.special_name):
            return None
        # Wie bei normalen Staffeln gewinnt die größere Zahl: AniList/MAL kennt z. B. 11 Folgen
        # "Petit", in Jellyfin liegen aber "Petit 01" bis "Petit 14" -> 14.
        name = info.special_name.casefold()
        numbers = [n for t in pb.season_titles for s, n in [split_special_title(t)] if n and s.casefold() == name]
        return max([c for c in (info.episodes, max(numbers, default=0)) if c], default=None)
    counts = [pb.season_episodes]
    if info and info.episodes:
        counts.append(info.episode_offset + info.episodes)
    return max((c for c in counts if c), default=None)


def _counter(pb: Playback, info: MediaInfo | None, look: dict) -> str:
    """Text für {zaehler}, z. B. " (12 von 22)". Leer statt None, damit der Baustein nicht wegfällt."""
    episode, total = _episode(pb, info), _season_total(pb, info)
    if not look["folgenzaehler"] or not episode or not total or not 0 < episode <= total:
        return ""
    try:
        return look["zaehler_format"].format(folge=episode, folgen=total, episode=episode, episode_count=total)
    except (KeyError, IndexError, ValueError, AttributeError):   # typo in config.toml
        return f" ({episode} of {total})"


def _url(template: str | list[str] | None, values: dict) -> str | None:
    """Link aus Vorlage – nur echte http(s)-Links, sonst keiner.
    Als Liste: der erste, den es gibt, z. B. ["{mal_url}", "{imdb_url}"]."""
    for one in (template if isinstance(template, list) else [template or ""]):
        url = render_line(one or "", values, "")
        if url.startswith(("http://", "https://")):
            return url[:512]
    return None


def _shorten(text: str | None, limit: int) -> str | None:
    if not text or not limit or len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _text(text: str) -> str | None:
    """Discord will 2-128 Zeichen pro Textfeld."""
    if not text:
        return None
    return text.ljust(2)[:128]


def _clock(seconds: float) -> str | None:
    if not seconds:
        return None
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def _drop_empty(data):
    if isinstance(data, dict):
        cleaned = {k: _drop_empty(v) for k, v in data.items()}
        return {k: v for k, v in cleaned.items() if v not in (None, "", [], {})}
    return data
