"""Start with Windows and the X button. Uses a folder of its own; the real Startup folder is never touched."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jellyneko import autostart
from tests import test_options


class AutostartTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.exe = self.folder / "Kätzchen & Co" / "JellyNeko.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"")
        self.saved, self.removed = {}, []
        for target in (mock.patch.object(autostart, "startup_folder", lambda: self.folder / "Startup"),
                       mock.patch.object(autostart.prefs, "get", self.saved.get),
                       mock.patch.object(autostart.prefs, "set", self.saved.__setitem__),
                       mock.patch.object(autostart, "_delete_value", lambda *args: self.removed.append(args) or True),
                       mock.patch.object(autostart, "_disabled_in_task_manager", lambda: self.disabled),
                       mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", str(self.exe))):
            target.start()
            self.addCleanup(target.stop)
        self.disabled = False
        self.link = self.folder / "Startup" / "JellyNeko.lnk"

    def test_on_and_off_leaves_nothing_behind(self):
        self.assertFalse(autostart.is_enabled())
        autostart.set_enabled(True)
        self.assertEqual(autostart.read_shortcut(self.link), (str(self.exe), "--autostart"))
        self.assertTrue(autostart.is_enabled())
        autostart.set_enabled(False)
        self.assertEqual(list(self.link.parent.iterdir()), [])
        self.assertIn((autostart.APPROVED_KEY, autostart.SHORTCUT), self.removed[1:])

    def test_fresh_download_changes_nothing_in_windows(self):
        autostart.sync()
        self.assertFalse(self.link.parent.exists())
        self.assertEqual((self.removed, self.saved), ([], {}))

    def test_old_registry_entry_becomes_a_shortcut(self):
        self.saved["autostart"] = True
        autostart.sync()
        self.assertIn((autostart.OLD_RUN_KEY, "JellyNeko"), self.removed)
        self.assertTrue(autostart.is_enabled())

    def test_moved_program_gets_a_new_shortcut(self):
        self.saved["autostart"] = True
        autostart.write_shortcut(self.link, str(self.folder / "old" / "JellyNeko.exe"), "--autostart")
        self.assertFalse(autostart.is_enabled())
        autostart.sync()
        self.assertTrue(autostart.is_enabled())

    def test_off_in_task_manager_is_respected(self):
        autostart.set_enabled(True)
        self.disabled = True
        self.assertFalse(autostart.is_enabled())
        autostart.sync()
        self.assertIs(self.saved["autostart"], False)

    def test_shortcut_of_another_copy_is_kept(self):
        other = self.folder / "Other.exe"
        other.write_bytes(b"")
        autostart.write_shortcut(self.link, str(other), "--autostart")
        autostart.set_enabled(False)
        self.assertTrue(self.link.exists())

    def test_damaged_shortcut_is_no_error(self):
        self.link.parent.mkdir()
        self.link.write_text("nonsense")
        self.assertFalse(autostart.is_enabled())
        autostart.set_enabled(True)
        self.assertTrue(autostart.is_enabled())


class CloseTest(test_options.OptionsTest):
    def setUp(self):
        super().setUp()
        self.saved = {}
        for target in (mock.patch("jellyneko.window.prefs.get", lambda name, default=None: self.saved.get(name, default)),
                       mock.patch("jellyneko.window.prefs.set", self.saved.__setitem__),
                       mock.patch("jellyneko.window.autostart.is_enabled", lambda: False)):
            target.start()
            self.addCleanup(target.stop)
        self.window.on_quit, self.window.on_toggle_autostart = mock.Mock(), mock.Mock()
        self.window.hide = mock.Mock()

    def close(self, *answer):
        with mock.patch("jellyneko.window.dialogs.ask", return_value=answer) as ask:
            self.window.close()
        return ask

    def test_first_time_asks_with_autostart_off(self):
        ask = self.close(True, [True, False])
        self.assertEqual([option[1] for option in ask.call_args.kwargs["options"]], [True, False])
        self.window.hide.assert_called_once()
        self.window.on_toggle_autostart.assert_not_called()
        self.close().assert_not_called()   # only asked once
        self.assertEqual(self.window.hide.call_count, 2)

    def test_quit_and_start_with_windows(self):
        self.close(True, [False, True])
        self.window.on_quit.assert_called_once()
        self.window.on_toggle_autostart.assert_called_once()
        self.assertIn("quits", self.window.close_note.cget("text"))
        self.assertFalse(self.window.tray_var.get())

    def test_opens_on_status_unless_the_last_page_is_wanted(self):
        del self.window.hide   # the real one
        self.saved["close_to_tray"] = True
        for wanted, page in ((None, "status"), (True, "einstellungen"), (False, "status")):
            self.saved["reopen_last_page"] = wanted
            self.window.show("einstellungen")
            self.window.close()
            self.assertEqual(self.root.state(), "withdrawn")
            self.window.show()
            self.assertEqual(self.window.page, page)
        self.window.show("zuordnung")   # the tray menu still opens the page it names
        self.assertEqual(self.window.page, "zuordnung")

    def test_cancel_keeps_the_window_open(self):
        self.close(False, [False, True])
        self.window.hide.assert_not_called()
        self.window.on_quit.assert_not_called()
        self.assertEqual(self.saved, {})

    def test_dialog_returns_what_was_ticked(self):
        from jellyneko import dialogs

        def answer():
            box = next(w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel" and hasattr(w, "choices"))
            box.options[1].set(True)
            box.choices["Save"].invoke()

        self.root.after(50, answer)
        self.assertEqual(dialogs.ask(self.root, "T", "M", [("Save", 1, "")], options=[("A", True, ""), ("B", False, "Why")]),
                         (1, [True, True]))


class ResetTest(AutostartTest):
    """Reset everything, with a real shortcut beside one of another program."""

    def reset(self, button):
        from jellyneko import window
        autostart.set_enabled(True)
        self.other = self.link.with_name("Other program.lnk")
        autostart.write_shortcut(self.other, str(self.exe), "")
        fake = mock.Mock()
        with mock.patch.object(window.dialogs, "ask", return_value=(button, False)), \
                mock.patch.object(window.dialogs, "error") as error, \
                mock.patch.object(window.backup, "create_backup"), \
                mock.patch.object(window.backup, "schedule_full_reset") as schedule:
            window.StatusWindow._reset_everything(fake)
        return fake, schedule, error

    def test_reset_removes_only_our_shortcut(self):
        for button in ("delete", "backup"):
            with self.subTest(button):
                fake, schedule, _ = self.reset(button)
                self.assertEqual(list(self.link.parent.iterdir()), [self.other])
                schedule.assert_called_once()
                fake.root.after.assert_called_once()

    def test_cancel_keeps_it(self):
        self.reset(None)
        self.assertTrue(autostart.is_enabled())

    def test_nothing_is_deleted_if_the_shortcut_stays(self):
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            fake, schedule, error = self.reset("delete")
        schedule.assert_not_called()
        fake.root.after.assert_not_called()
        error.assert_called_once()


for _name in [n for n in vars(AutostartTest) if n.startswith("test_")]:
    setattr(ResetTest, _name, None)
for _name in [n for n in vars(test_options.OptionsTest) if n.startswith("test_")]:
    setattr(CloseTest, _name, None)

if __name__ == "__main__":
    unittest.main()
