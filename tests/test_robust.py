"""Small mistakes and accidents must not stop JellyNeko."""

import queue
import shutil
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jellyneko import anime, config, startcheck
from jellyneko.app import App
from jellyneko.presence import _counter
from jellyneko.worker import Worker
from tests import test_options


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.path = self.folder / "config.toml"

    def write(self, text, *change):
        self.path.write_text(text, encoding="utf-8")
        config._write_toml_value(self.path, *change)
        return tomllib.loads(self.path.read_text(encoding="utf-8"))

    def test_lists_with_brackets_and_hashes_in_the_text(self):
        text = '[a]\nrow = ["[x] # 1",  # note ]\n  "b",\n]\nlast = 1\n\n[b]\nrow = 2\n'
        self.assertEqual(self.write(text, "a", "row", ["new"]), {"a": {"row": ["new"], "last": 1}, "b": {"row": 2}})
        self.assertEqual(self.write(text, "a", "other", 5)["a"], {"row": ["[x] # 1", "b"], "last": 1, "other": 5})

    def test_reader_never_sees_half_a_file(self):
        self.path.write_text("[a]\nx = 0\n" + "# filler\n" * 3000 + "[z]\nend = 1\n", encoding="utf-8")
        broken, done = [], threading.Event()

        def read():
            while not done.is_set():
                try:
                    if "z" not in tomllib.loads(self.path.read_text(encoding="utf-8")):
                        broken.append("half")
                except PermissionError:
                    pass
                except tomllib.TOMLDecodeError as exc:
                    broken.append(str(exc))

        reader = threading.Thread(target=read)
        reader.start()
        try:
            for number in range(10):
                config._write_toml_value(self.path, "a", "x", number)
        finally:
            done.set()
            reader.join()
        self.assertEqual(broken, [])
        self.assertEqual([p.name for p in self.folder.iterdir()], ["config.toml"])

    def store(self, content: bytes):
        self.path.write_bytes(content)
        for name, value in (("CONFIG_PATH", self.path), ("CREDENTIALS_PATH", self.folder / "credentials.dat")):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return config.ConfigStore()

    def test_byte_order_mark(self):
        store = self.store(b"\xef\xbb\xbf[jellyfin]\nlibraries = [\"Movies\"]\n")
        self.assertTrue(store.reload_if_changed(), store.error)
        self.assertEqual(store.data["jellyfin"]["bibliotheken"], ["Movies"])
        self.assertFalse(store.reload_if_changed(), "loaded once")

    def test_locked_file_is_read_again_later(self):
        store = self.store(b"[jellyfin]\n")
        with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "locked")):
            self.assertFalse(store.reload_if_changed())
        self.assertTrue(store.reload_if_changed())
        self.assertIsNone(store.error)

    def test_started_inside_an_archive(self):
        for name in ("Temp1_JellyNeko-clean.zip", "0f3a_JellyNeko-clean.zip.0f3", "7zO4A", "Rar$EXa1.2"):
            folder = self.folder / name
            folder.mkdir()
            self.assertEqual(startcheck.find_problem(folder, self.folder), startcheck.UNPACK, name)
        normal = self.folder / "JellyNeko"
        normal.mkdir()
        self.assertIsNone(startcheck.find_problem(normal, self.folder))
        zipped_name = self.folder / "JellyNeko.zip"
        zipped_name.mkdir()
        self.assertIsNone(startcheck.find_problem(zipped_name, self.folder / "JellyNeko"), "only in the temporary folder")
        self.assertIn(str(normal), startcheck.find_problem(normal / "missing", self.folder))


class KeepsRunningTest(unittest.TestCase):
    def test_worker_survives_errors_and_a_wrong_interval(self):
        worker = mock.Mock()
        worker.config = SimpleNamespace(data={"jellyfin": {"abfrage_intervall": "often"}})
        self.assertEqual(Worker._interval(worker), 3.0)
        worker._stop_event.is_set.side_effect = [False, False, False, True]
        worker._tick.side_effect = [KeyError("x"), KeyError("x"), None]
        with self.assertLogs("jellyneko.worker", "INFO") as logs:
            Worker.run(worker)
        self.assertEqual(worker._tick.call_count, 3)
        self.assertEqual(sum("Unexpected error" in line for line in logs.output), 1)
        worker._show_failure.assert_called_once()

    def test_tray_menu_survives_an_error(self):
        app = mock.Mock()
        app.tasks, app.root, app.worker, app._menu_version = queue.Queue(), mock.Mock(), mock.Mock(), 0
        app.worker.problems.version = 0
        second = mock.Mock()
        app.tasks.put(mock.Mock(side_effect=RuntimeError("x")))
        app.tasks.put(second)
        with self.assertLogs("jellyneko", "ERROR"):
            App._process_tasks(app)
        second.assert_called_once()
        app.root.after.assert_called_once()

    def test_typo_in_the_counter_format(self):
        pb = SimpleNamespace(kind="Episode", season=1, episode=2, season_episodes=12)
        self.assertEqual(_counter(pb, None, {"folgenzaehler": True, "zaehler_format": " {typo}"}), " (2 of 12)")

    def test_candidates_are_english(self):
        text = anime._label({"title": {"english": "A"}, "id": 1, "format": "SPECIAL", "episodes": 6})
        self.assertEqual(text, "A · AniList 1 · SPECIAL, 6 episodes")


class WindowTest(test_options.OptionsTest):
    def test_wheel_does_not_change_settings(self):
        for kind in ("TCombobox", "TSpinbox"):
            self.assertEqual(self.root.bind_class(kind, "<MouseWheel>"), "")

    def test_refresh_goes_on_after_an_error(self):
        self.root.deiconify()
        with mock.patch.object(self.window, "_refresh_status", side_effect=ValueError), self.assertRaises(ValueError):
            self.window.select("status")
        self.assertIsNotNone(self.window._job)


for _name in [n for n in vars(test_options.OptionsTest) if n.startswith("test_")]:
    setattr(WindowTest, _name, None)

if __name__ == "__main__":
    unittest.main()
