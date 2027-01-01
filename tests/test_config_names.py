"""config.toml uses English names; older German files keep working and are converted without losing anything."""

import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from jellyneko import config, config_names

OLD = """# my own note: nicht ändern
[jellyfin]
geraet = "My PC"
bibliotheken = [
  "Filme",
  "Anime",
]
[discord]
typ = "hoert"
status_anzeige = "zeile_2"
[arten]
"Anime Movies" = "film"
film = "serie"
[anzeige]
emoji_set = "nacht"
rating_stil = "von_zehn"
# zaehler_format = "mine"
[meldungen]
ton = "aus"   # quiet
[film]
zeile_1 = ["{title}"]
[film.anzeige]
emoji_set = "nacht"
[serie.links]
titel = "{imdb_url}"
[[serie.buttons]]
label = "IMDb"
url = "{imdb_url}"
[emoji_sets.nacht]
titel = "🌙"
"""


class ConfigNamesTest(unittest.TestCase):
    def test_old_file_is_converted_without_changing_its_meaning(self):
        new = config_names.translate(OLD)
        data = tomllib.loads(new)
        self.assertEqual(data["jellyfin"], {"device": "My PC", "libraries": ["Filme", "Anime"]})
        self.assertEqual(data["discord"], {"activity_type": "listening", "status_text": "line_2"})
        self.assertEqual(data["media_types"], {"Anime Movies": "movie", "film": "tv"}, "library names stay")
        self.assertEqual(data["display"], {"emoji_set": "night", "rating_style": "out_of_ten"})
        self.assertEqual(data["notifications"], {"sound": "off"})
        self.assertEqual(data["movie"], {"line_1": ["{title}"], "display": {"emoji_set": "night"}})
        self.assertEqual(data["tv"]["links"], {"title": "{imdb_url}"})
        self.assertEqual(data["emoji_sets"], {"night": {"title": "🌙"}})
        self.assertIn("# my own note: nicht ändern", new)
        self.assertIn('# episode_count_format = "mine"', new)
        self.assertIn("# quiet", new)
        self.assertEqual(config_names.to_internal(data), tomllib.loads(OLD))
        self.assertEqual(config_names.translate(new), new)

    def test_german_explanations_behind_settings_are_translated(self):
        old = '[anime.links]\nline_2 = ""                 # Klick auf Zeile 2\ntitle = "#  # mine"   # my note\n'
        self.assertEqual(config_names.translate(old), old.replace("# Klick auf Zeile 2", "# click line 2"))

    def test_every_name_survives_writing_and_reading(self):
        for section, values in config.DEFAULTS.items():
            for key, value in values.items():
                if isinstance(value, dict):
                    continue
                file_section, file_key, file_value = config_names.to_file(section, key, value)
                self.assertEqual(config_names.to_internal({file_section: {file_key: file_value}}), {section: {key: value}})

    def test_current_name_wins_over_old_name(self):
        for data in ({"film": {"zeile_1": "old"}, "movie": {"line_1": "new"}},
                     {"movie": {"line_1": "new", "zeile_1": "old"}}):
            self.assertEqual(config_names.to_internal(data), {"film": {"zeile_1": "new"}})

    def test_unsafe_conversion_leaves_the_file_alone(self):
        text = '[emoji_sets.nacht]\ntitel = "a"\n[emoji_sets.night]\ntitel = "b"\n'
        self.assertEqual(config_names.translate(text), text)

    def test_loading_converts_once_and_keeps_a_backup(self):
        folder = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = folder / "config.toml"
        path.write_text(OLD, encoding="utf-8")
        with patch.object(config, "CONFIG_PATH", path), patch.object(config, "CREDENTIALS_PATH", folder / "credentials.dat"):
            store = config.ConfigStore()
            self.assertTrue(store.reload_if_changed())
            self.assertEqual(store.data["discord"]["typ"], "hoert")
            self.assertEqual(store.data["jellyfin"]["bibliotheken"], ["Filme", "Anime"])
            store.write("film", "zeile_1", ["x"])
            self.assertEqual(tomllib.loads(path.read_text(encoding="utf-8"))["movie"]["line_1"], ["x"])
            store._stamp = None
            store.reload_if_changed()
        saved = list(folder.glob("backups/*/config.toml"))
        self.assertEqual([p.read_text(encoding="utf-8") for p in saved], [OLD])

    def test_example_contains_no_german_names(self):
        text = config.resource("config.example.toml").read_text(encoding="utf-8")
        self.assertEqual(config_names.translate(text), text)


if __name__ == "__main__":
    unittest.main()
