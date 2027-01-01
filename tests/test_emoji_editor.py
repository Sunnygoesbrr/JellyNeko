"""Own emoji sets: paste, save, change and delete in the window, without touching anything else in config.toml."""

import tomllib
import unittest
from unittest import mock

from jellyneko import arten, config
from jellyneko.emoji_editor import MAIN, PARTS, key_for, read_pasted, split_emojis
from tests import test_options


class ReadPastedTest(unittest.TestCase):
    def test_list_without_labels(self):
        for text in ("🐱 🍿 📅", "🐱🍿📅", "🐱, 🍿, 📅", "🐱\n🍿\n📅"):
            self.assertEqual(read_pasted(text), ["🐱", "🍿", "📅"], text)

    def test_combined_emojis_stay_together(self):
        emojis = ["🕰️", "👨‍👩‍👧", "🇩🇪", "👍🏽", "⏸️", "1️⃣", "(=◕ᆽ◕=)"]
        self.assertEqual(split_emojis(" ".join(emojis)), emojis)
        self.assertEqual(split_emojis("".join(emojis[:6])), emojis[:6])

    def test_lists_with_labels(self):
        wanted = {"titel": "🐱", "folge": "🍿", "pause": "😴"}
        for text in ("Title: 🐱\nEpisode: 🍿\nPaused: 😴", "- **Title:** 🐱\n- **Episode:** 🍿\n- **Pause:** 😴",
                     'title = "🐱"\nepisode = "🍿"\npause = "😴"', "Title - 🐱\nEpisode – 🍿\nPause — 😴"):
            self.assertEqual(read_pasted(text), wanted, text)
        self.assertEqual(read_pasted("Name: Cats\nTitle: 🐱"), {"name": "Cats", "titel": "🐱"})

    def test_names_become_safe_keys(self):
        self.assertEqual(key_for("Meine Kätzchen!", {}), "meine_katzchen")
        self.assertEqual(key_for("猫", {}), "set")
        self.assertEqual(key_for("犬", {"set": {"name": "猫"}}), "set_2")
        self.assertEqual(key_for("猫", {"set": {"name": "猫"}}), "set")


class EmojiEditorTest(test_options.OptionsTest):
    """Uses the window of test_options; its own tests are not repeated."""

    def setUp(self):
        super().setUp()
        self.editor = self.window.emoji_editor
        self.before = self.path.read_text(encoding="utf-8")

    def fill(self, name="Movie Night", **emojis):
        self.editor.name.set(name)
        for key, value in (emojis or {"titel": "🐱", "folge": "🍿", "pause": "😴"}).items():
            self.editor.values[key].set(value)

    def choices(self):
        return [v.split("   ")[0] for v in self.window.option_widgets["anzeige.emoji_set"].cget("values")]

    def paste(self, text, into="titel"):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        return self.editor._paste(into)

    def test_save_adds_and_selects_the_set(self):
        self.fill()
        self.editor.save()
        self.assertEqual(self.choices()[-1], "Movie Night")
        self.assertTrue(self.vars["anzeige.emoji_set"].get().startswith("Movie Night"))
        self.assertIn("🐱 Example anime", self.window.media_example.cget("text"))
        raw = tomllib.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["emoji_sets"]["movie_night"]["title"], "🐱")
        self.assertEqual(raw["display"]["emoji_set"], "movie_night")
        self.assertEqual(self.saved()["emoji_sets"]["standard"]["titel"], "🎬")

    def test_change_an_existing_set(self):
        self.fill()
        self.editor.save()
        self.editor.values["titel"].set("")
        self.editor.load()
        self.assertEqual((self.editor.name.get(), self.editor.values["titel"].get()), ("Movie Night", "🐱"))
        self.editor.values["titel"].set("🐶")
        self.editor.save()
        self.assertEqual(self.saved()["emoji_sets"]["movie_night"]["titel"], "🐶")
        self.assertEqual(len(self.choices()), 5)

    def test_replacing_another_set_is_asked(self):
        self.fill()
        self.editor.save()
        self.editor._open(None)
        self.editor.values["titel"].set("🐶")
        with mock.patch("jellyneko.emoji_editor.dialogs.confirm", return_value=False):
            self.editor.save()
        self.assertEqual(self.saved()["emoji_sets"]["movie_night"]["titel"], "🐱")

    def test_delete_restores_the_file(self):
        self.fill()
        self.editor.save()
        self.worker.config.write("film.anzeige", "emoji_set", "movie_night")
        self.worker.config.data["film"]["anzeige"] = {"emoji_set": "movie_night"}
        with mock.patch("jellyneko.emoji_editor.dialogs.confirm", return_value=True):
            self.editor.delete()
        saved = self.saved()
        self.assertNotIn("movie_night", saved["emoji_sets"])
        self.assertEqual(saved["anzeige"]["emoji_set"], "standard")
        self.assertEqual(saved["film"].pop("anzeige"), {"emoji_set": "standard"})
        self.assertEqual(saved, config.config_names.to_internal(tomllib.loads(self.before)))
        self.assertEqual(len(self.choices()), 4)

    def test_built_in_sets_are_protected(self):
        for name in ("Standard", "night", "Nacht", "CUTE", "Anime!"):
            self.fill(name)
            self.editor.save()
        self.editor.load()   # Standard is selected
        self.assertEqual((self.editor.name.get(), self.editor.loaded), ("", None))
        self.editor.delete()
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before)

    def test_incomplete_input_is_explained(self):
        self.fill("")
        self.editor.save()
        self.assertIn("name", self.editor.message.cget("text"))
        self.fill("X", titel="", folge="", pause="")
        self.editor.save()
        self.assertIn("at least one", self.editor.message.cget("text"))
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before)

    def test_paste_spreads_a_list(self):
        self.assertEqual(self.paste("🐱 🍿 😴"), "break")
        self.assertEqual([self.editor.values[k].get() for k, _ in PARTS], ["🐱", "🍿", "😴", "📅", "⭐", "🎭"])
        self.paste("🐱 🍿 😴 📆 💯 🎨")
        self.assertEqual([self.editor.values[k].get() for k, _ in PARTS], ["🐱", "🍿", "😴", "📆", "💯", "🎨"])
        self.paste("A B C D E F G")
        self.assertIn("1 more", self.editor.message.cget("text"))
        self.assertIsNone(self.paste("🐶", "pause"), "a single emoji is pasted as usual")

    def test_three_emojis_are_enough_for_movies_too(self):
        self.fill()
        self.editor.save()
        saved = self.saved()["emoji_sets"]["movie_night"]
        self.assertEqual([saved[k] for k in ("jahr", "rating", "genres", "studio")], ["📅", "⭐", "🎭", "🏢"])
        self.window.media_kind.set("Movies")
        self.window._show_media_type()
        self.assertIn("📅", self.window.media_example.cget("text"))

    def test_boxes_match_the_list_and_the_default_texts(self):
        """The list above shows exactly the main emojis; a default text with another emoji needs a box here."""
        import re
        preview = self.window.option_widgets["anzeige.emoji_set"].cget("values")[0].split("   ")[1].split()
        standard = self.saved()["emoji_sets"]["standard"]
        self.assertEqual(preview, [standard[k] for k, _ in MAIN])
        data = self.saved()
        lines = str([data[kind] for kind in arten.ARTEN])
        used = {config.config_names.KEYS["emoji"].get(n, n) for n in re.findall(r"\{emoji\.(\w+)\}", lines)}
        self.assertEqual(used, {config.config_names.KEYS["emoji"].get(k, k) for k, _ in PARTS})

    def test_empty_parts_show_no_emoji(self):
        self.fill("Only title", titel="🐱")
        self.editor.save()
        self.assertEqual(arten.view(self.worker.config.data, "anime")["emoji_sets"]["only_title"]["folge"], "")
        self.assertIn("\nS01E02", self.window.media_example.cget("text"))


for _name in [n for n in vars(test_options.OptionsTest) if n.startswith("test_")]:
    setattr(EmojiEditorTest, _name, None)

if __name__ == "__main__":
    unittest.main()
