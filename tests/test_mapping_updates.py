"""The optional Fribb refresh must never destroy a usable cached list."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from jellyneko.anime import AnimeLookup


ENTRY = {"anilist_id": 1, "mal_id": 2, "tvdb_id": 3, "season": {"tvdb": 1}}


class MappingUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.cache = Path(self.temporary.name)
        self.path = self.cache / "anime-list-mini.json"

    def test_auto_update_off_does_not_download(self):
        lookup = AnimeLookup(self.cache)
        lookup.configure("", "anilist", mapping_auto_update=False)
        with patch("jellyneko.anime.requests.get") as get:
            self.assertEqual(lookup._mapping_index(), {})
            get.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_valid_list_is_saved(self):
        response = Mock(content=json.dumps([ENTRY]).encode())
        response.raise_for_status.return_value = None
        with patch("jellyneko.anime.requests.get", return_value=response):
            lookup = AnimeLookup(self.cache)
            self.assertIn(("tvdb", "3", 1), lookup._mapping_index())
        self.assertEqual(json.loads(self.path.read_text()), [ENTRY])

    def test_invalid_update_keeps_existing_list(self):
        old = json.dumps([ENTRY]).encode()
        self.path.write_bytes(old)
        response = Mock(content=b"not json")
        response.raise_for_status.return_value = None
        with patch("jellyneko.anime.requests.get", return_value=response):
            lookup = AnimeLookup(self.cache)
            self.assertIn(("tvdb", "3", 1), lookup._mapping_index())
        self.assertEqual(self.path.read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
