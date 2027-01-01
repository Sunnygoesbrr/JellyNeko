"""Jellyfin addresses work consistently in onboarding, tests and playback."""

import unittest
from unittest.mock import Mock, patch

from jellyneko.apitest import test_jellyfin as check_jellyfin
from jellyneko.jellyfin import JellyfinClient
from jellyneko.server_url import normalize_server_url


class ServerUrlTests(unittest.TestCase):
    def test_missing_scheme_gets_http(self):
        self.assertEqual(normalize_server_url(" 192.168.1.10:8096/ "), "http://192.168.1.10:8096")
        self.assertEqual(JellyfinClient("jellyfin.local:8096", "key").url, "http://jellyfin.local:8096")

    def test_explicit_https_and_reverse_proxy_path_are_kept(self):
        self.assertEqual(normalize_server_url("https://example.com/jellyfin/"), "https://example.com/jellyfin")

    def test_invalid_addresses_get_clear_error(self):
        for value in ("", "ftp://example.com", "http://", "host:99999", "https:/example.com"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_server_url(value)

    @patch("jellyneko.apitest.requests.get")
    def test_connection_test_uses_normalized_url(self, get):
        info, me, users = Mock(), Mock(ok=False), Mock()   # an API key has no account of its own
        info.status_code = 200
        info.json.return_value = {"ServerName": "Test", "Version": "1"}
        users.json.return_value = [{"Name": "Mia"}]
        get.side_effect = [info, me, users]
        ok, _message = check_jellyfin({"jellyfin.url": "192.168.1.10:8096",
                                      "jellyfin.api_key": "key", "jellyfin.benutzer": "Mia"})
        self.assertTrue(ok)
        self.assertEqual(get.call_args_list[0].args[0], "http://192.168.1.10:8096/System/Info")
