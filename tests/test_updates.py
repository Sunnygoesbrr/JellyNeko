"""The hint about a new version. No test contacts GitHub."""

import unittest
from types import SimpleNamespace
from unittest import mock

import requests

from jellyneko import app, updates
from tests import test_options


def answer(status=200, data=None):
    response = mock.Mock(status_code=status)
    response.json.return_value = data
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(status)
    return response


class CheckTest(unittest.TestCase):
    def test_only_newer_versions_count(self):
        for tag, expected in (("v1.0.1", "1.0.1"), ("1.1", "1.1.0"), ("v1.10.0", "1.10.0"), ("v1.0.0", ""),
                              ("v0.9.9", ""), ("beta", None), ("v2.0.0-beta", None), ("", None), (None, None)):
            with self.subTest(tag), mock.patch.object(updates, "VERSION", "1.0.0"), \
                    mock.patch.object(updates.requests, "get", return_value=answer(data={"tag_name": tag})):
                self.assertEqual(updates.newer_version(), expected)
        with mock.patch.object(updates.requests, "get", return_value=answer(data=["odd"])):
            self.assertIsNone(updates.newer_version())
        with mock.patch.object(updates.requests, "get", return_value=answer(404)):
            self.assertIsNone(updates.newer_version())

    def check(self, allowed=True, **get):
        found = mock.Mock()
        with mock.patch.object(updates.prefs, "get", return_value=allowed), \
                mock.patch.object(updates.requests, "get", **get) as self.get:
            return found, updates.UpdateCheck(found).check()

    def test_found_offline_and_off(self):
        found, wait = self.check(return_value=answer(data={"tag_name": "v99.0.0"}))
        found.assert_called_once_with("99.0.0")
        self.assertEqual(wait, updates.INTERVAL)
        found, wait = self.check(return_value=answer(data={"tag_name": "v0.0.1"}))
        found.assert_called_once_with("")   # up to date
        self.assertEqual(wait, updates.INTERVAL)
        found, wait = self.check(return_value=answer(404))
        found.assert_not_called()           # nothing is claimed without an answer
        for failure in ({"side_effect": requests.ConnectionError()}, {"return_value": answer(403)}):
            found, wait = self.check(**failure)
            found.assert_not_called()
            self.assertEqual(wait, updates.RETRY)
        self.assertIsNone(self.check(allowed=False)[1])
        self.get.assert_not_called()

    def test_pause_counts_sleep_and_can_be_ended(self):
        check = updates.UpdateCheck(mock.Mock())
        check._wake = mock.Mock()
        check._wake.wait.return_value = False
        # 10 minutes pass, then the PC sleeps for two days
        with mock.patch.object(updates.time, "time", side_effect=[0, 0, 600, 600 + 48 * 3600]):
            check._pause(updates.INTERVAL)
        self.assertEqual(check._wake.wait.call_count, 2)
        for seconds in (updates.INTERVAL, None):   # the setting was turned on again
            check._wake.reset_mock()
            check._wake.wait.return_value = True
            check._pause(seconds)
            check._wake.clear.assert_called_once()

    def test_asks_again_after_a_day(self):
        check = updates.UpdateCheck(mock.Mock())
        with mock.patch.object(check, "check", side_effect=[updates.INTERVAL, updates.INTERVAL, KeyboardInterrupt]), \
                mock.patch.object(check, "_pause") as pause, self.assertRaises(KeyboardInterrupt):
            check.run()
        self.assertEqual(pause.call_args_list, [mock.call(updates.INTERVAL)] * 2)

    def test_no_notification(self):
        saved = {}
        fake = SimpleNamespace(window=SimpleNamespace(update_version=None), _notify=mock.Mock())
        with mock.patch.object(app.prefs, "get", lambda n, d=None: saved.get(n, d)), \
                mock.patch.object(app.prefs, "set", saved.__setitem__):
            app.App._on_update(fake, "1.1.0")
            self.assertEqual(fake.window.update_version, "1.1.0")
            saved["check_updates"] = False
            app.App._on_update(fake, "1.2.0")
            self.assertEqual(fake.window.update_version, "1.1.0")
            fake._notify.assert_not_called()


class WindowTest(test_options.OptionsTest):
    def test_line_on_status(self):
        self.root.deiconify()
        self.window.select("status")
        self.assertFalse(self.window.update_bar.winfo_manager())
        self.window.update_version = "1.1.0"
        self.window._refresh_status(self.window.worker.status)
        self.assertTrue(self.window.update_bar.winfo_manager())
        self.assertEqual(self.window.update_text.cget("text"), "JellyNeko 1.1.0 is available")
        button = self.window.update_bar.winfo_children()[1]
        with mock.patch("jellyneko.window._open_url") as opened:
            button.invoke()
        opened.assert_called_once_with("https://github.com/Sunnygoesbrr/JellyNeko/releases/latest")
        with mock.patch("jellyneko.window.prefs.set") as save:
            self.window.updates_var.set(False)
            self.window._set_updates()
        save.assert_called_once_with("check_updates", False)
        self.window._refresh_status(self.window.worker.status)
        self.assertFalse(self.window.update_bar.winfo_manager())

    def test_version_in_the_corner(self):
        self.root.deiconify()
        self.root.update()   # a hidden window gets no clicks
        note = self.window.version_note
        for state, text, picture in ((None, updates.VERSION, False), ("", f"{updates.VERSION} · Up to date", True),
                                     ("9.1.0", "9.1.0 available", True)):
            with self.subTest(state), mock.patch("jellyneko.window._open_url") as opened:
                self.window.update_version = state
                self.window._show_version()
                self.assertEqual(note.cget("text").strip(), text)
                self.assertEqual(bool(str(note.cget("image"))), picture)
                note.event_generate("<Button-1>")
                self.assertEqual(opened.called, state == "9.1.0")
        with mock.patch("jellyneko.window.prefs.set"):
            self.window.updates_var.set(False)
            self.window._set_updates()
        self.assertEqual(note.cget("text").strip(), updates.VERSION)


for _name in [n for n in vars(test_options.OptionsTest) if n.startswith("test_")]:
    setattr(WindowTest, _name, None)

if __name__ == "__main__":
    unittest.main()
