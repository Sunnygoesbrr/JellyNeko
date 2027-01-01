"""Arten: welche Bibliothek welche Art ist, und dass jede Art ihre eigene Config hat (nichts funkt rein)."""

import copy
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from jellyneko import arten, config, config_names
from jellyneko.config import DEFAULTS
from jellyneko.jellyfin import Playback


def playback(library: str | None, kind: str = "Episode") -> Playback:
    return Playback(item_id="X", kind=kind, title="Titel", library=library)


class ArtTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = copy.deepcopy(DEFAULTS)

    def test_raten_ohne_eintrag(self):
        self.assertEqual(arten.art_of(playback("Anime"), self.cfg), "anime")
        self.assertEqual(arten.art_of(playback("Anime Movies", "Movie"), self.cfg), "anime")
        self.assertEqual(arten.art_of(playback("Filme", "Movie"), self.cfg), "film")
        self.assertEqual(arten.art_of(playback("Serien"), self.cfg), "serie")
        self.assertEqual(arten.art_of(playback("Cartoon"), self.cfg), "serie")
        self.assertEqual(arten.art_of(playback(None, "Movie"), self.cfg), "film")   # Bibliothek unbekannt

    def test_eintrag_gewinnt_gross_klein_egal(self):
        self.cfg["arten"] = {"filme": "Anime", "Cartoon": "film"}
        self.assertEqual(arten.art_of(playback("Filme", "Movie"), self.cfg), "anime")
        self.assertEqual(arten.art_of(playback("Cartoon"), self.cfg), "film")

    def test_tippfehler_wird_geraten_und_gemeldet(self):
        self.cfg["arten"] = {"Filme": "flim"}
        self.assertEqual(arten.art_of(playback("Filme", "Movie"), self.cfg), "film")
        self.assertIn("flim", arten.problems(self.cfg)[0])

    def test_jede_art_hat_eigene_zeilen_links_buttons(self):
        anime, film, serie = (arten.view(self.cfg, a) for a in ("anime", "film", "serie"))
        self.assertEqual([b["label"] for b in anime["buttons"]], ["AniList", "MyAnimeList"])
        self.assertEqual([b["label"] for b in film["buttons"]], ["IMDb", "Letterboxd"])
        self.assertEqual([b["label"] for b in serie["buttons"]], ["IMDb", "TMDB"])
        self.assertEqual(film["links"]["titel"], "{letterboxd_url}")
        self.assertNotIn("zeile_2_special", film)

    def test_aenderung_bei_anime_funkt_nicht_in_filme(self):
        self.cfg["anime"]["zeile_2"] = ["NUR ANIME"]
        self.cfg["anime"]["buttons"] = []
        film = arten.view(self.cfg, "film")
        self.assertNotEqual(film["zeile_2"], ["NUR ANIME"])
        self.assertEqual(len(film["buttons"]), 2)

    def test_gemeinsames_pro_art_ueberschreibbar(self):
        self.cfg["film"]["hover"] = {"cover": "🍿"}
        self.assertEqual(arten.view(self.cfg, "film")["hover"], {**DEFAULTS["hover"], "cover": "🍿"})
        self.assertEqual(arten.view(self.cfg, "anime")["hover"]["cover"], DEFAULTS["hover"]["cover"])


class ConfigTest(unittest.TestCase):
    def test_legacy_placeholders_translate_with_backup_and_keep_custom_text(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        original = '[anime]\nzeile_1 = ["My {titel} ({staffel:02})", "{custom_field}"]\n'
        path.write_text(original, encoding="utf-8")
        self.assertTrue(config._migrate_legacy_placeholders(path))
        self.assertEqual(tomllib.loads(path.read_text(encoding="utf-8"))["anime"]["zeile_1"],
                         ["My {title} ({season:02})", "{custom_field}"])
        self.assertEqual(len(list((tmp / "backups").glob("*/config.toml"))), 1)
        self.assertFalse(config._migrate_legacy_placeholders(path))

    def test_exact_legacy_comment_block_translates_without_changing_value(self):
        from jellyneko.legacy_config_blocks import LEGACY_COMMENT_BLOCKS

        before, after = LEGACY_COMMENT_BLOCKS["[jellyfin]#1|geraet#1"]
        original = "[jellyfin]\n" + "\n".join(before) + "\n" + 'geraet = "My PC"\n'
        translated, changed = config._translate_comment_blocks(original)
        self.assertTrue(changed)
        self.assertIn("\n".join(after), translated)
        self.assertEqual(tomllib.loads(translated), tomllib.loads(original))
        self.assertEqual(config._translate_comment_blocks(translated), (translated, False))
        custom = original.replace(before[1], "# My own note")
        self.assertEqual(config._translate_comment_blocks(custom), (custom, False))

    def test_known_legacy_comments_are_translated_with_backup(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        original = ('#  Diese Datei steuert ALLES, was in Discord zu sehen ist.\n'
                    '# My own note: bitte so lassen\n'
                    '[jellyfin]\nabfrage_intervall = 9\n'
                    'bibliotheken = ["Anime"]\n'
                    '[anzeige]\nzaehler_format = " ({folge} von {folgen})"\n')
        path.write_text(original, encoding="utf-8")
        with patch.object(config, "CONFIG_PATH", path), patch.object(config, "CREDENTIALS_PATH", tmp / "credentials.dat"):
            store = config.ConfigStore()
            self.assertTrue(store.reload_if_changed())
        migrated = path.read_text(encoding="utf-8")
        self.assertIn("#  This file controls everything shown in Discord.", migrated)
        self.assertIn("# My own note: bitte so lassen", migrated)
        self.assertEqual(tomllib.loads(migrated)["jellyfin"]["check_interval"], 9)
        self.assertEqual(tomllib.loads(migrated)["display"]["episode_count_format"], " ({episode} of {episode_count})")
        saved = list((tmp / "backups").glob("*/config.toml"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text(encoding="utf-8"), original)
        after_first = path.read_bytes()
        self.assertFalse(config._migrate_legacy_comments(path))
        self.assertEqual(path.read_bytes(), after_first)
        self.assertEqual(len(list((tmp / "backups").iterdir())), 1)

    def test_unlisted_or_inline_comments_are_untouched(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        content = ('# custom Pausiert note\n'
                   '[hover]\ncover = "test" # „über dem Cover"\n')
        path.write_text(content, encoding="utf-8")
        self.assertFalse(config._migrate_legacy_comments(path))
        self.assertEqual(path.read_text(encoding="utf-8"), content)
        self.assertFalse((tmp / "backups").exists())

    def test_ambiguous_template_separators_and_library_examples_are_untouched(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        content = ('# ───────────────────────────────────────────────────────────────────────────\n'
                   '# "Anime" = "anime"\n'
                   '# "Anime Movies" = "anime"\n')
        path.write_text(content, encoding="utf-8")
        self.assertFalse(config._migrate_legacy_comments(path))
        self.assertEqual(path.read_text(encoding="utf-8"), content)
        self.assertFalse((tmp / "backups").exists())
        self.assertTrue(all(source != target for source, target in config.LEGACY_COMMENT_TRANSLATIONS.items()))
        self.assertTrue(all(source != target for source, target in config.LEGACY_COMMENT_TRANSLATIONS.items()))

    def test_legacy_defaults_are_migrated_once_with_backup(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        original = ('# preserve this comment\n[anime]\n'
                    'zeile_2_pause = ["{emoji.pause} Pausiert", "S{staffel:02}E{folge:02}{zaehler}"]\n'
                    'zeile_2_special_pause = ["{emoji.pause} Pausiert", "{kennung}{zaehler}"]\n'
                    '\n[film]\nzeile_2_pause = ["{emoji.pause} Pausiert", "{position} / {laenge}"]\n'
                    '\n[serie]\nzeile_2_film_pause = ["{emoji.pause} Pausiert", "{position} / {laenge}"]\n'
                    '\n[anzeige]\nzaehler_format = " ({folge} von {folgen})"\n'
                    '\n[jellyfin]\nurl = "http://server"\napi_key = "keep-me"\n')
        path.write_text(original, encoding="utf-8")
        parsed = tomllib.loads(original)
        self.assertTrue(config._migrate_legacy_defaults(path, parsed))
        migrated_text = path.read_text(encoding="utf-8")
        migrated = tomllib.loads(migrated_text)
        self.assertEqual(migrated["anime"]["zeile_2_pause"][0], "{emoji.pause} Paused")
        self.assertEqual(migrated["anime"]["zeile_2_special_pause"][0], "{emoji.pause} Paused")
        self.assertEqual(migrated["film"]["zeile_2_pause"][0], "{emoji.pause} Paused")
        self.assertEqual(migrated["serie"]["zeile_2_film_pause"][0], "{emoji.pause} Paused")
        self.assertEqual(migrated["anzeige"]["zaehler_format"], " ({folge} of {folgen})")
        self.assertIn("# preserve this comment", migrated_text)
        saved = list((tmp / "backups").glob("*/config.toml"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(tomllib.loads(saved[0].read_text(encoding="utf-8")), tomllib.loads(original))
        self.assertEqual(migrated["jellyfin"]["api_key"], "keep-me")
        after_first = path.read_bytes()
        self.assertFalse(config._migrate_legacy_defaults(path, migrated))
        self.assertEqual(path.read_bytes(), after_first)
        self.assertEqual(len(list((tmp / "backups").iterdir())), 1)

    def test_custom_values_are_not_migrated(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        content = '[anime]\nzeile_2_pause = ["⏸️ Custom pause"]\n[anzeige]\nzaehler_format = " Ep {folge} / {folgen}"\n'
        path.write_text(content, encoding="utf-8")
        self.assertFalse(config._migrate_legacy_defaults(path, tomllib.loads(content)))
        self.assertEqual(path.read_text(encoding="utf-8"), content)
        self.assertFalse((tmp / "backups").exists())

    def test_alte_config_gilt_fuer_anime(self):
        """Vor den Arten standen Zeilen in [anzeige], Links in [links], Buttons in [[buttons]]."""
        user = {"anzeige": {"trenner": " | ", "zeile_2": ["ALT"]}, "links": {"titel": "{anilist_url}"},
                "buttons": [{"label": "X", "url": "{mal_url}"}]}
        moved = config._upgrade(user)
        merged = config._merge(DEFAULTS, user)
        self.assertEqual(len(moved), 3)
        self.assertEqual(merged["anime"]["zeile_2"], ["ALT"])
        self.assertEqual(merged["anime"]["links"]["titel"], "{anilist_url}")
        self.assertEqual(merged["anime"]["buttons"], [{"label": "X", "url": "{mal_url}"}])
        self.assertEqual(merged["anzeige"]["trenner"], " | ")                      # Gemeinsames bleibt
        self.assertEqual(merged["film"]["buttons"], DEFAULTS["film"]["buttons"])   # Filme unberührt

    def test_beispiel_config_ist_wie_die_standardwerte(self):
        example = config_names.to_internal(
            tomllib.loads(config.resource("config.example.toml").read_text(encoding="utf-8")))
        self.assertEqual(config._upgrade(example), [], "Beispiel darf nicht im alten Format sein")
        for art in arten.ARTEN:
            for key, value in DEFAULTS[art].items():
                self.assertEqual(example[art][key], value, f"[{art}] {key}")

    def test_art_mit_leerzeichen_schreiben(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        shutil.copyfile(config.resource("config.example.toml"), path)
        config._write_toml_value(path, "media_types", "Anime Movies", "anime")
        config._write_toml_value(path, "media_types", "Filme", "film")
        config._write_toml_value(path, "media_types", "Anime Movies", "film")   # vorhandene Zeile ersetzen
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["media_types"], {"Anime Movies": "film", "Filme": "film"})
        text = path.read_text(encoding="utf-8")
        self.assertLess(text.index('"Anime Movies" = "film"'), text.index('Filme = "film"'), "Reihenfolge bleibt")

    def test_neuer_wert_kommt_hinter_mehrzeilige_liste(self):
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "config.toml"
        path.write_text('[film]\nzeile_2 = [\n  "{jahr}",\n  "{rating}",\n]\n\n[serie]\nzeile_1 = "x"\n', encoding="utf-8")
        config._write_toml_value(path, "film", "zeile_1", ["{titel}"])
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["film"], {"zeile_2": ["{jahr}", "{rating}"], "zeile_1": ["{titel}"]})
        self.assertEqual(data["serie"], {"zeile_1": "x"})


if __name__ == "__main__":
    unittest.main()
