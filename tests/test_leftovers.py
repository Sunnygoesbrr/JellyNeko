"""Old temporary folders, and the settings a new user starts with."""

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from jellyneko import config, leftovers


class LeftoversTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, self.temp, ignore_errors=True)

    def folder(self, name, text="# JellyNeko settings", age=3600):
        folder = self.temp / name
        (folder / "sub").mkdir(parents=True)
        (folder / "python315.dll").write_bytes(b"x")
        (folder / "sub" / "file").write_bytes(b"x")
        if text:
            (folder / "config.example.toml").write_text(text, encoding="utf-8")
        os.utime(folder, (time.time() - age,) * 2)
        return folder

    def test_only_our_old_folders(self):
        old = self.folder("_MEI1")
        keep = [self.folder("_MEI2"), self.folder("_MEI3", None), self.folder("_MEI4", "# Another program"),
                self.folder("_MEI5", age=5), self.folder("Other")]
        self.assertEqual(leftovers.remove(keep[0]), 1)
        self.assertFalse(old.exists())
        for folder in keep:
            self.assertTrue((folder / "sub" / "file").exists(), folder.name)

    def test_folder_in_use_stays_complete(self):
        used = self.folder("_MEI1")
        with open(used / "python315.dll", "rb"):   # Windows refuses to delete an open file
            self.assertEqual(leftovers.remove(self.temp / "_MEI9"), 0)
        self.assertTrue((used / "sub" / "file").exists())

    def test_nothing_happens_without_the_exe(self):
        with mock.patch.object(leftovers, "remove") as remove:
            leftovers.clean()
        remove.assert_not_called()


class FirstStartTest(unittest.TestCase):
    def test_new_users_share_title_and_episode(self):
        folder = Path(tempfile.mkdtemp(prefix="jellyneko-test-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        with mock.patch.object(config, "CONFIG_PATH", folder / "config.toml"), \
                mock.patch.object(config, "CREDENTIALS_PATH", folder / "credentials.dat"):
            store = config.ConfigStore()
            store.ensure_exists()
            store.reload_if_changed()
        self.assertEqual(store.data["discord"]["name"], ["{title}", "{episode_label}"])
        self.assertEqual(store.data["discord"]["status_anzeige"], "name")
        for kind in ("anime", "film", "serie"):
            self.assertEqual(store.data[kind]["cover_vorschau"], "wsrv")


if __name__ == "__main__":
    unittest.main()
