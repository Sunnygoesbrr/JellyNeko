"""Arten: Was liegt in einer Bibliothek – Anime, Film oder Serie?

Jede Art ist komplett für sich:
  - eigene Quelle:  Anime        -> MyAnimeList/AniList (anime.py), mit Zuordnungs-Meldungen
                    Film & Serie -> nur Jellyfin + Poster über Jellyfin (media.py)
                    Die Anime-Suche läuft bei Filmen/Serien NIE – keine falschen Treffer, keine Meldungen.
  - eigene Zeilen, Links & Buttons: Abschnitte [anime], [film], [serie] in der config.toml
Gemeinsam sind nur Aussehen & Verhalten ([anzeige], [hover], [bilder], [discord]) – und auch die
kann jede Art für sich überschreiben, z. B. [film.hover] cover = "🍿".

Welche Bibliothek welche Art ist: [arten] in der config.toml bzw. Fenster → Einstellungen → Bibliotheken.
Steht eine Bibliothek dort nicht: „Anime“ im Namen -> Anime, sonst Film bei Filmen und Serie bei Folgen.

Neue Art? Unten in ARTEN eine Zeile + ihr Abschnitt mit Standardwerten in config.DEFAULTS.
"""

import logging
from dataclasses import dataclass

from .config import _merge

log = logging.getLogger(__name__)

ANIME, JELLYFIN = "anime", "jellyfin"   # Quellen: anime.py bzw. media.py


@dataclass(frozen=True)
class Art:
    label: str    # Anzeigename im Fenster
    source: str   # woher Cover & Co. kommen: ANIME oder JELLYFIN


ARTEN = {
    "anime": Art("Anime", ANIME),
    "film": Art("Movie", JELLYFIN),
    "serie": Art("TV show", JELLYFIN),
}


def guess(library: str | None, kind: str) -> str:
    """Art, wenn in [arten] nichts steht: „Anime“ im Bibliotheksnamen -> anime, sonst nach dem Eintrag."""
    if "anime" in (library or "").casefold():
        return "anime"
    return "film" if kind == "Movie" else "serie"


def chosen(cfg: dict) -> dict[str, str]:
    """[arten] aus der Config: Bibliothek (klein) -> Art. Unbekannte Arten fehlen hier (siehe problems())."""
    return {str(lib).casefold(): str(art).casefold() for lib, art in (cfg.get("arten") or {}).items()
            if str(art).casefold() in ARTEN}


def art_of(pb, cfg: dict) -> str:
    """Art der Wiedergabe: was in [arten] steht, sonst geraten (guess)."""
    return chosen(cfg).get((pb.library or "").casefold()) or guess(pb.library, pb.kind)


def view(cfg: dict, art: str) -> dict:
    """Die Config, wie sie für diese Art gilt: gemeinsame Abschnitte + alles aus [art] darüber.

    Danach stehen zeile_1, links, buttons … der Art ganz oben (view["zeile_1"]), und z. B.
    [film.hover] hat [hover] schon überschrieben (view["hover"]).
    """
    shared = {key: value for key, value in cfg.items() if key not in ARTEN}
    return _merge(shared, cfg.get(art) or {})


def problems(cfg: dict) -> list[str]:
    """Tippfehler in [arten] – für Log und Statusfenster."""
    return [f'[media_types] "{lib}" = "{art}" is unknown (use anime, movie or tv); choosing automatically'
            for lib, art in (cfg.get("arten") or {}).items() if str(art).casefold() not in ARTEN]
