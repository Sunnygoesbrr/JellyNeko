"""Backups must be restorable and must never silently discard the old settings."""

import json
import tempfile
import unittest
from pathlib import Path

from jellyneko import backup


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name)
        (self.app / "config.example.toml").write_text('[jellyfin]\nurl = ""\n', encoding="utf-8")
        (self.app / "config.toml").write_text('[jellyfin]\nurl = "old"\n', encoding="utf-8")
        (self.app / "preferences.json").write_text('{"autostart": true}', encoding="utf-8")

    def test_backup_uses_local_timestamp_and_restore_keeps_safety_copy(self):
        saved = backup.create_backup(self.app)
        self.assertRegex(saved.name, r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_[+-]\d{4}$")
        (self.app / "config.toml").write_text('[jellyfin]\nurl = "new"\n', encoding="utf-8")
        safety, pending = backup.restore_backup(self.app, saved)
        self.assertFalse(pending)
        self.assertIn('"old"', (self.app / "config.toml").read_text(encoding="utf-8"))
        self.assertIn('"new"', (safety / "config.toml").read_text(encoding="utf-8"))

    def test_backup_retention_keeps_newest_ten(self):
        (self.app / "preferences.json").write_text('{"keep_backups": 10}', encoding="utf-8")
        first = backup.create_backup(self.app)
        first_time = json.loads((first / "manifest.json").read_text(encoding="utf-8"))["created_at"]
        created = [backup.create_backup(self.app) for _ in range(11)]
        kept = backup.list_backups(self.app)
        self.assertEqual(len(kept), 10)
        self.assertTrue(created[-1].exists())
        self.assertNotIn(first_time, [json.loads((p / "manifest.json").read_text(encoding="utf-8"))["created_at"]
                                      for p in kept])

    def test_restore_protects_selected_backup_during_retention(self):
        (self.app / "preferences.json").write_text('{"keep_backups": 2}', encoding="utf-8")
        selected = backup.create_backup(self.app, include_cache_logs=True)
        backup.create_backup(self.app)
        safety, pending = backup.restore_backup(self.app, selected)
        self.assertTrue(safety.exists())
        self.assertTrue(selected.exists())
        self.assertTrue(pending)
        self.assertIsNone(backup.finish_pending_data_change(self.app))

    def test_invalid_backup_does_not_change_settings(self):
        saved = backup.create_backup(self.app)
        (saved / "config.toml").write_text("damaged", encoding="utf-8")
        with self.assertRaises(ValueError):
            backup.restore_backup(self.app, saved)
        self.assertIn('"old"', (self.app / "config.toml").read_text(encoding="utf-8"))

    def fill(self):
        (self.app / "cache").mkdir()
        (self.app / "cache" / "poster.json").write_text("cached", encoding="utf-8")
        for name in ("jellyneko.log", "jellyneko.log.1", "not_found.log", "credentials.dat"):
            (self.app / name).write_text("logged", encoding="utf-8")
        for name in ("JellyNeko.exe", "README.md", "my own notes.txt"):
            (self.app / name).write_text("keep", encoding="utf-8")

    def test_full_reset_leaves_only_program_foreign_files_and_backups(self):
        saved = backup.create_backup(self.app)
        self.fill()
        backup.schedule_full_reset(self.app)
        self.assertTrue((self.app / "config.toml").exists(), "nothing is deleted before the restart")
        self.assertIsNone(backup.finish_pending_data_change(self.app))
        self.assertEqual({p.name for p in self.app.iterdir()},
                         {"JellyNeko.exe", "README.md", "my own notes.txt", "backups"})
        self.assertTrue(saved.exists())

    def test_full_reset_can_delete_old_backups_but_keeps_the_new_one(self):
        old = backup.create_backup(self.app)
        new = backup.create_backup(self.app)
        backup.schedule_full_reset(self.app, delete_backups=True, keep=new.name)
        self.assertIsNone(backup.finish_pending_data_change(self.app))
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        backup.schedule_full_reset(self.app, delete_backups=True)
        self.assertIsNone(backup.finish_pending_data_change(self.app))
        self.assertFalse((self.app / "backups").exists())

    def test_full_backup_restores_everything_after_reset(self):
        self.fill()
        (self.app / "credentials.dat").unlink()   # encryption is not part of this test
        saved = backup.create_backup(self.app, include_cache_logs=True)
        backup.schedule_full_reset(self.app, keep=saved.name)
        self.assertIsNone(backup.finish_pending_data_change(self.app))
        (self.app / "config.toml").write_text("", encoding="utf-8")   # created by the fresh start
        _, pending = backup.restore_backup(self.app, saved)
        self.assertTrue(pending)
        self.assertIsNone(backup.finish_pending_data_change(self.app))
        self.assertIn('"old"', (self.app / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual((self.app / "cache" / "poster.json").read_text(encoding="utf-8"), "cached")
        self.assertEqual((self.app / "jellyneko.log").read_text(encoding="utf-8"), "logged")

    def test_german_file_names_are_renamed_and_old_backups_still_restore(self):
        (self.app / "preferences.json").rename(self.app / "einstellungen.json")
        (self.app / "nicht_gefunden.log").write_text("missing", encoding="utf-8")
        (self.app / "cache").mkdir()
        (self.app / "cache" / "zuordnung.json").write_text("[]", encoding="utf-8")
        names = (backup.SETTINGS_FILES, backup.LOG_NAMES)
        backup.SETTINGS_FILES = ("config.toml", "credentials.dat", "einstellungen.json")   # as the old version did
        backup.LOG_NAMES = ("jellyneko.log", "nicht_gefunden.log")
        try:
            old = backup.create_backup(self.app, include_cache_logs=True)
        finally:
            backup.SETTINGS_FILES, backup.LOG_NAMES = names
        backup.migrate_file_names(self.app)
        self.assertEqual((self.app / "preferences.json").read_text(encoding="utf-8"), '{"autostart": true}')
        self.assertFalse((self.app / "einstellungen.json").exists())
        (self.app / "preferences.json").write_text("{}", encoding="utf-8")
        backup.restore_backup(self.app, old)
        self.assertIsNone(backup.finish_pending_data_change(self.app))
        self.assertEqual((self.app / "preferences.json").read_text(encoding="utf-8"), '{"autostart": true}')
        self.assertEqual((self.app / "not_found.log").read_text(encoding="utf-8"), "missing")
        self.assertTrue((self.app / "cache" / "matching.json").exists())

    def test_cache_only_reset_keeps_settings_logs_and_backups(self):
        (self.app / "cache").mkdir()
        (self.app / "cache" / "poster.json").write_text("cached", encoding="utf-8")
        (self.app / "jellyneko.log").write_text("logged", encoding="utf-8")
        saved = backup.create_backup(self.app, include_cache_logs=True)
        backup.schedule_cache_reset(self.app)
        self.assertIsNone(backup.finish_pending_data_change(self.app))
        self.assertFalse((self.app / "cache").exists())
        self.assertEqual((self.app / "jellyneko.log").read_text(encoding="utf-8"), "logged")
        self.assertTrue((saved / "cache" / "poster.json").exists())
        self.assertIn('"old"', (self.app / "config.toml").read_text(encoding="utf-8"))

    def test_restore_rejects_path_outside_installation(self):
        other = self.app / "foreign"
        other.mkdir()
        (other / "manifest.json").write_text(json.dumps({"format": 1, "files": {}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            backup.restore_backup(self.app, other)
