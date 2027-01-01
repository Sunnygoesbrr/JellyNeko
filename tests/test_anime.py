"""Feste IDs aus der NFO: Specials, Sammel-Einträge, geteilte Staffeln, falsche IDs.

MAL/AniList werden nicht gefragt: die Einträge liegen vorab im (Temp-)Cache, jede Netz-Anfrage wäre ein Fehler.
"""

import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from jellyneko.anime import AnimeLookup, Match, _nfo_ids
from jellyneko.arten import view
from jellyneko.config import DEFAULTS
from jellyneko.jellyfin import Playback
from jellyneko.presence import build_activity

CFG = view(copy.deepcopy(DEFAULTS), "anime")   # Config, wie sie für Anime gilt


def mal_entry(mal_id: int, title: str, episodes: int, synonyms=()) -> dict:
    return {"id": mal_id, "title": title, "num_episodes": episodes, "mean": 7.5,
            "alternative_titles": {"en": "", "synonyms": list(synonyms)}}


# Wie bei One-Punch Man auf MAL – mit passender AniList-ID für die Links
ENTRIES = {
    31704: (mal_entry(31704, "One Punch Man: Road to Hero", 1, ["One Punch Man OVA"]), 21386),
    31772: (mal_entry(31772, "One Punch Man Specials", 6), 21416),
    63193: (mal_entry(63193, "One Punch Man 3 Part 2", 12), 999001),
}


def special(episode: int, title: str, **ids) -> Playback:
    return Playback(item_id=f"E{episode}", kind="Episode", title="One-Punch Man", episode_title=title, season=0,
                    episode=episode, season_episodes=16, runtime=600, position=60, fetched_at=1000.0,
                    provider_ids={"Tvdb": "293088"}, episode_ids={k: str(v) for k, v in ids.items()})


class NfoIdTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cache = {}
        for mal_id, (media, anilist_id) in ENTRIES.items():
            cache[f"mal:{mal_id}"] = {"media": media, "ts": time.time()}
            cache[f"idmal:{mal_id}"] = {"id": anilist_id, "ts": time.time()}
        Path(self.tmp.name, "anilist.json").write_text(json.dumps(cache), encoding="utf-8")
        self.lookup = AnimeLookup(Path(self.tmp.name))
        self.lookup.configure("test-client-id", "myanimelist")
        no_net = mock.Mock(side_effect=AssertionError("Test darf nicht ins Netz"))
        self.lookup._mal_get = no_net
        self.lookup._query = no_net
        self.lookup._resolve = mock.Mock(return_value=Match())   # die normale Suche bräuchte das Netz

    def tearDown(self):
        self.tmp.cleanup()

    def test_sammel_eintrag_zeigt_eintrag_und_folge_darin(self):
        pb = special(4, "Der Ninja, der viel zu verkorkst ist", myanimelist=31772, myanimelist_episode=3)
        info = self.lookup.find(pb)
        self.assertEqual((info.mal_id, info.anilist_id), (31772, 21416))
        self.assertEqual((info.special_name, info.special_episode), ("One Punch Man Specials", 3))
        activity = build_activity(pb, info, CFG)
        self.assertEqual(activity["details"], "🎬 One Punch Man Specials")   # Serie steckt schon im Namen
        self.assertIn("(3 of 6)", activity["state"])
        self.lookup._resolve.assert_not_called()                              # nichts gesucht

    def test_einzel_special_behaelt_namen_aus_jellyfin(self):
        pb = special(1, "Road to Hero", myanimelist=31704)       # ohne Folgennummer: 1 Folge -> Folge 1
        info = self.lookup.find(pb)
        self.assertEqual((info.special_name, info.special_episode), ("Road to Hero", 1))
        self.assertEqual(build_activity(pb, info, CFG)["details"], "🎬 One-Punch Man: Road to Hero")

    def test_ids_der_serie_gelten_nicht_fuer_specials(self):
        pb = special(4, "Der Ninja, der viel zu verkorkst ist")
        pb.provider_ids["myanimelist"] = "30276"                 # z. B. vom Jellyfin-Plugin an der Serie
        self.assertFalse(_nfo_ids(pb)[0])

    def test_geteilte_staffel_rechnet_folgen_davor(self):
        pb = special(13, "Irgendwas", myanimelist=63193, myanimelist_episode=1)
        pb.season = 3                                            # S03E13 = Folge 1 von "Part 2"
        info = self.lookup.find(pb)
        self.assertEqual((info.mal_id, info.episode_offset), (63193, 12))

    def test_schreibweise_der_ids_egal(self):
        pb = special(4, "Der Ninja, der viel zu verkorkst ist", MyAnimeList=31772, MAL_Episode=3)
        self.assertEqual(self.lookup.find(pb).special_episode, 3)

    def test_falsche_id_meldet_und_sucht_normal(self):
        self.lookup._mal_get = mock.Mock(return_value={})        # MAL: Eintrag gibt es nicht (404)
        self.lookup._query = mock.Mock(return_value={})          # AniList auch nicht
        pb = special(4, "Der Ninja, der viel zu verkorkst ist", myanimelist=99999999)
        with self.assertLogs("jellyneko.nicht_gefunden", "WARNING") as logs:
            self.assertIsNone(self.lookup.find(pb))
        self.assertIn("Saved anime ID not found", logs.output[0])
        self.assertIn("MyAnimeList 99999999", logs.output[0])
        self.assertEqual({p.code for p in self.lookup.problems.items()}, {"nfo_id", "nichts"})
        self.lookup._resolve.assert_called_once()


if __name__ == "__main__":
    unittest.main()
