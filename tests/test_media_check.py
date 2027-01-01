"""Movies and TV shows: is the reason for missing details found and said in plain words?"""

import unittest

from jellyneko.info import MediaInfo
from jellyneko.jellyfin import Playback
from jellyneko.media_check import MediaCheck
from jellyneko.problems import ProblemStore

COVER = MediaInfo(cover="https://image.tmdb.org/x.jpg")


def episode(**changes) -> Playback:
    values = dict(item_id="e15", kind="Episode", title="South Park", season=6, episode=15, episode_title="The Biggest Douche",
                  path="/tv/South Park/Season 06/South Park S06E15.mkv", provider_ids={"Tvdb": "75897"},
                  episode_ids={"Tvdb": "1"}, genres=["Comedy"])
    return Playback(**{**values, **changes})


def movie(**changes) -> Playback:
    values = dict(item_id="m1", kind="Movie", title="Hulk", year=2008, path="D:\\Movies\\Hulk.mkv", provider_ids={"Tmdb": "1724"})
    return Playback(**{**values, **changes})


class MediaCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = ProblemStore()
        self.checker = MediaCheck(self.store)

    def check(self, pb, info=COVER) -> list[str]:
        self.checker.check(pb, "film" if pb.kind == "Movie" else "serie", info)
        return [p.code for p in self.store.items()]

    def shown(self) -> dict[str, str]:
        return dict(self.store.items()[0].simple_rows())

    def test_recognized_titles_are_fine(self):
        self.assertEqual(self.check(episode()), [])
        self.assertEqual(self.check(movie()), [])

    def test_wrongly_named_episode(self):
        self.assertEqual(self.check(episode(season=None, episode=None, episode_ids={}, episode_title="southpark funny one",
                                            path="/tv/South Park/southpark funny one.mkv")), ["no_number"])
        shown = self.shown()
        self.assertEqual(shown["TV show"], "South Park")
        self.assertEqual(shown["File"], "southpark funny one.mkv")
        self.assertIn("no season and episode number", shown["Possible cause"])
        self.assertIn("South Park S01E01.mkv", shown["What to do"])

    def test_number_that_tvdb_does_not_know(self):
        self.assertEqual(self.check(episode(episode=99, episode_ids={}, episode_title="South Park S06E99",
                                            path="/tv/South Park S06E99.mkv")), ["episode_unknown"])
        self.assertIn("TVDB", self.shown()["Possible cause"])

    def test_own_titles_without_ids_are_no_problem(self):
        self.assertEqual(self.check(episode(episode_ids={})), [])
        self.assertEqual(self.check(movie(provider_ids={}, genres=["Family"])), [])

    def test_unknown_show_is_reported_once_with_one_cause(self):
        unknown = dict(provider_ids={}, episode_ids={}, genres=[])
        self.check(episode(**unknown), MediaInfo())
        self.assertEqual(self.check(episode(item_id="e16", episode=16, **unknown), MediaInfo()), ["not_recognized"])
        problem = self.store.items()[0]
        self.assertEqual(problem.title, "TV show not found")
        self.assertNotIn("Episode", self.shown())
        self.assertIn("thetvdb.com/search?query=South%20Park", problem.text())
        self.assertNotIn("MAL", problem.text())

    def test_unknown_movie(self):
        self.check(movie(provider_ids={}))
        self.assertEqual(self.store.items()[0].title, "Movie not found")
        self.assertIn("Hulk (2008).mkv", self.shown()["What to do"])
        self.assertEqual(self.shown()["File"], "Hulk.mkv")

    def test_missing_cover_is_only_a_tip(self):
        self.assertEqual(self.check(movie(), MediaInfo()), ["no_cover"])
        self.assertEqual(self.store.counts(), (0, 1))

    def test_server_trouble_is_not_a_missing_cover(self):
        offline = MediaInfo(cover_checked=False)
        self.assertEqual(self.check(movie(), offline), [])
        self.check(movie(), MediaInfo())
        self.assertEqual(self.check(movie(), offline), ["no_cover"], "no answer solves nothing")

    def test_solved_problems_disappear(self):
        self.check(movie(provider_ids={}))
        self.assertEqual(self.check(movie()), [])

    def test_dismissed_problem_stays_away_while_playing(self):
        pb = movie(provider_ids={})
        self.check(pb)
        self.store.clear()
        self.assertEqual(self.check(pb), [])

    def test_files_without_number_are_separate(self):
        nothing = dict(season=None, episode=None, episode_ids={}, episode_title="x")
        self.check(episode(item_id="a", path="/tv/a.mkv", **nothing))
        self.assertEqual(len(self.check(episode(item_id="b", path="/tv/b.mkv", **nothing))), 2)

    def test_home_videos_are_ignored(self):
        self.assertEqual(self.check(movie(kind="Video", provider_ids={}), MediaInfo()), [])


if __name__ == "__main__":
    unittest.main()
