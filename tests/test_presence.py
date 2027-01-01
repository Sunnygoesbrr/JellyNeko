"""Discord-Zeilen: Vorlagen, Zähler, Pause, Tempo, Filme & Serien – mit den Standardwerten aus config.py."""

import copy
import unittest

from jellyneko.arten import view
from jellyneko.config import DEFAULTS
from jellyneko.anime import AnimeInfo
from jellyneko.info import MediaInfo
from jellyneko.jellyfin import Playback
from jellyneko.presence import build_activity, placeholders
from jellyneko.template import ENGLISH_PLACEHOLDERS, english_template_text, render_line

CFG = view(copy.deepcopy(DEFAULTS), "anime")   # Config, wie sie für Anime gilt


def episode(**changes) -> Playback:
    values = dict(item_id="E1", kind="Episode", title="One-Punch Man", episode_title="Der Stärkste", season=1,
                  episode=1, season_episodes=12, runtime=1440, position=600, fetched_at=1000.0)
    return Playback(**{**values, **changes})


class TemplateTest(unittest.TestCase):
    def test_english_conversion_preserves_format_and_custom_text(self):
        self.assertEqual(
            english_template_text("Custom {emoji.folge} S{staffel:02}E{folge:02} {custom} {{titel}}"),
            "Custom {emoji.episode} S{season:02}E{episode:02} {custom} {{titel}}",
        )

    def test_leerer_baustein_faellt_ganz_weg(self):
        values = {"a": "Eins", "b": None}
        self.assertEqual(render_line(["{a}", "⭐ {b}", "Drei"], values, " • "), "Eins • Drei")

    def test_kaputte_klammer_stuerzt_nicht_ab(self):
        self.assertEqual(render_line(["{a"], {"a": "x"}, " • "), "{a")


class ActivityTest(unittest.TestCase):
    def test_english_aliases_have_the_same_values_as_legacy_names(self):
        values = placeholders(episode(), None, CFG, speed=1.5)
        for legacy, english in ENGLISH_PLACEHOLDERS.items():
            with self.subTest(legacy=legacy):
                self.assertEqual(render_line("{" + english + "}", values, ""),
                                 render_line("{" + legacy + "}", values, ""))

    def test_english_templates_and_counter_format_render(self):
        cfg = copy.deepcopy(CFG)
        cfg["anzeige"]["zaehler_format"] = " ({episode} of {episode_count})"
        cfg["zeile_1"] = ["{emoji.title} {title}"]
        cfg["zeile_2"] = ["{emoji.episode} S{season:02}E{episode:02}",
                          "{episode_title}{episode_counter}"]
        activity = build_activity(episode(), None, cfg)
        self.assertEqual(activity["details"], "🎬 One-Punch Man")
        self.assertEqual(activity["state"], "📺 S01E01 • Der Stärkste (1 of 12)")

    def test_normale_folge(self):
        activity = build_activity(episode(), None, CFG)
        self.assertEqual(activity["details"], "🎬 One-Punch Man")
        self.assertEqual(activity["state"], "📺 S01E01 • Der Stärkste (1 of 12)")
        self.assertEqual(activity["type"], 3)   # „Schaut“

    def test_pause_zeigt_uhr_seit_pause(self):
        activity = build_activity(episode(paused=True), None, CFG, paused_since=900.0)
        self.assertEqual(activity["state"], "⏸️ Paused • S01E01 (1 of 12)")
        self.assertEqual(activity["timestamps"], {"start": 900_000})   # ohne Ende = laufende Uhr

    def test_tempo_balken_laeuft_in_echter_zeit(self):
        stamps = build_activity(episode(), None, CFG, speed=1.5)["timestamps"]
        self.assertEqual(stamps["end"] - stamps["start"], 1440 / 1.5 * 1000)   # 24 Min. bei 1.5x = 16 Min.

    def test_film_ohne_staffel_hat_keine_leere_zeile_2(self):
        activity = build_activity(episode(kind="Movie", season=None, episode=None, episode_title=None), None, CFG)
        self.assertNotIn("state", activity)

    def test_langer_folgentitel_wird_gekuerzt(self):
        state = build_activity(episode(episode_title="Ein wirklich sehr langer Folgentitel"), None, CFG)["state"]
        self.assertIn("Ein wirklich sehr l…", state)

    def test_anime_film_hat_zeile_2(self):
        pb = episode(kind="Movie", season=None, episode=None, episode_title=None, title="Chainsaw Man - The Movie: Reze Arc",
                     year=2025, rating=7.8, genres=["Animation", "Action"])
        self.assertEqual(build_activity(pb, None, CFG)["state"], "📅 2025 • ⭐ 7.8 • 🎭 Animation, Action")


# Wie „Der unglaubliche Hulk“ und „South Park“ auf dem echten Server
FILM_CFG, SERIE_CFG = (view(copy.deepcopy(DEFAULTS), art) for art in ("film", "serie"))
POSTER = "https://image.tmdb.org/t/p/w780/hulk.jpg"


def hulk(**changes) -> Playback:
    values = dict(item_id="M1", kind="Movie", title="Der unglaubliche Hulk", year=2008, rating=6.266, critic_rating=68,
                  official_rating="FSK-16", genres=["Science Fiction", "Action", "Abenteuer"], runtime=6727,
                  position=2832, fetched_at=1000.0, provider_ids={"Imdb": "tt0800080", "Tmdb": "1724"})
    return Playback(**{**values, **changes})


def south_park(**changes) -> Playback:
    values = dict(item_id="E1", kind="Episode", title="South Park", season=3, episode=1, season_episodes=17,
                  episode_title="Regenwald, Regenwald – du lässt mich völlig kalt", rating=8.4, year=1999,
                  runtime=1320, position=60, fetched_at=1000.0,
                  provider_ids={"Imdb": "tt0121955", "Tmdb": "2190", "Tvdb": "75897", "AniList": "1"})
    return Playback(**{**values, **changes})


class FilmSerieTest(unittest.TestCase):
    def test_film(self):
        activity = build_activity(hulk(), MediaInfo(source="Jellyfin", cover=POSTER), FILM_CFG)
        self.assertEqual(activity["details"], "🎬 Der unglaubliche Hulk")
        self.assertEqual(activity["state"], "📅 2008 • ⭐ 6.3 • 🎭 Science Fiction, Action")
        self.assertEqual(activity["details_url"], "https://letterboxd.com/tmdb/1724/")
        self.assertEqual(activity["assets"]["large_image"], "https://image.tmdb.org/t/p/w300_and_h300_face/hulk.jpg")
        self.assertEqual(activity["buttons"], [
            {"label": "IMDb", "url": "https://www.imdb.com/title/tt0800080/"},
            {"label": "Letterboxd", "url": "https://letterboxd.com/tmdb/1724/"},
        ])

    def test_film_pause_zeigt_stelle(self):
        state = build_activity(hulk(paused=True), None, FILM_CFG, paused_since=900.0)["state"]
        self.assertEqual(state, "⏸️ Paused • 47:12 / 1:52:07")

    def test_film_ohne_ids_hat_keine_buttons(self):
        self.assertNotIn("buttons", build_activity(hulk(provider_ids={}), None, FILM_CFG))

    def test_fsk_und_kritiker_als_platzhalter(self):
        cfg = copy.deepcopy(FILM_CFG)
        cfg["zeile_2"] = ["{fsk}", "🍅 {kritiker}"]
        self.assertEqual(build_activity(hulk(), None, cfg)["state"], "FSK-16 • 🍅 68 %")

    def test_serie(self):
        activity = build_activity(south_park(), None, SERIE_CFG)
        self.assertEqual(activity["details"], "🎬 South Park")
        self.assertEqual(activity["state"], "📺 S03E01 • Regenwald, Regenwal… (1 of 17)")
        self.assertEqual(activity["details_url"], "https://www.imdb.com/title/tt0121955/")
        self.assertEqual([b["url"] for b in activity["buttons"]],
                         ["https://www.imdb.com/title/tt0121955/", "https://www.themoviedb.org/tv/2190"])

    def test_serie_ignoriert_anime_ids(self):
        """Ein Plugin hat AniList 1 angehängt – bei Serien gibt es trotzdem keinen AniList-/MAL-Link."""
        cfg = copy.deepcopy(SERIE_CFG)
        cfg["buttons"] = [{"label": "AniList", "url": "{anilist_url}"}, {"label": "MAL", "url": "{mal_url}"}]
        self.assertNotIn("buttons", build_activity(south_park(), None, cfg))

    def test_letterboxd_nur_bei_filmen(self):
        cfg = copy.deepcopy(SERIE_CFG)
        cfg["buttons"] = [{"label": "Letterboxd", "url": "{letterboxd_url}"}]
        self.assertNotIn("buttons", build_activity(south_park(), None, cfg))

    def test_fehlender_button_rueckt_nach(self):
        cfg = copy.deepcopy(CFG)
        cfg["buttons"] = [*cfg["buttons"], {"label": "IMDb", "url": "{imdb_url}"}]
        anime = AnimeInfo(source="MyAnimeList", mal_id=30276)   # ohne AniList-ID
        buttons = build_activity(south_park(), anime, cfg)["buttons"]
        self.assertEqual([b["label"] for b in buttons], ["MyAnimeList", "IMDb"])

    def test_link_als_liste_nimmt_den_ersten_den_es_gibt(self):
        cfg = copy.deepcopy(CFG)
        cfg["links"]["titel"] = ["{mal_url}", "{imdb_url}"]
        self.assertEqual(build_activity(south_park(), None, cfg)["details_url"], "https://www.imdb.com/title/tt0121955/")


if __name__ == "__main__":
    unittest.main()
