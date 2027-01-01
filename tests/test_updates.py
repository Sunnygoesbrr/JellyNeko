"""The hint about a new version. No test contacts GitHub."""

import time
import unittest
from datetime import datetime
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


def wait_for(test, condition):
    limit = time.monotonic() + 5
    while not condition():
        test.assertLess(time.monotonic(), limit, "timeout")
        time.sleep(0.01)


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
        settings = {"check_updates": allowed}
        with mock.patch.object(updates.prefs, "get", lambda name, default=None: settings.get(name, default)), \
                mock.patch.object(updates.requests, "get", **get) as self.get, \
                mock.patch.object(updates, "next_search", return_value=42.0), \
                mock.patch.object(updates.time, "time", return_value=1000.0):
            return found, updates.UpdateCheck(found).check()

    def test_found_offline_and_off(self):
        found, due = self.check(return_value=answer(data={"tag_name": "v99.0.0"}))
        found.assert_called_once_with("99.0.0")
        self.assertEqual(due, 42.0)
        found, due = self.check(return_value=answer(data={"tag_name": "v0.0.1"}))
        found.assert_called_once_with("")   # up to date
        found, due = self.check(return_value=answer(404))
        found.assert_not_called()           # nothing is claimed without an answer
        self.assertEqual(due, 42.0)
        for failure in ({"side_effect": requests.ConnectionError()}, {"return_value": answer(403)}):
            found, due = self.check(**failure)
            found.assert_not_called()
            self.assertEqual(due, 1000.0 + updates.RETRY)
        self.assertIsNone(self.check(allowed=False)[1])
        self.get.assert_not_called()

    def test_next_search(self):
        morning, evening = datetime(2027, 1, 1, 9, 30), datetime(2027, 1, 1, 20, 0)
        for settings, now, expected in (
                ({}, morning, datetime(2027, 1, 1, 15)),
                ({}, evening, datetime(2027, 1, 2, 15)),
                ({}, datetime(2027, 1, 1, 15), datetime(2027, 1, 2, 15)),   # just searched
                ({"update_time": "21:00"}, evening, datetime(2027, 1, 1, 21)),
                ({"update_time": "99:99"}, morning, datetime(2027, 1, 1, 15)),
                ({"update_time": None}, morning, datetime(2027, 1, 1, 15))):
            with self.subTest(settings=settings, now=now), \
                    mock.patch.object(updates.prefs, "get", lambda name, default=None: settings.get(name, default)):
                self.assertEqual(updates.next_search(now), expected.timestamp())
        with mock.patch.object(updates.prefs, "get", lambda name, default=None: name != "update_daily"):
            self.assertIsNone(updates.next_search(morning))

    def test_pause_notices_sleep(self):
        check = updates.UpdateCheck(mock.Mock())
        check.due = 5000.0
        check._wake = mock.Mock()
        check._wake.wait.return_value = False
        clock = [0.0]
        def wait(seconds):
            clock[0] += seconds if clock[0] == 0 else 48 * 3600   # first a normal wait, then the PC sleeps
            return False
        check._wake.wait.side_effect = wait
        with mock.patch.object(updates.time, "time", lambda: clock[0]):
            check._pause()
        self.assertEqual(check._wake.wait.call_count, 2)

    def test_new_time_does_not_search_but_turning_on_does(self):
        check = updates.UpdateCheck(mock.Mock())
        with mock.patch.object(check, "check", side_effect=[None, 1.0, None]) as search, \
                mock.patch.object(updates, "next_search", return_value=time.time() + 9999):
            check.start()
            wait_for(self, lambda: search.call_count == 1)
            check.reschedule()
            wait_for(self, lambda: check.due and not check._wake.is_set())
            self.assertEqual(search.call_count, 1)
            check.search_now()   # the mocked answer is long overdue, so the next search follows at once
            wait_for(self, lambda: search.call_count == 3)
            wait_for(self, lambda: check.due is None)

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

    def test_check_button(self):
        window = self.window
        for answer_, shown, state in (("9.1.0", "JellyNeko 9.1.0 is available.", "9.1.0"),
                                      ("", "You have the newest version.", ""),
                                      (requests.ConnectionError(), "GitHub could not be reached. Try again later.", ""),
                                      (None, "GitHub could not be reached. Try again later.", "")):
            with self.subTest(shown), mock.patch("jellyneko.window.newer_version", side_effect=[answer_]):
                window.update_button.invoke()
                limit = time.monotonic() + 5
                while str(window.update_button.cget("state")) == "disabled" and time.monotonic() < limit:
                    self.root.update()
                    time.sleep(0.01)
                self.assertEqual(window.update_result.cget("text"), shown)
                self.assertEqual(window.update_version, state)   # a failed search changes nothing
                self.assertEqual(str(window.update_button.cget("state")), "normal")

    def test_daily_search_settings(self):
        saved = {}
        window, window_prefs = self.window, mock.patch("jellyneko.window.prefs")
        with window_prefs as fake, mock.patch.object(updates.prefs, "get", lambda n, d=None: saved.get(n, d)):
            fake.get.side_effect = lambda n, d=None: saved.get(n, d)
            fake.set.side_effect = saved.__setitem__
            window.on_update_time = mock.Mock()
            window._show_update_time()
            self.assertTrue(window.daily_var.get())
            self.assertEqual(window.time_var.get(), "15:00")
            window.time_var.set("08:00")
            window.time_box.event_generate("<<ComboboxSelected>>")
            self.assertEqual(saved, {"update_daily": True, "update_time": "08:00"})
            window.on_update_time.assert_called_once()
            window.daily_check.invoke()
            self.assertFalse(saved["update_daily"])
            self.assertEqual(str(window.time_box.cget("state")), "disabled")
            window.daily_check.invoke()
            self.assertEqual(str(window.time_box.cget("state")), "readonly")
            window.updates_var.set(False)
            window._set_updates()
            self.assertEqual(str(window.daily_check.cget("state")), "disabled")
            self.assertEqual(str(window.time_box.cget("state")), "disabled")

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
