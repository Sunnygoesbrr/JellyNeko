"""Fenster → Einstellungen → Verhalten: Schalter schreiben richtig in die config.toml.

Gearbeitet wird mit einer Kopie von config.example.toml im Temp-Ordner – deine config.toml bleibt unberührt.
"""

import shutil
import tempfile
import tkinter as tk
from tkinter import ttk
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from jellyneko import config, config_names
from jellyneko.options import OPTIONS, _emoji_sets
from jellyneko.problems import ProblemStore
from jellyneko.window import StatusWindow, help_button, original_cover_url
from jellyneko.theme import C
from jellyneko.worker import Status

OPT = {o.id: o for o in OPTIONS}


class Lines:
    """Ersatz für das Log-Gedächtnis des Fensters (app.MemoryLog)."""
    lines, count = [], 0


class FakeWorker:
    def __init__(self, store: config.ConfigStore) -> None:
        self.config, self.status, self.sharing, self.woken = store, Status(), True, 0
        self.problems = ProblemStore()
        self._sent = None

    def wake(self) -> None:
        self.woken += 1


class OptionsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.path = tmp / "config.toml"
        shutil.copyfile(config.resource("config.example.toml"), self.path)
        patch = mock.patch.object(config, "CONFIG_PATH", self.path)   # write() schreibt nur in die Kopie
        patch.start()
        self.addCleanup(patch.stop)

        store = config.ConfigStore()
        store.data = config._merge(config.DEFAULTS, self.saved())
        self.worker = FakeWorker(store)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.window = StatusWindow(self.root, self.worker, Lines(), lambda: None, lambda: None)
        self.vars = self.window.option_vars

    def saved(self) -> dict:
        """Saved file, with the names used by the code."""
        return config_names.to_internal(tomllib.loads(self.path.read_text(encoding="utf-8")))

    def set(self, option_id: str, value) -> None:
        self.vars[option_id].set(value)
        self.window._save_option(OPT[option_id])

    def test_zeigt_werte_aus_der_config(self):
        self.assertEqual(self.vars["discord.folgenwechsel_puffer"].get(), "15")
        self.assertEqual(self.vars["anime.quelle"].get(), "MyAnimeList")
        self.assertTrue(self.vars["discord.tempo_erkennen"].get())
        self.assertEqual(len(self.window.option_widgets["anzeige.emoji_set"].cget("values")), 4)

    def test_emoji_set_names_are_english_but_keep_config_keys(self):
        choices = _emoji_sets({"emoji_sets": {
            "standard": {"titel": "🎬", "folge": "📺", "pause": "⏸️"},
            "anime": {"titel": "🍥", "folge": "🎞️", "pause": "💤"},
            "cute": {"titel": "🌸", "folge": "💫", "pause": "🫧"},
            "nacht": {"titel": "🌙", "folge": "🔮", "pause": "🌑"},
            "my_custom": {"titel": "🐈"},
        }})
        self.assertEqual(list(choices), ["standard", "anime", "cute", "nacht", "my_custom"])
        self.assertEqual([choices[k].split("   ", 1)[0] for k in choices],
                         ["Standard", "Anime", "Cute", "Night", "My Custom"])

    def test_speichern(self):
        self.set("discord.folgenwechsel_puffer", "20")
        self.set("anime.quelle", "AniList")
        self.set("discord.tempo_erkennen", False)
        saved = self.saved()
        self.assertEqual(saved["discord"]["folgenwechsel_puffer"], 20)
        self.assertEqual(saved["anime"]["quelle"], "anilist")
        self.assertIs(saved["discord"]["tempo_erkennen"], False)
        self.assertEqual(self.worker.woken, 3, "Worker soll die Config sofort neu laden")

    def test_kommentare_bleiben(self):
        before = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.lstrip().startswith("#")]
        self.set("discord.pause_ausblenden_nach", "30")
        after = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.lstrip().startswith("#")]
        self.assertEqual(before, after)

    def test_ungueltige_zahl_wird_abgelehnt(self):
        for wrong in ("abc", "-1", "9999"):
            self.set("discord.pause_ausblenden_nach", wrong)
            self.assertEqual(self.saved()["discord"]["pause_ausblenden_nach"], 20)
            self.assertEqual(self.vars["discord.pause_ausblenden_nach"].get(), "20", "Feld zurück auf den alten Wert")

    def test_ton_auswahl_mit_eigener_wav(self):
        self.assertEqual(self.vars["meldungen.ton"].get(), "Ping (instant message)")
        self.set("meldungen.ton", "Off")
        self.assertEqual(self.saved()["meldungen"]["ton"], "aus")
        self.worker.config.data["meldungen"]["ton"] = "C:\\Sounds\\nyan.wav"   # von Hand in der config.toml
        self.window._refresh_options()
        self.assertEqual(self.vars["meldungen.ton"].get(), "Custom: nyan.wav")

    def test_handaenderung_in_der_config_wird_angezeigt(self):
        self.worker.config.data["discord"]["folgenwechsel_puffer"] = 7
        self.window._refresh_options()
        self.assertEqual(self.vars["discord.folgenwechsel_puffer"].get(), "7")

    def test_bibliothek_art_waehlen(self):
        """Einstellungen → Bibliotheken: Art raten, „automatisch“ zeigen, Auswahl in [arten] speichern."""
        self.window._server_libs = [("Anime", "tvshows"), ("Anime Movies", "movies"), ("Filme", "movies"),
                                    ("Cartoon", "tvshows")]
        self.window._draw_libraries()

        def shown() -> dict[str, tuple[str, bool]]:   # Bibliothek -> (Art im Fenster, „automatisch“ daneben)
            rows = {}
            for row in self.window.lib_list.winfo_children():
                widgets = row.winfo_children()
                name = widgets[0].cget("text")
                art = next(w.get() for w in widgets if isinstance(w, ttk.Combobox))
                auto = any(isinstance(w, tk.Label) and w.cget("text") == "Automatic" for w in widgets)
                rows[name] = (art, auto)
            return rows

        self.assertEqual(shown(), {"Anime": ("Anime", True), "Anime Movies": ("Anime", True), "Filme": ("Movie", True),
                                   "Cartoon": ("TV show", True)})
        self.window._save_art("Anime Movies", "Movie")
        self.assertEqual(self.saved()["arten"], {"Anime Movies": "film"})
        self.assertEqual(shown()["Anime Movies"], ("Movie", False))
        self.assertEqual(self.worker.woken, 1)

    def test_leere_bibliotheksauswahl_speichert_teilen_aus(self):
        """Die UI darf bei leerer Auswahl keine zuvor gewählten Bibliotheken behalten."""
        self.window._server_libs = [("Anime", "tvshows"), ("Movies", "movies")]
        self.window._draw_libraries()
        for selected in self.window._lib_vars.values():
            selected.set(False)

        self.window._save_libraries()

        self.assertEqual(self.saved()["jellyfin"]["bibliotheken"], [])
        self.assertEqual(self.worker.woken, 1)

    def test_bibliotheksseite_laedt_vom_aktuellen_server(self):
        self.worker.config.data["jellyfin"].update(url="http://new-server:8096", api_key="new-key")

        class ImmediateThread:
            def __init__(self, target, daemon=True):
                self.target = target
            def start(self):
                self.target()
            def is_alive(self):
                return False

        client = mock.Mock()
        client.libraries.return_value = [("Current Movies", "movies")]
        with mock.patch("jellyneko.window.JellyfinClient", return_value=client) as factory, \
             mock.patch("jellyneko.window.threading.Thread", ImmediateThread):
            self.window.select_section("bibliotheken")

        factory.assert_called_once_with("http://new-server:8096", "new-key")
        client.libraries.assert_called_once_with()
        self.assertEqual(self.window._server_libs, [("Current Movies", "movies")])
        self.assertIn("Current Movies", self.window._lib_vars)

    def test_media_type_editor_saves_values_under_selected_type(self):
        self.window.media_kind.set("Movies")
        self.window._show_media_type()
        self.window.media_vars["zeile_1"].set("{titel} ({jahr}) | {emoji.rating} {rating}")
        self.window.media_vars["zeile_2"].set("{genres}")
        self.window.media_vars["zeile_2_pause"].set("Paused: {position}")

        self.window._save_media_type()

        saved = self.saved()["film"]
        self.assertEqual(saved["zeile_1"], ["{title} ({year})", "{emoji.rating} {rating}"])
        self.assertEqual(saved["zeile_2"], ["{genres}"])
        self.assertEqual(saved["zeile_2_pause"], ["Paused: {position}"])
        self.assertEqual(self.worker.woken, 1)

    def test_media_hover_text_is_editable_per_type(self):
        self.window.media_kind.set("Movies")
        self.window._show_media_type()
        self.window.media_hover_vars["cover"].set("Movie: {title}")
        self.window.media_hover_vars["pause"].set("Paused at {position}")
        self.assertIn("Movie: Example movie", self.window.media_hover_preview.cget("text"))
        self.window._save_media_type()

        saved = self.saved()
        self.assertEqual(saved["film"]["hover"]["cover"], "Movie: {title}")
        self.assertEqual(saved["film"]["hover"]["pause"], "Paused at {position}")
        self.assertEqual(saved["hover"]["cover"], "Click me")
        self.window.media_kind.set("TV shows")
        self.window._show_media_type()
        self.assertEqual(self.window.media_hover_vars["cover"].get(), "Click me")

    def test_settings_wheel_scrolls_over_nested_media_editor(self):
        from types import SimpleNamespace

        self.root.deiconify()
        self.window.select("einstellungen")
        self.window.select_section("media_types")
        self.window._toggle_media_advanced()
        self.root.update()
        canvas = self.window.settings_canvas
        event = SimpleNamespace(delta=-120, x_root=canvas.winfo_rootx() + 10,
                                y_root=canvas.winfo_rooty() + 10)
        with mock.patch.object(canvas, "yview_scroll") as scroll:
            self.assertEqual(self.window._on_settings_wheel(event), "break")
            scroll.assert_called_once_with(1, "units")

    def test_setup_status_handles_missing_connection_values(self):
        self.worker.config.data["jellyfin"].update(url="", api_key="", benutzer="", bibliotheken=[])
        self.worker.config.data["discord"]["application_id"] = ""

        self.assertEqual(len(self.worker.config.missing()), 3, "server, sign-in and account; Discord is built in")
        self.assertEqual(self.window._chosen_libraries(), [])

    def test_preview_uses_pause_timer_without_progress(self):
        now = __import__("time").time()
        self.worker._sent = {"details": "Example", "state": "Paused", "timestamps": {"start": int((now - 90) * 1000)}}
        self.worker.status.speed = 1.5

        self.window._refresh_status(self.worker.status)

        self.assertEqual(self.window.preview_progress.winfo_manager(), "")
        self.assertIn("Paused for 1:", self.window.preview_time.cget("text"))
        self.assertNotIn("|", self.window.preview_time.cget("text"))

    def test_preview_shows_progress_during_playback(self):
        now = __import__("time").time()
        self.worker._sent = {"details": "Example", "state": "Episode 1", "timestamps": {
            "start": int((now - 60) * 1000), "end": int((now + 60) * 1000)}}
        self.worker.status.speed = 2.0

        self.window._refresh_status(self.worker.status)

        self.assertEqual(self.window.preview_progress.winfo_manager(), "pack")
        self.assertIn("/", self.window.preview_time.cget("text"))
        self.assertTrue(self.window.preview_time.cget("text").endswith("| 2.0×"))
        self.worker.status.speed = None
        self.window._refresh_status(self.worker.status)
        self.assertTrue(self.window.preview_time.cget("text").endswith("| 1.0×"))

    def test_help_badge_shows_themed_hover_without_click_action(self):
        row = tk.Frame(self.root, bg=C["panel"])
        row._help_row = True
        name = tk.Label(row, text="Cover source", bg=C["panel"])
        name.pack()
        badge = help_button(row, "Cover source", "Artwork comes from Jellyfin.", [row])
        badge.pack()
        badge._help_show()
        popups = [widget for widget in badge.winfo_children() if isinstance(widget, tk.Toplevel)]
        self.assertEqual(len(popups), 1)
        self.assertEqual(popups[0].cget("bg"), C["accent"])
        self.assertEqual((row.cget("bg"), name.cget("bg")), (C["raised"], C["raised"]), "the setting is highlighted")
        self.assertEqual(badge.bind("<Button-1>"), "")
        badge._help_hide()
        self.assertEqual((row.cget("bg"), name.cget("bg")), (C["panel"], C["panel"]))
        self.assertEqual(len([w for w in badge.winfo_children() if isinstance(w, tk.Toplevel)]), 0)

    def test_media_example_updates_while_typing_and_explains_sources(self):
        self.window.media_kind.set("Movies")
        self.window._show_media_type()
        self.assertIn("Jellyfin", self.window.source_text.cget("text"))
        self.assertIn("TheMovieDb", self.window.source_text.cget("text"))
        self.window.media_vars["zeile_1"].set("Preview: {titel}")
        self.assertIn("Preview: Example movie", self.window.media_example.cget("text"))
        self.window.media_vars["zeile_2_pause"].set("Paused at {position}")
        self.assertIn("Paused at 03:15", self.window.media_pause_example.cget("text"))
        self.assertNotEqual(self.saved()["film"]["zeile_1"], ["Preview: {titel}"])
        self.window.media_kind.set("TV shows")
        self.window._show_media_type()
        self.assertIn("season poster first", self.window.source_text.cget("text"))

    def test_recent_events_start_at_left_even_after_long_line(self):
        previous = Lines.lines, Lines.count
        self.addCleanup(lambda: (setattr(Lines, "lines", previous[0]), setattr(Lines, "count", previous[1])))
        Lines.lines = ["01.01. 12:00:00  INFO  " + "A long event " * 80]
        Lines.count += 1
        self.window._draw_log(self.window.recent_log, compact=True)
        self.assertEqual(self.window.recent_log.xview()[0], 0.0)

    def test_media_type_advanced_controls_start_hidden(self):
        self.assertEqual(self.window.media_advanced_box.winfo_manager(), "")
        self.window._toggle_media_advanced()
        self.assertEqual(self.window.media_advanced_box.winfo_manager(), "pack")

    def test_backup_label_describes_contents(self):
        folder = self.path.parent / "backup-example"
        folder.mkdir()
        (folder / "manifest.json").write_text(
            '{"created_at":"2027-01-01T10:20:30+01:00","includes_cache_logs":true}', encoding="utf-8")
        label = self.window._backup_label(folder)
        self.assertIn("Settings + cache and logs", label)
        self.assertNotIn("2027-01-01_", label)

    def test_preview_tries_original_cover_when_square_preview_fails(self):
        from io import BytesIO
        from PIL import Image
        import requests

        class ImmediateThread:
            def __init__(self, target, daemon=True):
                self.target = target
            def start(self):
                self.target()

        image = BytesIO()
        Image.new("RGB", (40, 60), "purple").save(image, format="PNG")
        response = mock.Mock(content=image.getvalue())
        with mock.patch("jellyneko.window.threading.Thread", ImmediateThread), \
             mock.patch("jellyneko.window.requests.get", side_effect=[requests.ConnectionError(), response]) as get:
            self.window._show_cover("https://square.example/image", "https://original.example/image")
            self.worker._sent = {"assets": {"large_image": "https://square.example/image",
                                             "large_url": "https://original.example/image"}}
            self.window._refresh_status(self.worker.status)
        self.assertEqual(get.call_count, 2)
        self.assertIsNotNone(self.window._cover_photo)

    def test_preview_shows_discord_hover_text_and_opens_buttons(self):
        self.worker._sent = {
            "assets": {"large_text": "Cover tooltip", "small_text": "Paused tooltip"},
            "buttons": [{"label": "AniList", "url": "https://anilist.co/anime/1"},
                        {"label": "MyAnimeList", "url": "https://myanimelist.net/anime/1"}],
        }
        self.window._refresh_status(self.worker.status)
        self.window.preview_cover._hover_show()
        cover_tip = next(widget for widget in self.window.preview_cover.winfo_children()
                         if isinstance(widget, tk.Toplevel))
        self.assertEqual(cover_tip.winfo_children()[0].cget("text"), "Cover tooltip")
        self.window.preview_cover._hover_hide()
        self.window.preview_small_icon._hover_show()
        icon_tip = next(widget for widget in self.window.preview_small_icon.winfo_children()
                        if isinstance(widget, tk.Toplevel))
        self.assertEqual(icon_tip.winfo_children()[0].cget("text"), "Paused tooltip")
        self.window.preview_small_icon._hover_hide()
        buttons = self.window.preview_buttons.winfo_children()
        self.assertEqual([button.cget("text") for button in buttons], ["AniList", "MyAnimeList"])
        with mock.patch("jellyneko.window.os.startfile") as open_url:
            buttons[0].invoke()
            open_url.assert_called_once_with("https://anilist.co/anime/1")

    def test_discord_buttons_stay_in_footer_when_playback_pauses(self):
        now = __import__("time").time()
        buttons = [{"label": "AniList", "url": "https://anilist.co/anime/1"},
                   {"label": "MyAnimeList", "url": "https://myanimelist.net/anime/1"}]
        self.root.deiconify()
        self.root.geometry("800x720+100+100")
        self.worker._sent = {"details": "Example", "state": "Episode 1", "buttons": buttons,
                             "timestamps": {"start": int((now - 60) * 1000),
                                            "end": int((now + 60) * 1000)}}
        self.window._refresh_status(self.worker.status)
        self.root.update()
        playing_y = self.window.preview_buttons.winfo_rooty()

        self.worker._sent = {"details": "Example", "state": "Paused", "buttons": buttons,
                             "timestamps": {"start": int((now - 30) * 1000)}}
        self.window._refresh_status(self.worker.status)
        self.root.update()

        self.assertIs(self.window.preview_buttons.master, self.window.share_btn.master)
        self.assertEqual(self.window.preview_buttons.winfo_rooty(), playing_y)

    def test_preview_uses_uncropped_original_poster(self):
        from io import BytesIO
        from PIL import Image

        square = "https://wsrv.nl/?url=https%3A%2F%2Fexample.com%2Fposter.jpg&w=256&h=256&fit=cover"
        self.assertEqual(original_cover_url(square), "https://example.com/poster.jpg")

        class ImmediateThread:
            def __init__(self, target, daemon=True):
                self.target = target
            def start(self):
                self.target()

        image = BytesIO()
        Image.new("RGB", (40, 80), "purple").save(image, format="PNG")
        response = mock.Mock(content=image.getvalue())
        with mock.patch("jellyneko.window.threading.Thread", ImmediateThread), \
             mock.patch("jellyneko.window.requests.get", return_value=response) as get:
            self.worker._sent = {"assets": {"large_image": square}}
            self.window._refresh_status(self.worker.status)
        get.assert_called_once_with("https://example.com/poster.jpg", timeout=6)
        self.assertLess(self.window._cover_photo.width(), self.window._cover_photo.height())
        self.window._open_full_cover()
        self.assertTrue(any(isinstance(widget, tk.Toplevel) for widget in self.root.winfo_children()))

    def press(self, text: str, tick: bool = False) -> None:
        """Press a button of the dialog that opens next."""
        def act():
            window = next(w for w in self.root.winfo_children() if hasattr(w, "choices"))
            window.checked.set(tick)
            window.choices[text].invoke()
        self.root.after(50, act)

    def reset_with(self, button: str, tick: bool = False):
        self.window.on_restart = mock.Mock()
        with mock.patch("jellyneko.window.backup.create_backup", return_value=Path("saved")) as create, \
             mock.patch("jellyneko.window.backup.schedule_full_reset") as schedule, \
             mock.patch("jellyneko.window.autostart.set_enabled") as autostart:
            self.press(button, tick)
            self.window._reset_everything()
            self.root.after(200, self.root.quit)
            self.root.mainloop()
        return create, schedule, autostart

    def test_reset_with_backup(self):
        create, schedule, autostart = self.reset_with("Back up and reset")
        create.assert_called_once()
        self.assertTrue(create.call_args.kwargs["include_cache_logs"])
        self.assertEqual(schedule.call_args.kwargs, {"delete_backups": False, "keep": "saved"})
        autostart.assert_called_once_with(False)
        self.window.on_restart.assert_called_once()

    def test_reset_without_backup_can_delete_old_backups(self):
        create, schedule, _ = self.reset_with("Delete without backup", tick=True)
        create.assert_not_called()
        self.assertEqual(schedule.call_args.kwargs, {"delete_backups": True, "keep": None})

    def test_cancelled_reset_changes_nothing(self):
        create, schedule, autostart = self.reset_with("Cancel", tick=True)
        for call in (create, schedule, autostart, self.window.on_restart):
            call.assert_not_called()

    def test_deleting_the_cache_restarts(self):
        self.window.on_restart = mock.Mock()
        with mock.patch("jellyneko.window.backup.schedule_cache_reset") as schedule:
            self.press("Delete and restart")
            self.window._delete_cache()
            self.root.after(200, self.root.quit)
            self.root.mainloop()
        schedule.assert_called_once()
        self.window.on_restart.assert_called_once()

    def test_status_symbols(self):
        symbol = self.window._symbol
        self.assertEqual(symbol(True, "Connected"), "ok")
        self.assertEqual(symbol(False, "Unavailable"), "error")
        self.assertEqual(symbol(None, "Primary · Ready"), "standby")
        self.assertEqual(symbol(None, "Off — no client ID"), "off")
        self.assertEqual(symbol(None, "Paused"), "off")

    def test_changing_server_clears_previous_library_permissions(self):
        self.worker.config.data["jellyfin"]["bibliotheken"] = ["Anime"]
        self.window.cred_vars["jellyfin.url"].set("new-server:8096")
        self.window.cred_vars["jellyfin.api_key"].set("new-key")
        self.window.cred_vars["jellyfin.benutzer"].set("Mia")
        with mock.patch.object(self.worker.config.credentials, "save"):
            self.window._save_credentials()
        self.assertEqual(self.saved()["jellyfin"]["bibliotheken"], [])
        self.assertEqual(self.window._chosen_libraries(), [])


if __name__ == "__main__":
    unittest.main()
