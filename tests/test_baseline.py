"""Characterization tests for behavior that the UI redesign must preserve or explicitly change."""

import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jellyneko import presence, worker
from jellyneko.anime import AnimeInfo, AnimeLookup
from jellyneko.arten import view
from jellyneko.config import DEFAULTS
from jellyneko.info import MediaInfo
from jellyneko.jellyfin import JellyfinClient, Playback


class JellyfinDataFlowTest(unittest.TestCase):
    def test_episode_ids_and_series_ids_stay_separate(self):
        client = JellyfinClient("jellyfin.local:8096", "test-key")
        items = {
            "episode": {"Id": "episode", "Type": "Episode", "Name": "Special", "SeriesName": "Example",
                        "SeriesId": "series", "SeasonId": "season", "ParentIndexNumber": 0,
                        "IndexNumber": 4, "ProviderIds": {"MyAnimeList": "123", "myanimelist_episode": "2"}},
            "series": {"Name": "Example", "ProviderIds": {"Tvdb": "456", "MyAnimeList": "999"}},
            "season": {"ChildCount": 8},
        }
        with mock.patch.object(client, "_item", side_effect=lambda item_id, *_args, **_kw: items[item_id]), \
             mock.patch.object(client, "_library", return_value="Anime"), \
             mock.patch.object(client, "_season_titles", return_value=["Special 1"]):
            pb = client._build({"UserId": "user", "PlayState": {}, "DeviceName": "PC"}, {"Id": "episode"})
        self.assertEqual(pb.episode_ids, {"MyAnimeList": "123", "myanimelist_episode": "2"})
        self.assertEqual(pb.provider_ids, {"Tvdb": "456", "MyAnimeList": "999"})
        self.assertEqual((pb.season, pb.episode, pb.library), (0, 4, "Anime"))
        self.assertEqual(pb.season_titles, ["Special 1"])

    def test_only_selected_user_device_and_library_can_be_shown(self):
        client = JellyfinClient("http://localhost:8096", "test-key")
        sessions = [
            {"UserName": "Other", "DeviceName": "PC", "NowPlayingItem": {"Id": "other"}},
            {"UserName": "Mia", "DeviceName": "Phone", "NowPlayingItem": {"Id": "phone"}},
            {"UserName": "Mia", "DeviceName": "PC", "NowPlayingItem": {"Id": "wrong-lib"}},
            {"UserName": "Mia", "DeviceName": "PC", "NowPlayingItem": {"Id": "selected"}},
        ]
        response = mock.Mock()
        response.headers = {}
        response.json.return_value = sessions
        def playback(_session, item):
            return Playback(item_id=item["Id"], kind="Movie", title=item["Id"],
                            library="Movies" if item["Id"] == "selected" else "Private")
        with mock.patch.object(client, "_request", return_value=response), \
             mock.patch.object(client, "_build", side_effect=playback):
            found, seen = client.find_playback("Mia", "PC", ["Movies"])
        self.assertEqual(found.item_id, "selected")
        self.assertEqual([entry.reason for entry in seen],
                         ["another user", "another device", "Library 'Private' is not shared", None])

    def test_no_libraries_means_no_sharing(self):
        client = JellyfinClient("http://localhost:8096", "test-key")
        response = mock.Mock()
        response.headers = {}
        response.json.return_value = [{"UserName": "Mia", "DeviceName": "PC", "NowPlayingItem": {"Id": "item"}}]
        with mock.patch.object(client, "_request", return_value=response), \
             mock.patch.object(client, "_build", return_value=Playback(item_id="item", kind="Movie", title="Movie", library="Movies")):
            found, seen = client.find_playback("Mia", "PC", [])
        self.assertIsNone(found)
        self.assertEqual(seen[0].reason, "No libraries selected")


class CoverBehaviorTest(unittest.TestCase):
    def setUp(self):
        presence._wsrv_checks.clear()
        self.addCleanup(presence._wsrv_checks.clear)

    def test_anime_cover_source_changes_only_the_image(self):
        with tempfile.TemporaryDirectory() as folder:
            lookup = AnimeLookup(Path(folder))
            lookup.configure("test-client-id", "myanimelist", "anilist")
            info = AnimeInfo(source="MyAnimeList", mal_id=1, anilist_id=2, cover="https://mal/cover.jpg",
                             score=75, episodes=12, year=2020)
            with mock.patch.object(lookup, "_anilist_raw", return_value={
                    "coverImage": {"extraLarge": "https://anilist/cover.jpg"}}):
                lookup._apply_cover_preference(info)
            self.assertEqual(info.cover, "https://anilist/cover.jpg")
            self.assertEqual((info.source, info.score, info.episodes, info.year),
                             ("MyAnimeList", 75, 12, 2020))

    def test_jellyfin_anime_poster_keeps_anime_metadata(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(worker, "CACHE_DIR", Path(folder)):
            config = SimpleNamespace(data=copy.deepcopy(DEFAULTS))
            config.data["anime"]["cover_quelle"] = "jellyfin"
            current = worker.Worker(config)
            current._anime = mock.Mock()
            current._media = mock.Mock()
            current._jellyfin = mock.Mock()
            current._anime.find.return_value = AnimeInfo(source="MyAnimeList", cover="https://mal/cover.jpg",
                                                         score=75, episodes=12)
            current._media.find.return_value = MediaInfo(source="Jellyfin", cover="https://tmdb/poster.jpg")
            pb = Playback(item_id="ep", kind="Episode", title="Example", library="Anime")
            info = current._find(pb, "anime")
            self.assertEqual((info.cover, info.score, info.episodes), ("https://tmdb/poster.jpg", 75, 12))
            current._media.find.assert_called_once_with(pb, current._jellyfin)

    def test_wsrv_preview_uses_same_original_for_cover_click_and_caches_check(self):
        cfg = view(copy.deepcopy(DEFAULTS), "anime")
        cfg["cover_vorschau"] = "wsrv"
        pb = Playback(item_id="ep", kind="Episode", title="Example", season=1, episode=1)
        info = MediaInfo(cover="https://images.example/poster.jpg")
        response = mock.MagicMock()
        response.ok = True
        response.headers = {"content-type": "image/webp"}
        response.__enter__.return_value = response
        with mock.patch.object(presence.requests, "get", return_value=response) as get:
            first = presence.build_activity(pb, info, cfg)
            second = presence.build_activity(pb, info, cfg)
        self.assertTrue(first["assets"]["large_image"].startswith("https://wsrv.nl/"))
        self.assertEqual(first["assets"]["large_url"], info.cover)
        self.assertEqual(first["assets"], second["assets"])
        get.assert_called_once()

    def test_wsrv_error_falls_back_to_original_cover(self):
        cfg = view(copy.deepcopy(DEFAULTS), "anime")
        cfg["cover_vorschau"] = "wsrv"
        pb = Playback(item_id="ep", kind="Episode", title="Example", season=1, episode=1)
        info = MediaInfo(cover="https://images.example/poster.jpg")
        with mock.patch.object(presence.requests, "get", side_effect=presence.requests.Timeout("offline")), \
             self.assertLogs("jellyneko.presence", "WARNING"):
            result = presence.build_activity(pb, info, cfg)
        self.assertEqual(result["assets"]["large_image"], info.cover)
