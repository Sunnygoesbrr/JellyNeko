"""Was zu einer Wiedergabe gefunden wurde – das gemeinsame Ergebnis aller Quellen.

Jede Art hat ihre eigene Quelle (siehe arten.py): Anime -> anime.py (MyAnimeList/AniList),
Film & Serie -> media.py (Jellyfin + Poster). Alle liefern ein MediaInfo, daraus baut presence.py
die Discord-Anzeige. Was eine Quelle nicht weiß, bleibt None – der Baustein fällt dann einfach weg,
und presence.py nimmt, was Jellyfin selbst weiß (Jahr, Wertung, Genres …).

Dazu die Links aus den IDs, die Jellyfin kennt (IMDb, TMDB …) – die gibt es bei jeder Art.
"""

from dataclasses import dataclass, field
from urllib.parse import quote

# Links aus den IDs in Jellyfin (beim Film die des Films, bei Folgen die der Serie). {id} = die ID.
# Neuer Link? Eine Zeile – dann gibt's {name_url} in allen Vorlagen. None = gibt's dafür nicht.
# Bewusst ohne AniList/AniDB: deren Jellyfin-Plugins hängen auch Filmen und Serien IDs an, die nicht
# passen (z. B. „Carol & The End of the World“ -> AniList 1 = Cowboy Bebop). Anime-Links kommen von anime.py.
#            Name           Jellyfin-ID  bei Filmen                                    bei Serien
ID_LINKS = {
    "imdb":       ("Imdb", "https://www.imdb.com/title/{id}/",          "https://www.imdb.com/title/{id}/"),
    "tmdb":       ("Tmdb", "https://www.themoviedb.org/movie/{id}",     "https://www.themoviedb.org/tv/{id}"),
    "tvdb":       ("Tvdb", "https://thetvdb.com/dereferrer/movie/{id}", "https://thetvdb.com/dereferrer/series/{id}"),
    "letterboxd": ("Tmdb", "https://letterboxd.com/tmdb/{id}/",         None),   # Letterboxd kennt nur Filme
}


@dataclass
class MediaInfo:
    """Was eine Quelle weiß. Anime-Einträge haben noch mehr (anime.AnimeInfo)."""

    source: str = ""                # woher Cover & Co. kommen, fürs Statusfenster ("MyAnimeList", "Jellyfin")
    cover: str | None = None        # öffentliche Bild-URL (Discord lädt das Bild selbst)
    cover_checked: bool = True      # False = nobody answered, so "no cover" is not certain
    score: int | None = None        # 0-100; None -> Wertung aus Jellyfin
    year: int | None = None         # None -> Jahr aus Jellyfin
    genres: list[str] = field(default_factory=list)
    studio: str | None = None
    episodes: int | None = None     # Folgen DIESES Eintrags (Anime: bei geteilten Staffeln nur ein Teil)
    episode_offset: int = 0         # Folgen der Teile davor (Sakamoto Days Part II: 11)
    # Nur bei Anime-Specials mit EIGENEM Eintrag:
    special_name: str | None = None     # Name ohne Nummer ("Date Movie 01" -> "Date Movie")
    special_episode: int | None = None  # Folge in DIESEM Eintrag ("Date Movie 01" -> 1)

    def links(self) -> dict[str, str]:
        """Eigene Links der Quelle: Name -> URL, z. B. {"mal": …} -> Platzhalter {mal_url}."""
        return {}

    @property
    def label(self) -> str:
        """Fürs Statusfenster, z. B. "MyAnimeList #52991" oder "Jellyfin · Poster von TheMovieDb"."""
        return self.source


def id_links(pb) -> dict[str, str]:
    """Links aus den Jellyfin-IDs der Wiedergabe: {"imdb": "https://www.imdb.com/title/tt0800080/", …}."""
    ids = {k.casefold(): str(v).strip() for k, v in pb.provider_ids.items() if v}
    movie = pb.kind == "Movie"
    links = {}
    for name, (key, film_url, series_url) in ID_LINKS.items():
        url, value = (film_url if movie else series_url), ids.get(key.casefold())
        if url and value:
            links[name] = url.format(id=quote(value, safe=""))
    return links
