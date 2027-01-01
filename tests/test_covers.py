"""Square covers and the name friends see."""

import copy
import unittest
from unittest import mock

from jellyneko import presence
from jellyneko.arten import view
from jellyneko.config import DEFAULTS
from jellyneko.info import MediaInfo
from jellyneko.media import tmdb_poster, tmdb_square
from jellyneko.options import OPTIONS
from jellyneko.window import original_cover_url
from tests import test_options
from tests.test_presence import episode, hulk

POSTER = "https://image.tmdb.org/t/p/w780/abc.jpg"
SQUARE = "https://image.tmdb.org/t/p/w300_and_h300_face/abc.jpg"
OTHER = "https://artworks.thetvdb.com/posters/abc.jpg"


class CoverTest(unittest.TestCase):
    def activity(self, kind, cover, shape=None):
        data = copy.deepcopy(DEFAULTS)
        if shape:
            data["anime"]["cover_vorschau"] = shape
        pb = hulk(title="Example") if kind == "film" else episode(title="Example", season=4, episode=16)
        with mock.patch.object(presence, "_wsrv_preview_or_original", return_value="wsrv") as self.wsrv:
            return presence.build_activity(pb, MediaInfo(source="x", cover=cover), view(data, kind))

    def test_tmdb_squares_need_no_other_service(self):
        for kind in ("anime", "film", "serie"):
            with self.subTest(kind):
                activity = self.activity(kind, POSTER)
                self.assertEqual(activity["assets"]["large_image"], SQUARE)
                self.assertEqual(activity["assets"]["large_url"], POSTER, "a click opens the whole poster")
                self.wsrv.assert_not_called()

    def test_other_sources(self):
        self.assertEqual(self.activity("anime", OTHER)["assets"]["large_image"], "wsrv")
        self.assertEqual(self.activity("serie", OTHER)["assets"]["large_image"], OTHER)
        for cover in (POSTER, OTHER):
            self.assertEqual(self.activity("anime", cover, "original")["assets"]["large_image"], cover)

    def test_addresses(self):
        self.assertIsNone(tmdb_square(OTHER))
        self.assertIsNone(tmdb_poster(POSTER))
        self.assertEqual(original_cover_url(SQUARE), POSTER)
        self.assertEqual(original_cover_url(POSTER), POSTER)

    def test_friends_see_title_and_episode(self):
        self.assertEqual(self.activity("anime", OTHER)["name"],
                         "Example • S04E16")
        self.assertEqual(self.activity("film", POSTER)["name"],
                         "Example")


class NameOptionTest(test_options.OptionsTest):
    def test_choose_what_friends_see(self):
        option = next(o for o in OPTIONS if o.id == "discord.name")
        self.window._show_option(option)
        self.assertEqual(self.window.option_vars[option.id].get(), "Title and episode")
        for text, value, example in (("Title only", "{title}", "Watching Example anime"),
                                     ("(=◕ᆽ◕=) only", "", "Watching (=◕ᆽ◕=)"),
                                     ("Title and episode", ["{title}", "{episode_label}"], "Watching Example anime • S01E02")):
            with self.subTest(text):
                self.window.option_vars[option.id].set(text)
                self.window._save_option(option)
                self.assertEqual(self.window.config.data["discord"]["name"], value)
                self.assertEqual(self.window.media_friends_example.cget("text"), example)
                self.window._show_option(option)
                self.assertEqual(self.window.option_vars[option.id].get(), text)
        self.window.config.data["discord"]["name"] = ["my", "{title}"]
        self.window._show_option(option)
        self.assertEqual(self.window.option_vars[option.id].get(), "Own text (config.toml)")


for _name in [n for n in vars(test_options.OptionsTest) if n.startswith("test_")]:
    setattr(NameOptionTest, _name, None)

if __name__ == "__main__":
    unittest.main()
