"""Filme & Serien: Poster über Jellyfin (Staffel -> Serie), nie über AniList/AniDB, mit Cache.

Jellyfin wird nachgebaut (FakeServer) – kein Netz, keine echte Bibliothek.
"""

import tempfile
import unittest
from pathlib import Path

import requests

from jellyneko.jellyfin import Playback
from jellyneko.media import MediaLookup

TMDB = "https://image.tmdb.org/t/p/original/{}.jpg"


class FakeServer:
    """Antwortet auf poster_urls wie /Items/{id}/RemoteImages: {(Eintrag, Quelle): [URLs]}."""

    def __init__(self, posters: dict, fail: bool = False) -> None:
        self.posters, self.fail, self.asked = posters, fail, []

    def poster_urls(self, item_id: str, provider: str) -> list[str]:
        self.asked.append((item_id, provider))
        if self.fail:
            raise requests.ConnectionError("Server weg")
        return self.posters.get((item_id, provider), [])


def movie() -> Playback:
    return Playback(item_id="hulk", kind="Movie", title="Der unglaubliche Hulk", year=2008)


def episode(**changes) -> Playback:
    values = dict(item_id="ep1", kind="Episode", title="South Park", season=3, episode=1,
                  series_id="sp", season_id="sp-s3", provider_ids={"AniList": "1", "Tmdb": "2190"})
    return Playback(**{**values, **changes})


class MediaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lookup = MediaLookup(Path(self.tmp.name))

    def test_film_poster_von_tmdb_in_passender_groesse(self):
        server = FakeServer({("hulk", "TheMovieDb"): [TMDB.format("hulk"), TMDB.format("anders")]})
        info = self.lookup.find(movie(), server)
        self.assertEqual(info.cover, "https://image.tmdb.org/t/p/w780/hulk.jpg")
        self.assertIn("TheMovieDb", info.source)

    def test_folge_nimmt_staffel_sonst_serie(self):
        server = FakeServer({("sp-s3", "TheMovieDb"): [TMDB.format("staffel3")], ("sp", "TheMovieDb"): [TMDB.format("serie")]})
        self.assertTrue(self.lookup.find(episode(), server).cover.endswith("staffel3.jpg"))
        no_season_poster = FakeServer({("sp", "TheTVDB"): ["https://artworks.thetvdb.com/serie.jpg"]})
        info = self.lookup.find(episode(season_id="sp-s9", item_id="ep9"), no_season_poster)
        self.assertEqual(info.cover, "https://artworks.thetvdb.com/serie.jpg")

    def test_fragt_nie_anime_quellen(self):
        """Carol & The End of the World hat in Jellyfin AniList 1 (= Cowboy Bebop) – darf nie zählen."""
        server = FakeServer({})
        info = self.lookup.find(episode(), server)
        self.assertIsNone(info.cover)
        self.assertEqual({provider for _, provider in server.asked}, {"TheMovieDb", "TheTVDB", "Fanart"})
        self.assertEqual(info.links(), {})

    def test_gemerkt_auch_nach_neustart(self):
        server = FakeServer({("hulk", "TheMovieDb"): [TMDB.format("hulk")]})
        self.lookup.find(movie(), server)
        server.asked.clear()
        again = MediaLookup(Path(self.tmp.name)).find(movie(), server)   # „Neustart“: neuer Lookup, gleicher Cache
        self.assertTrue(again.cover.endswith("hulk.jpg"))
        self.assertEqual(server.asked, [])

    def test_server_weg_wird_nicht_gemerkt(self):
        self.assertIsNone(self.lookup.find(movie(), FakeServer({}, fail=True)).cover)
        server = FakeServer({("hulk", "TheMovieDb"): [TMDB.format("hulk")]})
        self.assertTrue(self.lookup.find(movie(), server).cover.endswith("hulk.jpg"))


if __name__ == "__main__":
    unittest.main()
